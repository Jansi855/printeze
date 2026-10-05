import logging
from core.observability import observed
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone
from botocore.exceptions import ClientError

from printing.models import PrintJob, PrintSubmission, ResumableUpload, ResumableUploadFile
from printing.resumable import abort_upload, completion_stale_after, resumable_uploads_enabled
from printing.services import cleanup_terminal_print_files, expire_stale_print_jobs
from printing.processing import cleanup_processing_workspaces
from printing.cleanup_journal import retry_storage_deletions


class Command(BaseCommand):
    help = "Delete files for expired print jobs and mark them expired. Safe to run repeatedly."

    @observed("cleanup")
    def handle(self, *args, **options):
        expired, failed = expire_stale_print_jobs()
        cleaned, terminal_failed = cleanup_terminal_print_files()
        removed = cleanup_processing_workspaces()
        orphaned, orphan_failed = retry_storage_deletions()
        now = timezone.now()
        PrintSubmission.objects.filter(expires_at__lte=now).delete()
        stale_uploads = ResumableUpload.objects.filter(
            Q(expires_at__lte=now, status=ResumableUpload.Status.UPLOADING)
            | Q(expires_at__lte=now, status=ResumableUpload.Status.COMPLETING, updated_at__lte=now - completion_stale_after())
            | Q(status=ResumableUpload.Status.FAILED)
        )
        aborted = 0
        upload_failed = 0
        if resumable_uploads_enabled():
            for upload in stale_uploads.iterator():
                try:
                    abort_upload(upload)
                    aborted += 1
                except ClientError:
                    upload_failed += 1
                    logging.getLogger("printeze").exception("Stale upload cleanup failed", extra={
                        "event": "cleanup.upload.failed", "upload_uuid": str(upload.uuid),
                    })
            # Converted Office originals remain recorded on the upload. Retry
            # their deletion if the after-commit cleanup previously failed.
            originals = ResumableUploadFile.objects.filter(
                upload__status=ResumableUpload.Status.COMPLETED,
                status=ResumableUploadFile.Status.COMPLETED,
            ).exclude(object_key__in=PrintJob.objects.exclude(document="").values("document"))
            from django.core.files.storage import default_storage
            for original in originals.iterator():
                try:
                    default_storage.delete(original.object_key)
                    original.status = ResumableUploadFile.Status.ABORTED
                    original.save(update_fields=["status", "updated_at"])
                except Exception:
                    upload_failed += 1
                    logging.getLogger("printeze").exception("Converted source cleanup failed", extra={
                        "event": "cleanup.original.failed", "upload_uuid": str(original.upload_id),
                    })
        failures = failed + terminal_failed + upload_failed + orphan_failed
        logging.getLogger("printeze").log(logging.ERROR if failures else logging.INFO, "Cleanup summary", extra={
            "event": "cleanup.summary", "expired": expired, "deletion_failed": failed + terminal_failed,
            "aborted": aborted, "cleaned": cleaned, "removed": removed, "upload_failed": upload_failed,
            "orphaned": orphaned, "orphan_failed": orphan_failed,
        })
        self.stdout.write(self.style.SUCCESS(
            f"Expired {expired} job(s); {failed + terminal_failed} deletion(s) failed; "
            f"aborted {aborted} stale upload(s); cleaned {cleaned} terminal file(s); "
            f"removed {removed} local workspace(s); {upload_failed} upload cleanup(s) failed."
            f" Retried {orphaned} orphan deletion(s); {orphan_failed} failed."
        ))
