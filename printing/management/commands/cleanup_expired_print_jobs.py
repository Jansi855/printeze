from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from printing.models import PrintJob, ResumableUpload
from printing.resumable import abort_upload, resumable_uploads_enabled
from printing.services import terminate_print_job


class Command(BaseCommand):
    help = "Delete files for expired print jobs and mark them expired. Safe to run repeatedly."

    def handle(self, *args, **options):
        jobs = PrintJob.objects.filter(
            expires_at__lte=timezone.now(),
            status__in=[PrintJob.Status.PENDING, PrintJob.Status.PRINTING, PrintJob.Status.FAILED],
        )
        expired = failed = 0
        for job in jobs.iterator():
            if terminate_print_job(job, PrintJob.Status.EXPIRED):
                from business.services import audit
                audit("JOB_EXPIRED", shop=job.shop, obj=job, metadata={"request_code": job.request_code})
                expired += 1
            else:
                failed += 1
        now = timezone.now()
        stale_uploads = ResumableUpload.objects.filter(expires_at__lte=now).filter(
            Q(status=ResumableUpload.Status.UPLOADING)
            | Q(status=ResumableUpload.Status.COMPLETING, updated_at__lte=now - timedelta(minutes=2))
        )
        aborted = 0
        if resumable_uploads_enabled():
            for upload in stale_uploads.iterator():
                abort_upload(upload)
                aborted += 1
        self.stdout.write(self.style.SUCCESS(
            f"Expired {expired} job(s); {failed} deletion(s) failed; aborted {aborted} stale upload(s)."
        ))
