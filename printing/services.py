import logging
import secrets
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .conversion import OFFICE_EXTENSIONS, ConversionError, convert_office_file
from .models import PrintJob, Shop
from .preview import delete_preview_artifacts
from .pricing import actual_print_snapshot, pricing_snapshot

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
                stored_file = (
                    convert_office_file(uploaded, filename)
                    if Path(filename).suffix.lower() in OFFICE_EXTENSIONS else uploaded
                )
                stored_type = (
                    "pdf" if stored_file is not uploaded
                    else Path(filename).suffix.lower().lstrip(".")
                )
                price = pricing_snapshot(
                    file_type=stored_type,
                    source=stored_file,
                    page_range=preferences["page_range"],
                    copies=preferences["copies"],
                    tiers=tiers,
                )
                job = PrintJob(
                    **preferences, actual_copies=preferences["copies"], shop=shop, upload_batch=batch,
                    request_code=generate_request_code(), document=stored_file,
                    original_filename=filename, file_type=stored_type,
                    file_size=stored_file.size, expires_at=expires_at, **price,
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
        raise UploadFailed(str(exc) if isinstance(exc, ConversionError) else "") from exc
    for job in jobs:
        logger.info("Print file uploaded and job created", extra={"job_uuid": str(job.uuid), "shop_id": shop.pk})
    return jobs


def create_print_jobs_from_storage(*, upload):
    """Create jobs for a verified resumable upload without copying its objects."""
    jobs = []
    expires_at = timezone.now() + timedelta(minutes=settings.PRINT_JOB_EXPIRY_MINUTES)
    tiers = list(upload.shop.pricing_tiers.all())
    converted_keys = []
    originals_to_delete = []
    try:
        for uploaded_file in upload.files.all():
            filename = uploaded_file.original_filename
            file_type = Path(filename).suffix.lower().lstrip(".")
            object_key = uploaded_file.object_key
            file_size = uploaded_file.file_size
            if Path(filename).suffix.lower() in OFFICE_EXTENSIONS:
                with default_storage.open(object_key, "rb") as source:
                    converted = convert_office_file(source, filename)
                converted_key = default_storage.save(f"printjobs/{uploaded_file.job_uuid}/document.pdf", converted)
                converted_keys.append(converted_key)
                originals_to_delete.append(object_key)
                object_key, file_type, file_size = converted_key, "pdf", converted.size
            job = PrintJob(
                uuid=uploaded_file.job_uuid,
                **upload.preferences,
                actual_copies=upload.preferences["copies"],
                shop=upload.shop,
                upload_batch=upload.upload_batch,
                request_code=generate_request_code(),
                document=object_key,
                original_filename=filename,
                file_type=file_type,
                file_size=file_size,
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
    except Exception:
        for key in converted_keys:
            try:
                default_storage.delete(key)
            except Exception:
                logger.exception("Could not remove failed converted upload", extra={"object_key": key})
        raise

    def remove_originals():
        for key in originals_to_delete:
            try:
                default_storage.delete(key)
            except Exception:
                logger.exception("Could not remove converted upload source", extra={"object_key": key})

    transaction.on_commit(remove_originals)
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


@transaction.atomic
def complete_print_job(job, user, actual_copies=None, *, pages_per_copy=None):
    job = PrintJob.objects.select_for_update().select_related("shop").get(pk=job.pk)
    if job.status not in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING}:
        return False
    quantities = actual_print_snapshot(
        job,
        job.effective_copies if actual_copies is None else actual_copies,
        pages_per_copy=pages_per_copy,
    )
    if not delete_preview_artifacts(job):
        return False
    if not delete_print_file(job):
        return False
    job.status = PrintJob.Status.COMPLETED
    job.printed_at = timezone.now()
    job.completed_by = user
    for field, value in quantities.items():
        setattr(job, field, value)
    job.save(update_fields=["status", "printed_at", "completed_by", "updated_at", *quantities])
    from business.services import audit
    audit("JOB_COMPLETED", actor=user, shop=job.shop, obj=job,
          metadata={"request_code": job.request_code, "requested_copies": job.copies,
                    "actual_copies": job.actual_copies, "physical_pages": job.billable_pages,
                    "amount": str(job.estimated_price)})
    logger.info("Print job completed", extra={"job_uuid": str(job.uuid), "user_id": user.pk})
    return True


@transaction.atomic
def adjust_print_details(job, user, copies, reason="", expected_updated_at=None, pages_per_copy=None):
    from django.core.exceptions import PermissionDenied, ValidationError
    from business.services import audit

    job = PrintJob.objects.select_for_update().select_related("shop").get(pk=job.pk)
    if job.shop.owner_id != user.pk or not user.is_active or user.is_superuser:
        raise PermissionDenied
    if not job.can_adjust_print_details:
        raise ValidationError("Print details can only be adjusted within 24 hours of completion.")
    if expected_updated_at and job.updated_at.isoformat() != expected_updated_at:
        raise ValidationError("This job changed. Review its current print details and try again.")
    previous_copies, previous_amount = job.effective_copies, job.estimated_price
    previous_pages = job.physical_pages
    quantities = actual_print_snapshot(job, copies, pages_per_copy=pages_per_copy)
    if all(getattr(job, field) == value for field, value in quantities.items()):
        return job
    for field, value in quantities.items():
        setattr(job, field, value)
    job.save(update_fields=[*quantities, "updated_at"])
    audit("JOB_PRINT_DETAILS_ADJUSTED", actor=user, shop=job.shop, obj=job, metadata={
        "requested_copies": job.copies, "previous_actual_copies": previous_copies,
        "new_actual_copies": copies, "previous_amount": str(previous_amount),
        "new_amount": str(job.estimated_price), "physical_pages": job.billable_pages,
        "previous_physical_pages": previous_pages,
        "reason": reason, "adjusted_at": timezone.now().isoformat(), "adjusted_by": user.pk,
    })
    return job


def expire_stale_print_jobs(queryset=None, *, retry_deletion=True):
    jobs = queryset if queryset is not None else PrintJob.objects.all()
    stale = Q(
        status__in=[PrintJob.Status.PENDING, PrintJob.Status.PRINTING, PrintJob.Status.FAILED],
        expires_at__lte=timezone.now(),
    )
    if retry_deletion:
        stale |= Q(status=PrintJob.Status.EXPIRED, document__gt="")

    expired = failed = 0
    for job_id in jobs.filter(stale).order_by("expires_at").values_list("pk", flat=True).iterator():
        transitioned, deletion_failed = _expire_stale_print_job(
            job_id, retry_deletion=retry_deletion
        )
        expired += transitioned
        failed += deletion_failed
    return expired, failed


@transaction.atomic
def _expire_stale_print_job(job_id, *, retry_deletion):
    job = PrintJob.objects.select_for_update().select_related("shop").get(pk=job_id)
    transitioned = (
        job.status in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING, PrintJob.Status.FAILED}
        and job.expires_at <= timezone.now()
    )
    retry = retry_deletion and job.status == PrintJob.Status.EXPIRED and bool(job.document)
    if not transitioned and not retry:
        return 0, 0

    if transitioned:
        job.status = PrintJob.Status.EXPIRED
        job.save(update_fields=["status", "updated_at"])
        from business.services import audit

        audit("JOB_EXPIRED", shop=job.shop, obj=job, metadata={"request_code": job.request_code})

    if not terminate_print_job(job, PrintJob.Status.EXPIRED):
        return int(transitioned), 1
    return int(transitioned), 0


@transaction.atomic
def terminate_print_job(job, status):
    if status not in {PrintJob.Status.CANCELLED, PrintJob.Status.EXPIRED, PrintJob.Status.FAILED}:
        raise ValueError("Unsupported terminal status")
    job = PrintJob.objects.select_for_update().get(pk=job.pk)
    if job.status == PrintJob.Status.COMPLETED:
        return False
    if not delete_preview_artifacts(job):
        return False
    if not delete_print_file(job):
        return False
    job.status = status
    job.save(update_fields=["status", "updated_at"])
    logger.info("Print job terminated", extra={"job_uuid": str(job.uuid), "status": status})
    return True
