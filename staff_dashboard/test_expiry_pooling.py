import tempfile
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from printing.models import PrintJob, Shop


class ExpiryPageLoadingTests(TransactionTestCase):
    """Exercise real commits: TestCase's outer transaction hides pooling bugs."""

    def setUp(self):
        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        storage = override_settings(
            MEDIA_ROOT=media.name,
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
            },
        )
        storage.enable()
        self.addCleanup(storage.disable)
        owner = get_user_model().objects.create_user(username="expiry-pooling-owner")
        self.shop = Shop.objects.create(owner=owner, name="Expiry test", slug="expiry-pooling-test")
        self.client.force_login(owner)
        self.stale_jobs = []
        for index, status in enumerate((PrintJob.Status.PENDING, PrintJob.Status.PRINTING, PrintJob.Status.FAILED)):
            job = PrintJob.objects.create(
                shop=self.shop,
                request_code=f"900{index}",
                original_filename="expiry-test.pdf",
                file_type="pdf",
                file_size=20,
                status=status,
                expires_at=timezone.now() - timedelta(minutes=1),
            )
            job.document.save("expiry-test.pdf", ContentFile(b"expiry test document"), save=True)
            self.stale_jobs.append((job, job.document.name))
        self.active_job = PrintJob.objects.create(
            shop=self.shop,
            request_code="9010",
            original_filename="active-test.pdf",
            file_type="pdf",
            file_size=20,
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def assert_expired_documents_removed(self):
        for job, original_name in self.stale_jobs:
            job.refresh_from_db()
            self.assertEqual(job.status, PrintJob.Status.EXPIRED)
            self.assertFalse(job.document)
            self.assertFalse(job.document.storage.exists(original_name))
        self.active_job.refresh_from_db()
        self.assertEqual(self.active_job.status, PrintJob.Status.PENDING)

    def assert_pages_keep_loading(self):
        for iteration in range(3):
            for route in (
                "business:dashboard",
                "business:dashboard_jobs_fragment",
                "staff_dashboard:jobs",
                "staff_dashboard:jobs_fragment",
                "staff_dashboard:jobs_updates",
                "business:analytics",
                "business:qr",
            ):
                with self.subTest(iteration=iteration, route=route):
                    response = self.client.get(reverse(route), {"q": "", "status": "PENDING", "sort": "oldest"})
                    self.assertEqual(response.status_code, 200)
                    if route == "staff_dashboard:jobs_updates":
                        self.assertEqual(response.json()["pending_count"], 1)
            self.assertContains(
                self.client.get(reverse("staff_dashboard:jobs")), self.active_job.request_code
            )
            expired = self.client.get(reverse("staff_dashboard:jobs"), {"status": "EXPIRED"})
            for job, _ in self.stale_jobs:
                self.assertContains(expired, job.request_code)

    def test_pages_keep_loading_after_scheduled_cleanup_removes_stale_documents(self):
        output = StringIO()
        call_command("cleanup_expired_print_jobs", stdout=output)
        self.assertIn("Expired 3 job(s); 0 deletion(s) failed", output.getvalue())
        self.assert_expired_documents_removed()
        self.assert_pages_keep_loading()
        output = StringIO()
        call_command("cleanup_expired_print_jobs", stdout=output)
        self.assertIn("Expired 0 job(s); 0 deletion(s) failed", output.getvalue())

    def test_jobs_page_can_remove_stale_documents_and_keep_loading(self):
        response = self.client.get(reverse("staff_dashboard:jobs"), {"status": "PENDING", "sort": "oldest"})
        self.assertEqual(response.status_code, 200)
        self.assert_expired_documents_removed()
        self.assert_pages_keep_loading()
