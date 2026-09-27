from django.core.exceptions import PermissionDenied

from printing.models import PrintJob, Shop


def shops_for_user(user):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied("An active account is required.")
    if user.is_superuser:
        raise PermissionDenied("Platform administrators cannot access print operations.")
    return Shop.objects.filter(owner=user, status=Shop.Status.ACTIVE, is_active=True)


def jobs_for_user(user):
    shops = shops_for_user(user)
    if not shops.exists():
        raise PermissionDenied("An approved store is required to access print requests.")
    return PrintJob.objects.select_related("shop", "completed_by").filter(shop__in=shops)


def document_unavailable_reason(job):
    if job.status == PrintJob.Status.COMPLETED:
        return "This print request has been completed and the uploaded document has been removed from Printeze storage."
    if job.status == PrintJob.Status.CANCELLED:
        return "This print request was cancelled and its uploaded document has been removed."
    if job.status == PrintJob.Status.EXPIRED or job.is_expired:
        return "This print request has expired and the uploaded document is no longer available."
    if job.status not in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING}:
        return "This document is not available for preview or printing."
    if not job.document:
        return "The uploaded document has already been removed."
    try:
        if not job.document.storage.exists(job.document.name):
            return "The uploaded document has already been removed."
    except Exception:
        return "The document storage service is temporarily unavailable."
    return None
