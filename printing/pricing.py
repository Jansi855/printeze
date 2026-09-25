from decimal import Decimal

import pymupdf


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


def document_page_count(file_type, source):
    """Count pages where the uploaded format has a reliable page model."""
    normalized_type = (file_type or "").lower()
    if normalized_type in {"jpg", "jpeg", "png"}:
        return 1
    if normalized_type != "pdf":
        return None
    try:
        position = source.tell()
    except (AttributeError, OSError):
        position = None
    try:
        content = source.read()
        with pymupdf.open(stream=content, filetype="pdf") as document:
            return len(document) or None
    except Exception:
        return None
    finally:
        if position is not None:
            try:
                source.seek(position)
            except (AttributeError, OSError):
                pass


def rate_for_pages(tiers, page_count):
    if not page_count:
        return None
    applicable = None
    for tier in tiers:
        if tier.min_pages > page_count:
            break
        applicable = tier.rate_per_page
    return applicable


def pricing_snapshot(*, file_type, source, page_range, copies, tiers):
    source_pages = document_page_count(file_type, source)
    try:
        selected_pages = selected_page_count(page_range) if page_range else source_pages
    except (TypeError, ValueError):
        selected_pages = None
    billable_pages = selected_pages * copies if selected_pages else None
    rate = rate_for_pages(tiers, billable_pages)
    total = (Decimal(billable_pages) * rate).quantize(Decimal("0.01")) if rate else None
    return {
        "document_page_count": source_pages,
        "billable_pages": billable_pages,
        "rate_per_page": rate,
        "estimated_price": total,
    }
