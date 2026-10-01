"""PDF limits shared by upload preparation and the selection UI."""

import math

from .conversion import ConversionError

MAX_PDF_PAGES = 500
MAX_PDF_PAGE_PIXELS = 40_000_000
PDF_VALIDATION_DPI = 300
PDF_PAGE_LIMIT_MESSAGE = "This PDF has too many pages. Choose a PDF with 500 pages or fewer."
PDF_PIXEL_LIMIT_MESSAGE = "This PDF contains a page that is too large. Choose a PDF with smaller pages."


class PDFLimitError(ConversionError):
    pass


def validate_pdf_limits(document):
    if len(document) > MAX_PDF_PAGES:
        raise PDFLimitError(PDF_PAGE_LIMIT_MESSAGE)
    scale = PDF_VALIDATION_DPI / 72
    for page in document:
        width, height = page.rect.width * scale, page.rect.height * scale
        if (not math.isfinite(width) or not math.isfinite(height)
                or width <= 0 or height <= 0
                # Ignore floating point noise at integer pixel boundaries.
                or math.ceil(width - 1e-7) * math.ceil(height - 1e-7) > MAX_PDF_PAGE_PIXELS):
            raise PDFLimitError(PDF_PIXEL_LIMIT_MESSAGE)
