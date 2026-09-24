import re
from dataclasses import asdict, dataclass
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFont
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.urls import reverse
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.colormasks import SolidFillColorMask
from qrcode.image.styles.moduledrawers.pil import (
    CircleModuleDrawer,
    RoundedModuleDrawer,
    SquareModuleDrawer,
)

from .models import QRDesign


POSTER_SIZE = (2480, 3508)
PREVIEW_SIZE = (992, 1403)
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
PRESET_COLORS = (
    "#166534", "#1D4ED8", "#6D28D9", "#B91C1C", "#C2410C",
    "#BE185D", "#111827", "#172554",
)


@dataclass(frozen=True)
class PosterSettings:
    qr_foreground_color: str = QRDesign.DEFAULT_QR_COLOR
    poster_background_style: str = QRDesign.BackgroundStyle.SOFT_GREEN
    show_center_logo: bool = True
    corner_style: str = QRDesign.CornerStyle.ROUNDED
    show_shop_name: bool = True
    instruction_text: str = QRDesign.DEFAULT_INSTRUCTION
    bottom_tagline: str = QRDesign.DEFAULT_TAGLINE

    @classmethod
    def from_model(cls, design):
        return cls(**{field: getattr(design, field) for field in asdict(cls()).keys()})

    def as_dict(self):
        return asdict(self)


def _parse_bool(value, default):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "on", "yes"}:
        return True
    if normalized in {"0", "false", "off", "no"}:
        return False
    raise ValidationError("Choose a valid on/off value.")


def _contrast_with_white(hex_color):
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return 1.05 / (luminance + 0.05)


def validate_settings(values, base=None):
    base = base or PosterSettings()
    errors = {}
    color = str(values.get("qr_foreground_color", base.qr_foreground_color)).strip().upper()
    if not COLOR_PATTERN.fullmatch(color):
        errors["qr_foreground_color"] = "Choose a valid six-digit hex colour."
    elif _contrast_with_white(color) < 4.5:
        errors["qr_foreground_color"] = "Choose a darker colour so the QR remains easy to scan."

    background = str(values.get("poster_background_style", base.poster_background_style)).strip()
    if background not in QRDesign.BackgroundStyle.values:
        errors["poster_background_style"] = "Choose an available poster background."

    corner = str(values.get("corner_style", base.corner_style)).strip()
    if corner not in QRDesign.CornerStyle.values:
        errors["corner_style"] = "Choose an available corner style."

    text_values = {}
    for field, default in (
        ("instruction_text", QRDesign.DEFAULT_INSTRUCTION),
        ("bottom_tagline", QRDesign.DEFAULT_TAGLINE),
    ):
        text = str(values.get(field, getattr(base, field))).strip()
        if not text:
            text = default
        if len(text) > 60:
            errors[field] = "Use 60 characters or fewer."
        text_values[field] = text

    try:
        show_logo = _parse_bool(values.get("show_center_logo"), base.show_center_logo)
    except ValidationError as exc:
        errors["show_center_logo"] = exc.messages[0]
        show_logo = base.show_center_logo
    try:
        show_shop = _parse_bool(values.get("show_shop_name"), base.show_shop_name)
    except ValidationError as exc:
        errors["show_shop_name"] = exc.messages[0]
        show_shop = base.show_shop_name

    if errors:
        raise ValidationError(errors)
    return PosterSettings(
        qr_foreground_color=color,
        poster_background_style=background,
        show_center_logo=show_logo,
        corner_style=corner,
        show_shop_name=show_shop,
        instruction_text=text_values["instruction_text"],
        bottom_tagline=text_values["bottom_tagline"],
    )


def public_upload_url(shop):
    return f"{settings.SITE_URL.rstrip('/')}{reverse('printing:shop_upload', args=[shop.slug])}"


def _font_path(bold=False):
    filename = "Manrope-Bold.ttf" if bold else "DMSans-Regular.ttf"
    bundled = Path(settings.BASE_DIR) / "static" / "fonts" / filename
    if bundled.exists():
        return bundled
    fallbacks = (
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf"),
    )
    for candidate in fallbacks:
        if candidate.exists():
            return candidate
    raise ImproperlyConfigured(f"Poster font asset is unavailable: {filename}")


def _font(size, bold=False):
    font = ImageFont.truetype(str(_font_path(bold)), size)
    try:
        font.set_variation_by_name("Bold" if bold else "Regular")
    except (AttributeError, OSError):
        pass
    return font


def _module_drawer(style):
    if style == QRDesign.CornerStyle.CIRCLE:
        return CircleModuleDrawer()
    if style == QRDesign.CornerStyle.ROUNDED:
        return RoundedModuleDrawer(radius_ratio=0.75)
    return SquareModuleDrawer()


def _draw_printer_icon(size):
    """Load the project-owned 62x58 artwork and preserve its aspect ratio."""
    path = Path(settings.BASE_DIR) / "static" / "images" / "qr" / "printeze-printer-logo.png"
    try:
        with Image.open(path) as source:
            icon = source.convert("RGBA")
    except (FileNotFoundError, OSError) as exc:
        raise ImproperlyConfigured("The QR printer logo asset is unavailable.") from exc
    return icon.resize(size, Image.Resampling.LANCZOS)


