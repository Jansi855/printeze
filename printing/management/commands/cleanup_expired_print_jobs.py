from django.core.management.base import BaseCommand
from django.utils import timezone

from printing.models import PrintJob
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
        self.stdout.write(self.style.SUCCESS(f"Expired {expired} job(s); {failed} deletion(s) failed."))
