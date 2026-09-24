from unittest.mock import patch

import qrcode
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from printing.models import Shop

from .models import QRDesign
from . import qr_poster
from .qr_poster import (
    FIXED_INSTRUCTION,
    FIXED_TAGLINE,
    POSTER_SIZE,
    POSTER_TYPE,
    PREVIEW_SIZE,
    PosterSettings,
    make_qr_image,
    public_upload_url,
    render_poster,
    validate_settings,
)


class QRPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        owner = get_user_model().objects.create_user("qr-owner", password="test-password")
        cls.shop = Shop.objects.create(
            owner=owner,
            name="Shri Balaji Digital Printing and Photocopy Centre",
            slug="shri-balaji-digital-printing",
            locality="Rasoi",
            state="Haryana",
        )
        cls.owner = owner

    def setUp(self):
        self.client.force_login(self.owner)

    def test_default_page_has_poster_actions_and_closed_editor(self):
        response = self.client.get(reverse("business:qr"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="qr-live-preview"')
        self.assertContains(response, 'id="qr-customize"')
        self.assertContains(response, 'aria-expanded="false"')
        self.assertContains(response, 'id="qr-customization-panel" aria-label="Customize QR" hidden')
        self.assertNotContains(response, 'class="status status-active"')
        self.assertContains(response, "Download Poster")
        self.assertContains(response, "Print Poster")
        self.assertContains(response, "QR Colour")
        self.assertContains(response, "Background Style")
        self.assertContains(response, "Center Printer Logo")
        self.assertContains(response, "Corner Style")
        self.assertContains(response, "Show Shop Name")
        self.assertNotContains(response, "Tagline / Instruction")
        self.assertNotContains(response, "Tagline at Bottom")
        self.assertNotContains(response, "What Customers Can Do")
        self.assertNotContains(response, "Customer upload URL")

    def test_save_preserves_design_and_ignores_obsolete_tagline_fields(self):
        design = QRDesign.objects.create(
            shop=self.shop,
            instruction_text="Old custom instruction",
            bottom_tagline="Old custom footer",
        )
        response = self.client.post(reverse("business:qr_design_save"), {
            "qr_foreground_color": "#1D4ED8",
            "poster_background_style": "gradient",
            "show_center_logo": "false",
            "corner_style": "circle",
            "show_shop_name": "false",
            "instruction_text": "Tampered instruction",
            "bottom_tagline": "Tampered footer",
        })
        self.assertEqual(response.status_code, 200)
        design.refresh_from_db()
        self.assertEqual(design.qr_foreground_color, "#1D4ED8")
        self.assertEqual(design.poster_background_style, "gradient")
        self.assertFalse(design.show_center_logo)
        self.assertEqual(design.corner_style, "circle")
        self.assertFalse(design.show_shop_name)
        self.assertEqual(design.instruction_text, "Old custom instruction")
        self.assertEqual(design.bottom_tagline, "Old custom footer")
        self.assertNotIn("instruction_text", response.json()["settings"])
        self.assertEqual(self.client.get(reverse("business:qr")).context["design"]["qr_foreground_color"], "#1D4ED8")

    def test_poster_uses_fixed_copy_in_preview_and_export(self):
        design = QRDesign.objects.create(
            shop=self.shop,
            instruction_text="Old custom instruction",
            bottom_tagline="Old custom footer",
        )
        self.assertNotIn("instruction_text", PosterSettings.from_model(design).as_dict())
        for size in (PREVIEW_SIZE, POSTER_SIZE):
            with patch("business.qr_poster._center_text", wraps=qr_poster._center_text) as center_text:
                poster = render_poster(self.shop, PosterSettings.from_model(design), size)
            text = [call.args[2] for call in center_text.call_args_list]
            self.assertEqual(poster.size, size)
            self.assertIn(FIXED_INSTRUCTION, text)
            self.assertIn(FIXED_TAGLINE, text)
            self.assertNotIn("Old custom instruction", text)
            self.assertNotIn("Old custom footer", text)
            self.assertFalse(any("https://" in value for value in text))
        self.assertGreater(POSTER_TYPE["shop_name"], 76)
        self.assertGreater(POSTER_TYPE["step_label"], 27)
        response = self.client.get(reverse("business:qr_poster_image"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response.content.startswith(b"\x89PNG"))

    def test_invalid_qr_colour_is_rejected(self):
        with self.assertRaises(ValidationError):
            validate_settings({"qr_foreground_color": "#FFFFFF"})

    def test_every_qr_style_preserves_encoded_modules_outside_logo(self):
        url = public_upload_url(self.shop)
        expected_qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=1, border=4)
        expected_qr.add_data(url)
        expected_qr.make(fit=True)
        matrix = expected_qr.get_matrix()
        count = len(matrix)
        for style in ("square", "rounded", "circle"):
            for show_logo in (False, True):
                settings = PosterSettings(qr_foreground_color="#1D4ED8", corner_style=style, show_center_logo=show_logo)
                image = make_qr_image(url, settings, 1270)
                module_size = image.width // count
                for y, row in enumerate(matrix):
                    for x, dark in enumerate(row):
                        # The white logo backing may cover central data modules;
                        # QR error correction H is reserved for that small area.
                        if show_logo and abs(x - count / 2) < count * .085 and abs(y - count / 2) < count * .085:
                            continue
                        pixel = image.getpixel((x * module_size + module_size // 2, y * module_size + module_size // 2))
                        self.assertEqual(pixel != (255, 255, 255), dark, (style, show_logo, x, y))
