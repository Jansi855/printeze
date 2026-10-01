from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from printing.models import PrintSubmission, ResumableUpload
from printing.resumable import abort_upload, completion_stale_after, resumable_uploads_enabled
from printing.services import expire_stale_print_jobs


class Command(BaseCommand):
    help = "Delete files for expired print jobs and mark them expired. Safe to run repeatedly."

    def handle(self, *args, **options):
        expired, failed = expire_stale_print_jobs()
        now = timezone.now()
        PrintSubmission.objects.filter(expires_at__lte=now).delete()
        stale_uploads = ResumableUpload.objects.filter(expires_at__lte=now).filter(
            Q(status=ResumableUpload.Status.UPLOADING)
            | Q(status=ResumableUpload.Status.COMPLETING, updated_at__lte=now - completion_stale_after())
        )
        aborted = 0
        if resumable_uploads_enabled():
            for upload in stale_uploads.iterator():
                abort_upload(upload)
                aborted += 1
        self.stdout.write(self.style.SUCCESS(
            f"Expired {expired} job(s); {failed} deletion(s) failed; aborted {aborted} stale upload(s)."
        ))
