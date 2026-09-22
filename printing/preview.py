import io
import logging

import pymupdf
from django.core.files.base import ContentFile
from PIL import Image, ImageDraw, ImageFont, ImageOps

logger = logging.getLogger("printing")


class PreviewError(Exception):
    """Raised when a protected preview cannot be safely generated."""


def _read_original(job):
    if not job.document:
        raise PreviewError("Document is unavailable")
    try:
        with job.document.storage.open(job.document.name, "rb") as source:
            return source.read()
    except Exception as exc:
        logger.warning("Document read failed", extra={"job_uuid": str(job.uuid)})
        raise PreviewError("Document is unavailable") from exc


def get_page_count(job):
    if job.file_type != "pdf":
        return 1
    try:
        with pymupdf.open(stream=_read_original(job), filetype="pdf") as document:
            if len(document) < 1:
                raise PreviewError("PDF has no printable pages")
            return len(document)
    except PreviewError:
        raise
    except Exception as exc:
        logger.warning("PDF inspection failed", extra={"job_uuid": str(job.uuid)})
        raise PreviewError("PDF preview could not be generated") from exc


def preview_artifact_name(job, page_number):
    return f"printpreviews/{job.uuid}/preview-{page_number:04d}.png"


def _watermark(image, job):
    image = image.convert("RGBA")
    overlay = Image.new("RGBA", image.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)
    label = f"PRINTEZE PREVIEW  -  REQUEST {job.request_code}"
    try:
        font = ImageFont.load_default(size=max(16, image.width // 55))
    except TypeError:
        font = ImageFont.load_default()
    box = draw.textbbox((0, 0), label, font=font)
    width = box[2] - box[0]
    x = max(18, (image.width - width) // 2)
    y = max(18, image.height - (box[3] - box[1]) - 28)
    draw.rounded_rectangle((x - 14, y - 8, x + width + 14, y + (box[3] - box[1]) + 8), radius=8, fill=(255, 255, 255, 135))
    draw.text((x, y), label, font=font, fill=(22, 37, 31, 95))
    return Image.alpha_composite(image, overlay).convert("RGB")


def _render_open_pdf_page(document, job, page_number, *, preview):
    if page_number < 1 or page_number > len(document):
        raise PreviewError("Page does not exist")
    zoom = 1.6 if preview else 2.4
    pixmap = document[page_number - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    image = Image.open(io.BytesIO(pixmap.tobytes("png")))
    if preview:
        image = _watermark(image, job)
    output = io.BytesIO()
    # A moderate compression level gets the first preview on screen much faster
    # than Pillow's exhaustive optimizer; object storage handles the transfer.
    image.save(output, format="PNG", compress_level=3)
    return output.getvalue()


def _render_pdf_page(job, page_number, *, preview):
    try:
        with pymupdf.open(stream=_read_original(job), filetype="pdf") as document:
            return _render_open_pdf_page(document, job, page_number, preview=preview)
    except PreviewError:
        raise
    except Exception as exc:
        logger.warning("PDF page rendering failed", extra={"job_uuid": str(job.uuid), "page": page_number})
        raise PreviewError("PDF page could not be rendered") from exc


def _render_image(job, *, preview):
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(_read_original(job))))
        if preview:
            image.thumbnail((1800, 2200), Image.Resampling.LANCZOS)
            image = _watermark(image, job)
        else:
            image = image.convert("RGB")
        output = io.BytesIO()
        image.save(output, format="PNG", compress_level=3)
        return output.getvalue()
    except PreviewError:
        raise
    except Exception as exc:
        logger.warning("Image rendering failed", extra={"job_uuid": str(job.uuid)})
        raise PreviewError("Image preview could not be generated") from exc


def ensure_preview_page(job, page_number):
    if job.file_type != "pdf" and page_number != 1:
        raise PreviewError("Page does not exist")
    storage = job.document.storage
    artifact = preview_artifact_name(job, page_number)
    if not storage.exists(artifact):
        data = _render_pdf_page(job, page_number, preview=True) if job.file_type == "pdf" else _render_image(job, preview=True)
        storage.save(artifact, ContentFile(data))
    return artifact


def prepare_preview(job):
    """Return page count and warm page one with a single source-object read."""
    if job.file_type != "pdf":
        ensure_preview_page(job, 1)
        return 1

    storage = job.document.storage
    first_artifact = preview_artifact_name(job, 1)
    try:
        with pymupdf.open(stream=_read_original(job), filetype="pdf") as document:
            if len(document) < 1:
                raise PreviewError("PDF has no printable pages")
            if not storage.exists(first_artifact):
                data = _render_open_pdf_page(document, job, 1, preview=True)
                storage.save(first_artifact, ContentFile(data))
            return len(document)
    except PreviewError:
        raise
    except Exception as exc:
        logger.warning("PDF preview preparation failed", extra={"job_uuid": str(job.uuid)})
        raise PreviewError("PDF preview could not be generated") from exc


def get_preview_page(job, page_number):
    artifact = ensure_preview_page(job, page_number)
    with job.document.storage.open(artifact, "rb") as cached:
        return cached.read()


def get_print_page(job, page_number):
    if job.file_type != "pdf" and page_number != 1:
        raise PreviewError("Page does not exist")
    return _render_pdf_page(job, page_number, preview=False) if job.file_type == "pdf" else _render_image(job, preview=False)


def delete_preview_artifacts(job):
    storage = job.document.storage
    prefix = f"printpreviews/{job.uuid}"
    try:
        try:
            directories, files = storage.listdir(prefix)
        except FileNotFoundError:
            directories, files = [], []
        for filename in files:
            storage.delete(f"{prefix}/{filename}")
        for directory in directories:
            _, nested_files = storage.listdir(f"{prefix}/{directory}")
            for filename in nested_files:
                storage.delete(f"{prefix}/{directory}/{filename}")
        logger.info("Preview artifacts deleted", extra={"job_uuid": str(job.uuid)})
        return True
    except Exception:
        logger.exception("Preview artifact deletion failed", extra={"job_uuid": str(job.uuid)})
        return False
