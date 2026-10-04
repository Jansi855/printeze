from decimal import Decimal

import pymupdf

from .pdf_limits import PDFLimitError, validate_pdf_limits
from .processing import ProcessingBusy, local_document, processing_slot

MAX_COUNTED_PAGES = 10000


def selected_page_count(page_range):
    """Return the number of unique pages in a normalized customer range."""
    pages = set()
    for raw_part in (page_range or "").split(","):
        part = raw_part.strip()
        if not part:
            raise ValueError("Empty page range segment")
        if "-" in part:
            pieces = [piece.strip() for piece in part.split("-")]
            if len(pieces) != 2:
                raise ValueError("Invalid page range")
            start, end = (int(piece) for piece in pieces)
        else:
            start = end = int(part)
        if start < 1 or end < start or end > MAX_COUNTED_PAGES:
            raise ValueError("Invalid page range")
        pages.update(range(start, end + 1))
    if not pages:
        raise ValueError("Page range is empty")
    return len(pages)


def document_page_count(file_type, source, *, validate_raster=False):
    """Count pages where the uploaded format has a reliable page model."""
    normalized_type = (file_type or "").lower()
    if normalized_type in {"jpg", "jpeg", "png"}:
        return 1
    if normalized_type != "pdf":
        return None
    cached = getattr(source, "_validated_document_pages", None)
    if cached is not None:
        return cached
    try:
        position = source.tell()
    except (AttributeError, OSError):
        position = None
    try:
        with processing_slot(), local_document(source) as path:
            with pymupdf.open(filename=str(path), filetype="pdf") as document:
                validate_pdf_limits(document, validate_raster=validate_raster)
                return len(document) or None
    except (PDFLimitError, ProcessingBusy):
        raise
    except Exception:
        return None
    finally:
        if position is not None:
            try:
                source.seek(position)
            except (AttributeError, OSError):
                pass


def tiers_for_print(tiers, color_mode="BW", paper_size="A4"):
    """Select one complete schedule; specific rates replace the default schedule."""
    tiers = list(tiers)
    specific = [tier for tier in tiers if tier.color_mode == color_mode and tier.paper_size == paper_size]
    selected = specific or [tier for tier in tiers if not tier.color_mode and not tier.paper_size]
    return sorted(selected, key=lambda tier: tier.min_pages)


def rate_for_pages(tiers, page_count, color_mode="BW", paper_size="A4"):
    if not page_count:
        return None
    applicable = None
    for tier in tiers_for_print(tiers, color_mode, paper_size):
        if tier.min_pages > page_count:
            break
        applicable = tier.rate_per_page
    return applicable


def pricing_snapshot(*, file_type, source, page_range, copies, tiers, color_mode="BW", paper_size="A4"):
    source_pages = document_page_count(file_type, source, validate_raster=True)
    try:
        selected_pages = selected_page_count(page_range) if page_range else source_pages
    except (TypeError, ValueError):
        selected_pages = None
    billable_pages = selected_pages * copies if selected_pages else None
    rate = rate_for_pages(tiers, billable_pages, color_mode, paper_size)
    total = (Decimal(billable_pages) * rate).quantize(Decimal("0.01")) if rate else None
    return {
        "document_page_count": source_pages,
        "billable_pages": billable_pages,
        "rate_per_page": rate,
        "estimated_price": total,
    }


def default_pages_per_copy(job):
    """Return the retained or detected page count for one printed copy."""
    if job.billable_pages is not None and job.effective_copies:
        if job.billable_pages % job.effective_copies == 0:
            return job.billable_pages // job.effective_copies
        return None
    try:
        return selected_page_count(job.page_range) if job.page_range else job.document_page_count
    except (TypeError, ValueError):
        return None


def actual_print_snapshot(job, copies, *, pages_per_copy=None):
    """Reprice retained quantities with the existing shop tier engine, without file IO."""
    from django.core.exceptions import ValidationError

    if isinstance(copies, bool) or not isinstance(copies, int) or not 1 <= copies <= 32767:
        raise ValidationError("Actual copies must be a whole number between 1 and 32767.")
    # Preserve a manually corrected page count as well as automatic page selection.
    if pages_per_copy is not None:
        if isinstance(pages_per_copy, bool) or not isinstance(pages_per_copy, int) or not 1 <= pages_per_copy <= 200000:
            raise ValidationError("Printed pages per copy must be a whole number between 1 and 200000.")
        pages = pages_per_copy * copies
    elif job.billable_pages is not None:
        retained_pages_per_copy = default_pages_per_copy(job)
        if retained_pages_per_copy is None:
            if copies != job.effective_copies:
                raise ValidationError("Correct chargeable pages to a multiple of the current copies before changing copies.")
            pages = job.billable_pages
        else:
            pages = retained_pages_per_copy * copies
    else:
        per_copy = default_pages_per_copy(job)
        pages = per_copy * copies if per_copy else None
    # Retain an existing quote when quantity is unchanged; price edits remain explicit.
    if (copies == job.effective_copies and (pages_per_copy is None or pages == job.billable_pages)
            and job.estimated_price is not None):
        rate, amount = job.rate_per_page, job.estimated_price
    else:
        rate = rate_for_pages(job.shop.pricing_tiers.all(), pages, job.color_mode, job.paper_size)
        amount = (Decimal(pages) * rate).quantize(Decimal("0.01")) if rate is not None else None
        if job.estimated_price is not None and amount is None:
            raise ValidationError("Configure shop pricing and page count before changing copies.")
    if pages is not None and pages > 2147483647:
        raise ValidationError("The calculated page count exceeds the supported job total.")
    if amount is not None and amount > Decimal("9999999999.99"):
        raise ValidationError("The calculated amount exceeds the supported job total.")
    return {"actual_copies": copies, "billable_pages": pages, "rate_per_page": rate, "estimated_price": amount}
