from django.core.exceptions import PermissionDenied

from printing.models import PrintJob, StaffProfile


def jobs_for_user(user):
    if user.is_superuser:
        return PrintJob.objects.select_related("shop", "completed_by")
    profile = getattr(user, "staff_profile", None)
    if not profile or not profile.is_active or not profile.shop_id:
        raise PermissionDenied("No active shop is assigned to this account.")
    if profile.role == StaffProfile.Role.SUPERADMIN:
        return PrintJob.objects.select_related("shop", "completed_by")
    return PrintJob.objects.select_related("shop", "completed_by").filter(shop=profile.shop)


def document_unavailable_reason(job):
    if job.status == PrintJob.Status.COMPLETED:
        return "This print request has been completed and the uploaded document has been removed from Printezy storage."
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
