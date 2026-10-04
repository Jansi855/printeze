from datetime import timedelta

import pymupdf
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import PrintJob, Shop
from .preview import get_preview_page, preview_artifact_name
from .services import complete_print_job, terminate_print_job


class PathlessMemoryStorage(Storage):
    """Small test backend that behaves like object storage and has no local path."""

    files = {}

    def _open(self, name, mode="rb"):
        return ContentFile(self.files[name], name=name)

    def _save(self, name, content):
        self.files[name] = content.read()
        return name

    def delete(self, name):
        self.files.pop(name, None)

    def exists(self, name):
        return name in self.files

    def size(self, name):
        return len(self.files[name])

    def listdir(self, path):
        prefix = path.rstrip("/") + "/"
        directories = set()
        files = []
        for name in self.files:
            if not name.startswith(prefix):
                continue
            remainder = name[len(prefix):]
            if "/" in remainder:
                directories.add(remainder.split("/", 1)[0])
            elif remainder:
                files.append(remainder)
        return sorted(directories), sorted(files)


PATHLESS_STORAGES = {
    "default": {"BACKEND": "printing.test_storage_portability.PathlessMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


def test_pdf():
    document = pymupdf.open()
    document.new_page().insert_text((72, 90), "Remote storage test")
    content = document.tobytes()
    document.close()
    return SimpleUploadedFile("remote.pdf", content, content_type="application/pdf")


@override_settings(STORAGES=PATHLESS_STORAGES)
class StoragePortabilityTests(TestCase):
    def setUp(self):
        PathlessMemoryStorage.files.clear()
        self.user = get_user_model().objects.create_user("pathless-owner", password="test-pass")
        self.shop = Shop.objects.create(name="Pathless Shop", slug="pathless-shop", owner=self.user)

    def create_job(self, *, expires_at=None):
        upload = test_pdf()
        return PrintJob.objects.create(
            request_code="8642",
            customer_name="Storage Test",
            shop=self.shop,
            original_filename=upload.name,
            document=upload,
            file_type="pdf",
            file_size=upload.size,
            expires_at=expires_at or timezone.now() + timedelta(hours=1),
        )

    def test_save_and_preview_work_without_a_filesystem_path(self):
        job = self.create_job()
        original_name = job.document.name
        with self.assertRaises(NotImplementedError):
            job.document.path
        preview = get_preview_page(job, 1)
        self.assertTrue(preview.startswith(b"\x89PNG"))
        self.assertTrue(job.document.storage.exists(original_name))
        self.assertTrue(job.document.storage.exists(preview_artifact_name(job, 1)))

    def test_completed_and_cancelled_jobs_delete_remote_objects(self):
        completed = self.create_job()
        completed_original = completed.document.name
        get_preview_page(completed, 1)
        completed_preview = preview_artifact_name(completed, 1)
        self.assertTrue(complete_print_job(completed, self.user))
        self.assertFalse(completed.document.storage.exists(completed_original))
        self.assertFalse(completed.document.storage.exists(completed_preview))

        cancelled = self.create_job()
        cancelled_original = cancelled.document.name
        get_preview_page(cancelled, 1)
        cancelled_preview = preview_artifact_name(cancelled, 1)
        self.assertTrue(terminate_print_job(cancelled, PrintJob.Status.CANCELLED))
        self.assertFalse(cancelled.document.storage.exists(cancelled_original))
        self.assertFalse(cancelled.document.storage.exists(cancelled_preview))

    def test_expiry_cleanup_deletes_remote_objects(self):
        job = self.create_job()
        original_name = job.document.name
        get_preview_page(job, 1)
        PrintJob.objects.filter(pk=job.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        artifact_name = preview_artifact_name(job, 1)
        call_command("cleanup_expired_print_jobs")
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.EXPIRED)
        self.assertFalse(job.document.storage.exists(original_name))
        self.assertFalse(job.document.storage.exists(artifact_name))
