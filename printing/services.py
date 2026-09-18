import logging
import secrets
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import PrintJob
from .preview import delete_preview_artifacts

logger = logging.getLogger("printing")


def generate_request_code():
    for _ in range(30):
        code = f"{secrets.randbelow(10000):04d}"
        if not PrintJob.objects.filter(request_code=code, status__in=[PrintJob.Status.PENDING, PrintJob.Status.PRINTING]).exists():
            return code
    raise RuntimeError("Could not allocate a request code. Please try again.")


def create_print_job(*, form, shop):
    with transaction.atomic():
        job = form.save(commit=False)
        job.shop = shop
        job.request_code = generate_request_code()
        job.original_filename = Path(form.cleaned_data["document"].name).name[:255]
        job.file_type = Path(job.original_filename).suffix.lower().lstrip(".")
        job.file_size = form.cleaned_data["document"].size
        job.expires_at = timezone.now() + timedelta(minutes=settings.PRINT_JOB_EXPIRY_MINUTES)
        job.save()
    logger.info("Print file uploaded and job created", extra={"job_uuid": str(job.uuid), "shop_id": shop.pk})
    return job


def delete_print_file(job):
    if not job.document:
        logger.info("Print file already absent", extra={"job_uuid": str(job.uuid)})
        return True
    storage = job.document.storage
    name = job.document.name
    try:
        if storage.exists(name):
            storage.delete(name)
        job.document = ""
        job.save(update_fields=["document", "updated_at"])
        logger.info("Print file deleted", extra={"job_uuid": str(job.uuid)})
        from business.services import audit
        audit("FILE_DELETION_SUCCEEDED", shop=job.shop, obj=job, metadata={"request_code": job.request_code})
        return True
    except Exception:
        logger.exception("Print file deletion failed", extra={"job_uuid": str(job.uuid)})
        try:
            from business.services import audit
            audit("FILE_DELETION_FAILED", shop=job.shop, obj=job, metadata={"request_code": job.request_code})
        except Exception:
            logger.exception("Could not persist deletion failure audit event", extra={"job_uuid": str(job.uuid)})
        return False


def complete_print_job(job, user):
    if not delete_preview_artifacts(job):
        return False
    if not delete_print_file(job):
        return False
    job.status = PrintJob.Status.COMPLETED
    job.printed_at = timezone.now()
    job.completed_by = user
    job.save(update_fields=["status", "printed_at", "completed_by", "updated_at"])
    logger.info("Print job completed", extra={"job_uuid": str(job.uuid), "user_id": user.pk})
    return True


def terminate_print_job(job, status):
    if status not in {PrintJob.Status.CANCELLED, PrintJob.Status.EXPIRED, PrintJob.Status.FAILED}:
        raise ValueError("Unsupported terminal status")
    if not delete_preview_artifacts(job):
        return False
    if not delete_print_file(job):
        return False
    job.status = status
    job.save(update_fields=["status", "updated_at"])
    logger.info("Print job terminated", extra={"job_uuid": str(job.uuid), "status": status})
    return True