def make_qr_image(data, design, target_size):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=1, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    module_count = len(qr.get_matrix())
    box_size = max(1, target_size // module_count)
    qr.box_size = box_size
    if design.corner_style == QRDesign.CornerStyle.SQUARE:
        image = qr.make_image(
            fill_color=design.qr_foreground_color,
            back_color="white",
        ).convert("RGB")
    else:
        foreground = tuple(int(design.qr_foreground_color[index:index + 2], 16) for index in (1, 3, 5))
        image = qr.make_image(
            image_factory=StyledPilImage,
            module_drawer=_module_drawer(design.corner_style),
            eye_drawer=SquareModuleDrawer(),
            color_mask=SolidFillColorMask(back_color=(255, 255, 255), front_color=foreground),
        ).convert("RGB")
    if design.show_center_logo:
        # The backing area is capped at 15% of the complete QR side.
        backing = max(42, int(image.width * 0.15))
        x0 = (image.width - backing) // 2
        y0 = (image.height - backing) // 2
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        overlay_draw = ImageDraw.Draw(overlay)
        overlay_draw.rounded_rectangle((x0, y0, x0 + backing, y0 + backing), radius=backing // 7, fill="white")
        logo_w = int(backing * 0.68)
        logo_h = int(logo_w * 58 / 62)
        logo = _draw_printer_icon((logo_w, logo_h))
        overlay.alpha_composite(logo, ((image.width - logo_w) // 2, (image.height - logo_h) // 2))
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    return image


def _center_text(draw, y, text, font, fill, width, *, max_width=None, spacing=10):
    lines = _wrap_text(draw, text, font, max_width or width)
    joined = "\n".join(lines)
    box = draw.multiline_textbbox((0, 0), joined, font=font, spacing=spacing, align="center")
    x = (width - (box[2] - box[0])) // 2
    draw.multiline_text((x, y), joined, font=font, fill=fill, spacing=spacing, align="center")
    return box[3] - box[1]


def _wrap_text(draw, text, font, max_width):
    words = []
    for raw_word in text.split():
        if draw.textbbox((0, 0), raw_word, font=font)[2] <= max_width:
            words.append(raw_word)
            continue
        chunk = ""
        for character in raw_word:
            if chunk and draw.textbbox((0, 0), chunk + character, font=font)[2] > max_width:
                words.append(chunk)
                chunk = character
            else:
                chunk += character
        if chunk:
            words.append(chunk)
    if not words:
        return [""]
    lines = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _vertical_gradient(size, top, bottom):
    image = Image.new("RGB", size, top)
    draw = ImageDraw.Draw(image)
    for y in range(size[1]):
        ratio = y / max(1, size[1] - 1)
        color = tuple(round(top[i] * (1 - ratio) + bottom[i] * ratio) for i in range(3))
        draw.line((0, y, size[0], y), fill=color)
    return image


def _draw_step_icon(draw, center, kind, scale):
    cx, cy = center
    green = "#256B49"
    width = max(2, int(5 * scale))
    r = int(33 * scale)
    draw.ellipse((cx-r, cy-r, cx+r, cy+r), fill="#E7F4DF")
    s = int(15 * scale)
    if kind == "upload":
        draw.rectangle((cx-s, cy-int(5*scale), cx+s, cy+int(14*scale)), outline=green, width=width)
        draw.line((cx, cy-int(19*scale), cx, cy+int(5*scale)), fill=green, width=width)
        draw.line((cx-int(8*scale), cy-int(11*scale), cx, cy-int(19*scale), cx+int(8*scale), cy-int(11*scale)), fill=green, width=width)
    elif kind == "options":
        for offset in (-12, 0, 12):
            yy = cy + int(offset * scale)
            draw.line((cx-s, yy, cx+s, yy), fill=green, width=width)
            knob = cx + int((6 if offset != 0 else -7) * scale)
            draw.ellipse((knob-width, yy-width, knob+width, yy+width), fill="#E7F4DF", outline=green, width=max(1, width//2))
    elif kind == "send":
        draw.polygon(((cx-int(18*scale), cy-int(13*scale)), (cx+int(20*scale), cy), (cx-int(18*scale), cy+int(13*scale)), (cx-int(8*scale), cy)), outline=green)
        draw.line((cx-int(8*scale), cy, cx+int(13*scale), cy), fill=green, width=width)
    else:
        draw.rectangle((cx-s, cy-int(7*scale), cx+s, cy+int(13*scale)), outline=green, width=width)
        draw.rectangle((cx-int(10*scale), cy-int(19*scale), cx+int(10*scale), cy-int(5*scale)), fill="#E7F4DF", outline=green, width=width)


def render_poster(shop, design, size=POSTER_SIZE):
    scale = size[0] / POSTER_SIZE[0]
    w, h = size
    if design.poster_background_style == QRDesign.BackgroundStyle.WHITE:
        poster = Image.new("RGB", size, "#FBFCF8")
    elif design.poster_background_style == QRDesign.BackgroundStyle.GRADIENT:
        poster = _vertical_gradient(size, (250, 249, 239), (226, 244, 219))
    else:
        poster = Image.new("RGB", size, "#EEF6E8")
    draw = ImageDraw.Draw(poster)
    px = lambda value: int(value * scale)

    # Soft decoration stays outside the QR panel and its quiet zone.
    draw.ellipse((px(-260), px(120), px(430), px(810)), fill="#E0EFD7")
    draw.ellipse((px(2090), px(80), px(2680), px(670)), fill="#F7F2D9")
    card = (px(155), px(120), px(2325), px(3360))
    draw.rounded_rectangle(card, radius=px(48), fill="#FFFFFF", outline="#D9E6D5", width=max(1, px(3)))

    # Brand mark and name.
    draw.rounded_rectangle((px(265), px(235), px(385), px(355)), radius=px(28), fill="#102019")
    brand_font = _font(px(68), bold=True)
    mark_font = _font(px(72), bold=True)
    draw.text((px(301), px(238)), "P", font=mark_font, fill="#C9F45C")
    draw.text((px(425), px(245)), "Printeze", font=brand_font, fill="#17251F")
    draw.text((px(428), px(322)), "Scan. Upload. Print. Deleted.", font=_font(px(27)), fill="#68776E")

    location_bits = [value.strip() for value in (shop.locality or shop.city, shop.state) if value and value.strip()]
    location = ", ".join(dict.fromkeys(location_bits))
    y = px(470)
    if design.show_shop_name:
        name_size = px(76)
        while name_size > px(28):
            name_font = _font(name_size, bold=True)
            lines = "\n".join(_wrap_text(draw, shop.name.upper(), name_font, px(1900)))
            bounds = draw.multiline_textbbox((0, 0), lines, font=name_font, spacing=px(10))
            if bounds[3] - bounds[1] <= px(180):
                break
            name_size -= max(1, px(4))
        y += _center_text(draw, y, shop.name.upper(), name_font, "#173B2B", w, max_width=px(1900), spacing=px(10)) + px(20)
    if location:
        _center_text(draw, y, location, _font(px(34)), "#69776F", w, max_width=px(1700))

    qr_target = px(1270)
    qr = make_qr_image(public_upload_url(shop), design, qr_target)
    qr_panel_pad = px(52)
    panel_w = qr.width + qr_panel_pad * 2
    qr_x = (w - qr.width) // 2
    qr_y = px(745)
    draw.rounded_rectangle(
        (qr_x - qr_panel_pad, qr_y - qr_panel_pad, qr_x + qr.width + qr_panel_pad, qr_y + qr.height + qr_panel_pad),
        radius=px(38), fill="white", outline="#E0E8DD", width=max(1, px(3)),
    )
    poster.paste(qr, (qr_x, qr_y))

    pill_y = qr_y + qr.height + px(105)
    draw.rounded_rectangle((px(400), pill_y, px(2080), pill_y + px(150)), radius=px(75), fill="#E7F4DF")
    _center_text(draw, pill_y + px(38), design.instruction_text, _font(px(43), bold=True), "#173B2B", w, max_width=px(1500))

    steps_y = pill_y + px(335)
    labels = (("upload", "Upload Files"), ("options", "Choose Options"), ("send", "Send Request"), ("print", "We Print for You"))
    centers = (px(500), px(990), px(1490), px(1980))
    for index, ((kind, label), cx) in enumerate(zip(labels, centers)):
        _draw_step_icon(draw, (cx, steps_y), kind, scale)
        box = draw.textbbox((0, 0), label, font=_font(px(27), bold=True))
        draw.text((cx - (box[2]-box[0])//2, steps_y + px(63)), label, font=_font(px(27), bold=True), fill="#294B3A")
        if index < 3:
            draw.line((cx + px(95), steps_y, centers[index+1] - px(95), steps_y), fill="#C9DCC4", width=max(1, px(3)))

    _center_text(draw, px(2740), public_upload_url(shop), _font(px(29)), "#62736A", w, max_width=px(1840))

    divider_y = px(3020)
    draw.line((px(310), divider_y, px(2170), divider_y), fill="#D7E3D4", width=max(1, px(3)))
    _center_text(draw, divider_y + px(70), design.bottom_tagline, _font(px(42), bold=True), "#286547", w, max_width=px(1700))

    # Decorative waves and leaves remain below the information hierarchy.
    wave = [(0, px(3295)), (px(450), px(3250)), (px(920), px(3335)), (px(1450), px(3260)), (px(1980), px(3320)), (w, px(3260)), (w, h), (0, h)]
    draw.polygon(wave, fill="#DCEFD2")
    draw.arc((px(2010), px(3160), px(2300), px(3440)), 210, 335, fill="#75A56F", width=max(1, px(7)))
    draw.ellipse((px(2110), px(3200), px(2225), px(3260)), fill="#A8CD94")
    draw.ellipse((px(2180), px(3260), px(2310), px(3325)), fill="#90BD7E")
    return poster
