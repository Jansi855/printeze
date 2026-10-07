import logging
import secrets
import time
import uuid
from core.observability import observed
from analytics.measurements import measure_batch, measure_file
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .conversion import OFFICE_EXTENSIONS, ConversionError, convert_office_file
from .models import PrintJob, PrintSubmission, Shop
from .preview import delete_preview_artifacts
from .pricing import actual_print_snapshot, pricing_snapshot
from .processing import ProcessingBusy
from .cleanup_journal import forget_storage_write, save_tracked_file, track_storage_write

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


class SubmissionInProgress(UploadFailed):
    pass


@dataclass
class PreparedPrintFile:
    job_uuid: uuid.UUID
    original_filename: str
    object_key: str
    file_type: str
    file_size: int
    price: dict


@dataclass
class PreparedPrintBatch:
    files: list[PreparedPrintFile] = field(default_factory=list)
    staged_keys: list[str] = field(default_factory=list)
    originals_to_delete: list[str] = field(default_factory=list)


def new_batch_deadline():
    return time.monotonic() + settings.PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS


def _remaining_conversion_timeout(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ConversionError("The documents took too long to process. Try uploading PDFs instead.")
    return min(settings.OFFICE_CONVERSION_TIMEOUT_SECONDS, remaining)


def _check_batch_deadline(deadline):
    if deadline - time.monotonic() <= 0:
        raise ConversionError("The documents took too long to process. Try uploading PDFs instead.")


def _delete_staged_files(keys):
    for key in keys:
        try:
            default_storage.delete(key)
            forget_storage_write(key)
        except Exception:
            _record_deletion_retry(key)
            logger.exception("Could not remove uncommitted print file", extra={"object_key": key})


def delete_replaced_uploads(keys):
    for key in keys:
        try:
            default_storage.delete(key)
            forget_storage_write(key)
        except Exception:
            _record_deletion_retry(key)
            logger.exception("Could not remove replaced upload source", extra={"object_key": key})


def _record_deletion_retry(key):
    try:
        track_storage_write(key, ready=True)
    except Exception:
        # A pre-save intent (or the original upload row) remains available for
        # cleanup. In particular, after-commit callbacks must never propagate
        # into a handler that discards documents for already-committed jobs.
        logger.exception("Could not mark storage deletion ready for retry", extra={"object_key": key})


def _prepare_saved_file(*, job_uuid, filename, file_type, file_size, object_key,
                        preferences, tiers, deadline, source=None):
    _check_batch_deadline(deadline)
    def inspect(document_source):
        return pricing_snapshot(
            file_type=file_type,
            source=document_source,
            page_range=preferences["page_range"],
            copies=preferences["copies"],
            tiers=tiers,
            color_mode=preferences["color_mode"],
            paper_size=preferences["paper_size"],
        )
    if file_type != "pdf" or source is not None:
        price = inspect(source)
    else:
        with default_storage.open(object_key, "rb") as stored_source:
            price = inspect(stored_source)
    _check_batch_deadline(deadline)
    return PreparedPrintFile(
        job_uuid=job_uuid,
        original_filename=filename,
        object_key=object_key,
        file_type=file_type,
        file_size=file_size,
        price=price,
    )


def prepare_print_files(*, form, shop, deadline=None):
    """Convert, stage, and price direct uploads without opening a transaction."""
    deadline = deadline or new_batch_deadline()
    batch = PreparedPrintBatch()
    preferences = {name: form.cleaned_data[name] for name in (
        "customer_name", "color_mode", "copies", "paper_size", "print_side",
        "page_range", "orientation", "comment",
    )}
    tiers = list(shop.pricing_tiers.all())
    try:
        uploads = [
            (uploaded, Path(uploaded.name).name[:255], uuid.uuid4())
            for uploaded in form.documents
        ]
        for uploaded, filename, job_uuid in uploads:
            with measure_file(job_uuid, Path(filename).suffix.lower().lstrip(".")):
                _check_batch_deadline(deadline)
                is_office = Path(filename).suffix.lower() in OFFICE_EXTENSIONS
                stored_file = (
                    convert_office_file(
                        uploaded,
                        filename,
                        timeout=_remaining_conversion_timeout(deadline),
                    )
                    if is_office else uploaded
                )
                try:
                    _check_batch_deadline(deadline)
                    file_type = "pdf" if is_office else Path(filename).suffix.lower().lstrip(".")
                    file_size = stored_file.size
                    object_key = save_tracked_file(
                        f"printjobs/{job_uuid}/document.{file_type}", stored_file,
                    )
                    batch.staged_keys.append(object_key)
                    batch.files.append(_prepare_saved_file(
                        job_uuid=job_uuid,
                        filename=filename,
                        file_type=file_type,
                        file_size=file_size,
                        object_key=object_key,
                        preferences=preferences,
                        tiers=tiers,
                        deadline=deadline,
                        source=stored_file,
                    ))
                finally:
                    if is_office:
                        stored_file.close()
        return batch
    except Exception:
        _delete_staged_files(batch.staged_keys)
        raise


def prepare_print_jobs_from_storage(*, upload, deadline=None):
    """Prepare verified resumable files without creating rows or holding locks."""
    deadline = deadline or new_batch_deadline()
    batch = PreparedPrintBatch()
    tiers = list(upload.shop.pricing_tiers.all())
    try:
        for uploaded_file in upload.files.all():
            with measure_file(uploaded_file.job_uuid, Path(uploaded_file.original_filename).suffix.lower().lstrip(".")):
                _check_batch_deadline(deadline)
                filename = uploaded_file.original_filename
                extension = Path(filename).suffix.lower()
                file_type = extension.lstrip(".")
                object_key = uploaded_file.object_key
                file_size = uploaded_file.file_size
                if extension in OFFICE_EXTENSIONS:
                    with default_storage.open(object_key, "rb") as source:
                        converted = convert_office_file(
                            source,
                            filename,
                            timeout=_remaining_conversion_timeout(deadline),
                        )
                    try:
                        _check_batch_deadline(deadline)
                        converted_size = converted.size
                        converted_key = save_tracked_file(
                            f"printjobs/{uploaded_file.job_uuid}/prepared/{uuid.uuid4().hex}/document.pdf",
                            converted,
                        )
                        batch.staged_keys.append(converted_key)
                        batch.originals_to_delete.append(object_key)
                        batch.files.append(_prepare_saved_file(
                            job_uuid=uploaded_file.job_uuid,
                            filename=filename,
                            file_type="pdf",
                            file_size=converted_size,
                            object_key=converted_key,
                            preferences=upload.preferences,
                            tiers=tiers,
                            deadline=deadline,
                            source=converted,
                        ))
                    finally:
                        converted.close()
                    continue
                batch.files.append(_prepare_saved_file(
                    job_uuid=uploaded_file.job_uuid,
                    filename=filename,
                    file_type=file_type,
                    file_size=file_size,
                    object_key=object_key,
                    preferences=upload.preferences,
                    tiers=tiers,
                    deadline=deadline,
                ))
        return batch
    except Exception:
        _delete_staged_files(batch.staged_keys)
        raise


def persist_prepared_jobs(*, prepared, shop, upload_batch, preferences, expires_at):
    """Write only database rows for files that have already been stored and priced."""
    jobs = []
    for item in prepared.files:
        job = PrintJob(
            uuid=item.job_uuid,
            **preferences,
            actual_copies=preferences["copies"],
            shop=shop,
            upload_batch=upload_batch,
            request_code=generate_request_code(),
            document=item.object_key,
            original_filename=item.original_filename,
            file_type=item.file_type,
            file_size=item.file_size,
            expires_at=expires_at,
            **item.price,
        )
        job.save()
        transaction.on_commit(lambda key=item.object_key: forget_storage_write(key))
        jobs.append(job)
    return jobs


def _reserve_print_submission(*, shop, session_key_hash, submission_token):
    now = timezone.now()
    reservation_timeout = timedelta(
        seconds=max(120, settings.PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS + 60),
    )
    lookup = {
        "shop": shop,
        "session_key_hash": session_key_hash,
        "submission_token": submission_token,
    }
    try:
        with transaction.atomic():
            return PrintSubmission.objects.create(
                **lookup,
                expires_at=now + timedelta(days=30),
            ), True
    except IntegrityError:
        with transaction.atomic():
            submission = PrintSubmission.objects.select_for_update().get(**lookup)
            if submission.status == PrintSubmission.Status.COMPLETED:
                return submission, False
            if (submission.status == PrintSubmission.Status.PROCESSING
                    and submission.updated_at > now - reservation_timeout):
                raise SubmissionInProgress("This print request is already being processed. Please retry shortly.")
            submission.status = PrintSubmission.Status.PROCESSING
            submission.first_job = None
            submission.upload_batch = uuid.uuid4()
            submission.expires_at = now + timedelta(days=30)
            submission.save(update_fields=[
                "status", "first_job", "upload_batch", "expires_at", "updated_at",
            ])
            return submission, True


def _mark_submission_failed(submission, upload_batch):
    if submission is not None:
        PrintSubmission.objects.filter(
            pk=submission.pk,
            upload_batch=upload_batch,
            status=PrintSubmission.Status.PROCESSING,
        ).update(status=PrintSubmission.Status.FAILED, updated_at=timezone.now())


@observed("upload.direct")
@measure_batch
def create_print_jobs(*, form, shop, session_key_hash=None):
    """Prepare files without locks, then persist the batch after rechecking the shop."""
    preferences = {name: form.cleaned_data[name] for name in (
        "customer_name", "color_mode", "copies", "paper_size", "print_side",
        "page_range", "orientation", "comment",
    )}
    preferences["request_metadata"] = form.request_metadata
    submission = None
    if session_key_hash and form.cleaned_data.get("submission_token"):
        submission, owns_reservation = _reserve_print_submission(
            shop=shop,
            session_key_hash=session_key_hash,
            submission_token=form.cleaned_data["submission_token"],
        )
        if not owns_reservation:
            jobs = list(PrintJob.objects.filter(upload_batch=submission.upload_batch).order_by("created_at", "pk"))
            if jobs:
                return jobs
            raise UploadFailed("This print request has already completed.")

    batch = submission.upload_batch if submission else uuid.uuid4()
    prepared = None
    try:
        prepared = prepare_print_files(form=form, shop=shop)
        expires_at = timezone.now() + timedelta(minutes=settings.PRINT_JOB_EXPIRY_MINUTES)
        with transaction.atomic():
            if submission:
                locked_submission = PrintSubmission.objects.select_for_update().get(pk=submission.pk)
                if (locked_submission.status != PrintSubmission.Status.PROCESSING
                        or locked_submission.upload_batch != batch):
                    raise SubmissionInProgress("This print request is already being processed. Please retry shortly.")
            locked_shop = Shop.objects.select_for_update().get(pk=shop.pk)
            if (locked_shop.status != Shop.Status.ACTIVE or not locked_shop.is_active
                    or not locked_shop.accepting_jobs):
                raise ShopUnavailable("This shop is no longer accepting print requests.")
            jobs = persist_prepared_jobs(
                prepared=prepared,
                shop=locked_shop,
                upload_batch=batch,
                preferences=preferences,
                expires_at=expires_at,
            )
            if submission:
                locked_submission.status = PrintSubmission.Status.COMPLETED
                locked_submission.first_job = jobs[0]
                locked_submission.save(update_fields=["status", "first_job", "updated_at"])
    except ShopUnavailable:
        _delete_staged_files(prepared.staged_keys if prepared else [])
        _mark_submission_failed(submission, batch)
        raise
    except SubmissionInProgress:
        _delete_staged_files(prepared.staged_keys if prepared else [])
        raise
    except ProcessingBusy:
        _delete_staged_files(prepared.staged_keys if prepared else [])
        _mark_submission_failed(submission, batch)
        raise
    except Exception as exc:
        _delete_staged_files(prepared.staged_keys if prepared else [])
        _mark_submission_failed(submission, batch)
        logger.exception("Print upload batch failed", extra={"shop_id": shop.pk})
        raise UploadFailed(str(exc) if isinstance(exc, ConversionError) else "") from exc

    for job in jobs:
        logger.info("Print file uploaded and job created", extra={"job_uuid": str(job.uuid), "shop_id": shop.pk})
    return jobs


@observed("storage.delete")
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
@observed("job.complete")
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
@observed("job.terminate")
def terminate_print_job(job, status):
    if status not in {PrintJob.Status.CANCELLED, PrintJob.Status.EXPIRED, PrintJob.Status.FAILED}:
        raise ValueError("Unsupported terminal status")
    job = PrintJob.objects.select_for_update().get(pk=job.pk)
    if job.status == PrintJob.Status.COMPLETED:
        return False
    job.status = status
    job.save(update_fields=["status", "updated_at"])
    if not delete_preview_artifacts(job):
        return False
    if not delete_print_file(job):
        return False
    logger.info("Print job terminated", extra={"job_uuid": str(job.uuid), "status": status})
    return True


def cleanup_terminal_print_files():
    """Retry failed storage cleanup without making terminal jobs readable again."""
    cleaned = failed = 0
    terminal = [PrintJob.Status.COMPLETED, PrintJob.Status.CANCELLED, PrintJob.Status.FAILED]
    ids = PrintJob.objects.filter(status__in=terminal, document__gt="").values_list("pk", flat=True)
    for job_id in ids.iterator():
        with transaction.atomic():
            job = PrintJob.objects.select_for_update().get(pk=job_id)
            if job.status not in terminal or not job.document:
                continue
            if delete_preview_artifacts(job) and delete_print_file(job):
                cleaned += 1
            else:
                failed += 1
    return cleaned, failed
