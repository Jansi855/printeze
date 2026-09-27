import logging
import secrets
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import PrintJob, Shop
from .preview import delete_preview_artifacts
from .pricing import pricing_snapshot

logger = logging.getLogger("printing")


def generate_request_code():
    for _ in range(30):
        code = f"{secrets.randbelow(10000):04d}"
        if not PrintJob.objects.filter(request_code=code, status__in=[PrintJob.Status.PENDING, PrintJob.Status.PRINTING]).exists():
            return code
    raise RuntimeError("Could not allocate a request code. Please try again.")


class UploadFailed(Exception):
    pass


class ShopUnavailable(UploadFailed):
    pass


def create_print_jobs(*, form, shop):
    """Save the validated selection together, retaining each job's file lifecycle."""
    batch = uuid.uuid4()
    jobs = []
    preferences = {name: form.cleaned_data[name] for name in (
        "customer_name", "color_mode", "copies", "paper_size", "print_side",
        "page_range", "orientation", "comment",
    )}
    preferences["request_metadata"] = form.request_metadata
    expires_at = timezone.now() + timedelta(minutes=settings.PRINT_JOB_EXPIRY_MINUTES)
    tiers = list(shop.pricing_tiers.all())
    try:
        with transaction.atomic():
            locked_shop = Shop.objects.select_for_update().get(pk=shop.pk)
            if (locked_shop.status != Shop.Status.ACTIVE or not locked_shop.is_active
                    or not locked_shop.accepting_jobs):
                raise ShopUnavailable("This shop is no longer accepting print requests.")
            for uploaded in form.documents:
                filename = Path(uploaded.name).name[:255]
                price = pricing_snapshot(
                    file_type=Path(filename).suffix.lower().lstrip("."),
                    source=uploaded,
                    page_range=preferences["page_range"],
                    copies=preferences["copies"],
                    tiers=tiers,
                )
                job = PrintJob(
                    **preferences, shop=shop, upload_batch=batch,
                    request_code=generate_request_code(), document=uploaded,
                    original_filename=filename, file_type=Path(filename).suffix.lower().lstrip("."),
                    file_size=uploaded.size, expires_at=expires_at, **price,
                )
                jobs.append(job)
                job.save()
    except ShopUnavailable:
        raise
    except Exception as exc:
        # Database rollback does not roll back private storage writes.
        for job in jobs:
            if job.document and job.document._committed:
                try:
                    job.document.storage.delete(job.document.name)
                except Exception:
                    logger.exception("Failed to remove rolled-back upload", extra={"job_uuid": str(job.uuid)})
        logger.exception("Print upload batch failed", extra={"shop_id": shop.pk})
        raise UploadFailed from exc
    for job in jobs:
        logger.info("Print file uploaded and job created", extra={"job_uuid": str(job.uuid), "shop_id": shop.pk})
    return jobs


def create_print_jobs_from_storage(*, upload):
    """Create jobs for a verified resumable upload without copying its objects."""
    jobs = []
    expires_at = timezone.now() + timedelta(minutes=settings.PRINT_JOB_EXPIRY_MINUTES)
    tiers = list(upload.shop.pricing_tiers.all())
    for uploaded_file in upload.files.all():
        job = PrintJob(
            uuid=uploaded_file.job_uuid,
            **upload.preferences,
            shop=upload.shop,
            upload_batch=upload.upload_batch,
            request_code=generate_request_code(),
            document=uploaded_file.object_key,
            original_filename=uploaded_file.original_filename,
            file_type=Path(uploaded_file.original_filename).suffix.lower().lstrip("."),
            file_size=uploaded_file.file_size,
            expires_at=expires_at,
        )
        job.save()
        try:
            with job.document.storage.open(job.document.name, "rb") as source:
                price = pricing_snapshot(
                    file_type=job.file_type,
                    source=source,
                    page_range=job.page_range,
                    copies=job.copies,
                    tiers=tiers,
                )
            for field, value in price.items():
                setattr(job, field, value)
            job.save(update_fields=[*price, "updated_at"])
        except Exception:
            logger.exception(
                "Could not calculate print job pricing",
                extra={"job_uuid": str(job.uuid), "shop_id": upload.shop_id},
            )
        jobs.append(job)
    for job in jobs:
        logger.info(
            "Resumable print file verified and job created",
            extra={"job_uuid": str(job.uuid), "shop_id": upload.shop_id},
        )
    return jobs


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
