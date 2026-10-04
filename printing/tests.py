import io
import os
import re
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import patch

import pymupdf
from PIL import Image
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import PrintJob, Shop, ShopPricingTier, ShopRequestField, StaffProfile
from .preview import get_preview_page, preview_artifact_name

User = get_user_model()
TEST_MEDIA_ROOT = tempfile.mkdtemp(prefix="printezy-tests-")


def pdf_file(name="document.pdf", pages=2, size_padding=0):
    document = pymupdf.open()
    for page_number in range(1, pages + 1):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 90), f"Printeze test page {page_number}", fontsize=20)
    content = document.tobytes() + (b"0" * size_padding)
    document.close()
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def png_file(name="image.png"):
    output = io.BytesIO()
    Image.new("RGB", (640, 480), "white").save(output, format="PNG")
    return SimpleUploadedFile(name, output.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT)
class PrintJobFlowTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.shop = Shop.objects.create(name="Main Library", slug="main-library")
        self.other_shop = Shop.objects.create(name="Other Shop", slug="other-shop")
        self.user = User.objects.create_user(
            "operator", password="safe-test-pass", is_staff=True
        )
        self.shop.owner = self.user
        self.shop.save(update_fields=["owner"])

    def upload_payload(self, document=None):
        self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        token = self.client.session["upload_tokens"][-1]
        return {
            "submission_token": token,
            "customer_name": "Ravi Tiwari",
            "document": document or pdf_file(),
            "color_mode": PrintJob.ColorMode.BW,
            "copies": 2,
            "paper_size": PrintJob.PaperSize.A4,
            "print_side": PrintJob.PrintSide.SINGLE,
            "page_choice": "all",
            "page_range": "",
            "orientation": PrintJob.Orientation.AUTO,
        }

    def create_job(
        self,
        shop=None,
        document=None,
        status=PrintJob.Status.PENDING,
        expires_at=None,
        file_type="pdf",
    ):
        upload = document or (png_file() if file_type == "png" else pdf_file())
        return PrintJob.objects.create(
            request_code="4827",
            customer_name="Ravi",
            shop=shop or self.shop,
            original_filename=upload.name,
            document=upload,
            file_type=file_type,
            file_size=upload.size,
            copies=2,
            print_side=PrintJob.PrintSide.DOUBLE,
            orientation=PrintJob.Orientation.PORTRAIT,
            status=status,
            expires_at=expires_at or timezone.now() + timedelta(hours=1),
        )

    def assert_no_store(self, response):
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("no-cache", response["Cache-Control"])
        self.assertEqual(response["Pragma"], "no-cache")
        self.assertEqual(response["Expires"], "0")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")

    def test_customer_uploads_valid_pdf_and_job_gets_unique_code(self):
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]),
            self.upload_payload(),
        )
        self.assertEqual(response.status_code, 302)
        job = PrintJob.objects.get()
        self.assertEqual(job.comment, "")
        self.assertRegex(job.request_code, r"^\d{4}$")
        self.assertTrue(job.document.name.startswith(f"printjobs/{job.uuid}/document"))
        self.assertEqual(job.shop, self.shop)
        self.assertGreater(job.expires_at, timezone.now())
        success = self.client.get(response.url)
        self.assertContains(success, job.request_code)
        self.assertNotContains(success, job.document.name)

    def test_upload_snapshots_tiered_page_price_including_copies(self):
        ShopPricingTier.objects.bulk_create(
            [
                ShopPricingTier(shop=self.shop, min_pages=1, rate_per_page="10.00"),
                ShopPricingTier(shop=self.shop, min_pages=2, rate_per_page="3.00"),
                ShopPricingTier(shop=self.shop, min_pages=11, rate_per_page="2.00"),
            ]
        )
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]),
            self.upload_payload(document=pdf_file(pages=5)),
        )
        self.assertEqual(response.status_code, 302)
        job = PrintJob.objects.get()
        self.assertEqual(job.document_page_count, 5)
        self.assertEqual(job.billable_pages, 10)
        self.assertEqual(job.rate_per_page, 3)
        self.assertEqual(job.estimated_price, 30)

    def test_custom_page_range_counts_unique_pages_for_pricing(self):
        ShopPricingTier.objects.create(
            shop=self.shop, min_pages=1, rate_per_page="4.00"
        )
        payload = self.upload_payload(document=pdf_file(pages=8))
        payload.update({"copies": 1, "page_choice": "custom", "page_range": "1-3, 3, 5"})
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )
        self.assertEqual(response.status_code, 302)
        job = PrintJob.objects.get()
        self.assertEqual(job.document_page_count, 8)
        self.assertEqual(job.billable_pages, 4)
        self.assertEqual(job.estimated_price, 16)

    def test_college_fields_are_required_and_saved_with_each_request(self):
        self.shop.shop_type = Shop.ShopType.COLLEGE_UNIVERSITY
        self.shop.save(update_fields=["shop_type"])
        enrollment = ShopRequestField.objects.create(
            shop=self.shop,
            label="Enrollment number",
            placeholder="2026CS1042",
        )
        department = ShopRequestField.objects.create(
            shop=self.shop,
            label="Department",
            sort_order=2,
        )

        upload_page = self.client.get(
            reverse("printing:shop_upload", args=[self.shop.slug])
        )
        self.assertContains(upload_page, "Enrollment number")
        self.assertContains(upload_page, "Department")

        missing = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]),
            self.upload_payload(),
        )
        self.assertEqual(missing.status_code, 200)
        self.assertContains(missing, "This field is required")
        self.assertEqual(PrintJob.objects.count(), 0)

        payload = self.upload_payload()
        payload[f"request_field_{enrollment.pk}"] = "ENR-42"
        payload[f"request_field_{department.pk}"] = "Computer Science"
        created = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )
        self.assertEqual(created.status_code, 302)
        self.assertEqual(
            PrintJob.objects.get().request_metadata,
            [
                {
                    "field_id": enrollment.pk,
                    "label": "Enrollment number",
                    "value": "ENR-42",
                },
                {
                    "field_id": department.pk,
                    "label": "Department",
                    "value": "Computer Science",
                },
            ],
        )

    def test_customer_uploads_valid_image(self):
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]),
            self.upload_payload(png_file()),
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PrintJob.objects.get().file_type, "png")

    def test_successful_standard_upload_remembers_customer_name(self):
        payload = self.upload_payload()
        payload["customer_name"] = "  Ravi   Tiwari  "

        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )

        self.assertEqual(response.status_code, 302)
        cookie = response.cookies["printeze_customer_name"]
        self.assertEqual(cookie.value, "Ravi Tiwari")
        self.assertTrue(cookie["httponly"])
        next_page = self.client.get(
            reverse("printing:shop_upload", args=[self.shop.slug])
        )
        self.assertContains(next_page, 'value="Ravi Tiwari"')

    def test_multiple_uploads_preserve_settings_storage_and_batch_receipt(self):
        for count in (2, 5):
            with self.subTest(count=count):
                files = [pdf_file(f"part-{i}.pdf") for i in range(count - 1)] + [
                    png_file()
                ]
                contents = {file.name: file.read() for file in files}
                for file in files:
                    file.seek(0)
                payload = self.upload_payload(files)
                payload.update(
                    page_choice="custom",
                    page_range="1",
                    color_mode="COLOR",
                    orientation="LANDSCAPE",
                    comment="Please check print clarity.",
                )
                response = self.client.post(
                    reverse("printing:shop_upload", args=[self.shop.slug]), payload
                )
                self.assertEqual(response.status_code, 302)
                receipt = self.client.get(response.url)
                jobs = receipt.context["jobs"]
                self.assertEqual(len(jobs), count)
                self.assertEqual(len({job.upload_batch for job in jobs}), 1)
                self.assertIsNotNone(jobs[0].upload_batch)
                self.assertEqual(len({job.request_code for job in jobs}), count)
                for job in jobs:
                    self.assertEqual(job.shop, self.shop)
                    self.assertEqual(job.customer_name, "Ravi Tiwari")
                    self.assertEqual(job.comment, "Please check print clarity.")
                    self.assertEqual(
                        (job.copies, job.page_range, job.color_mode, job.orientation),
                        (2, "1", "COLOR", "LANDSCAPE"),
                    )
                    with job.document.open("rb") as stored:
                        self.assertEqual(stored.read(), contents[job.original_filename])
                    self.assertContains(receipt, job.original_filename)
                    self.assertContains(receipt, job.request_code)
                    self.assertNotContains(receipt, f"PZ-{job.request_code}")
                    self.assertNotContains(receipt, job.document.name)

    def test_every_file_is_validated_before_any_job_is_created(self):
        invalid_files = [
            ("bad.exe", b"MZ", "application/octet-stream", "Upload a PDF"),
            ("bad.pdf", b"not a pdf", "application/pdf", "valid PDF"),
            ("bad.png", b"not a png", "image/png", "valid PNG"),
            ("bad.jpg", b"not a jpeg", "image/jpeg", "valid JPEG"),
            ("bad.doc", b"not a doc", "application/msword", "valid DOC"),
            (
                "bad.docx",
                b"not a zip",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "valid DOCX",
            ),
            ("bad.pdf", b"%PDF-1.7", "application/octet-stream", "file type"),
            ("empty.pdf", b"", "application/pdf", "empty"),
        ]
        for name, data, mime, message in invalid_files:
            for position in (0, 1):
                with self.subTest(name=name, position=position):
                    files = [pdf_file()]
                    files.insert(
                        position, SimpleUploadedFile(name, data, content_type=mime)
                    )
                    payload = self.upload_payload(files)
                    response = self.client.post(
                        reverse("printing:shop_upload", args=[self.shop.slug]), payload
                    )
                    self.assertContains(response, name)
                    self.assertContains(response, message)
                    self.assertFalse(PrintJob.objects.exists())
                    self.assertIn(
                        payload["submission_token"],
                        self.client.session["upload_tokens"],
                    )

    @override_settings(MAX_UPLOAD_SIZE_MB=1)
    def test_each_file_size_and_shop_capability_are_enforced(self):
        payload = self.upload_payload(
            [pdf_file(), pdf_file("big.pdf", size_padding=1024 * 1024)]
        )
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )
        self.assertContains(response, "big.pdf: File must be 1 MB or smaller")
        self.assertFalse(PrintJob.objects.exists())
        self.shop.supports_images = False
        self.shop.save()
        payload = self.upload_payload([pdf_file(), png_file()])
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )
        self.assertContains(response, "not accepting image files")
        self.assertFalse(PrintJob.objects.exists())

    def test_upload_requires_at_least_one_file(self):
        payload = self.upload_payload()
        payload.pop("document")
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["document"])
        self.assertFalse(PrintJob.objects.exists())

    def test_repeated_batch_submission_is_rejected(self):
        payload = self.upload_payload([pdf_file(), png_file()])
        self.assertEqual(
            self.client.post(
                reverse("printing:shop_upload", args=[self.shop.slug]), payload
            ).status_code,
            302,
        )
        payload["document"] = [pdf_file(), png_file()]
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )
        self.assertContains(response, "already submitted or expired")
        self.assertEqual(PrintJob.objects.count(), 2)

    def test_failed_batch_rolls_back_database_and_private_storage(self):
        from .test_storage_portability import PATHLESS_STORAGES, PathlessMemoryStorage

        PathlessMemoryStorage.files.clear()
        original_save = PrintJob.save

        def fail_second_save(job, *args, **kwargs):
            original_save(job, *args, **kwargs)
            if job.original_filename == "second.pdf":
                raise OSError("Simulated database/storage failure after file save")

        with override_settings(STORAGES=PATHLESS_STORAGES), patch.object(
            PrintJob, "save", fail_second_save
        ):
            payload = self.upload_payload([pdf_file(), pdf_file("second.pdf")])
            response = self.client.post(
                reverse("printing:shop_upload", args=[self.shop.slug]), payload
            )
        self.assertContains(response, "select them again and retry", status_code=503)
        self.assertFalse(PrintJob.objects.exists())
        self.assertFalse(PathlessMemoryStorage.files)
        self.assertIn(payload["submission_token"], self.client.session["upload_tokens"])

    def test_legacy_receipt_does_not_include_other_unbatched_jobs(self):
        job = self.create_job()
        other = self.create_job(document=pdf_file("other.pdf"))
        response = self.client.get(reverse("printing:otp", args=[job.uuid]))
        self.assertEqual(response.context["jobs"], [job])
        self.assertNotContains(response, other.original_filename)

    def test_upload_page_retains_route_and_supports_multiple_files(self):
        response = self.client.get(
            reverse("printing:shop_upload", args=[self.shop.slug])
        )
        self.assertContains(response, 'name="document"')
        self.assertContains(response, "multiple")
        self.assertContains(response, 'id="selected-files"')
        self.assertContains(response, 'id="upload-request"')
        content = response.content.decode()
        settings_start = content.index('<details class="additional-settings">')
        settings_end = content.index("</details>", settings_start)
        settings = content[settings_start:settings_end]
        self.assertNotIn(" open", content[settings_start:settings_start + 80])
        self.assertLess(content.index("Upload Files"), settings_start)
        self.assertLess(settings_start, content.index('id="review-button"'))
        for name in (
            "color_mode",
            "copies",
            "paper_size",
            "print_side",
            "orientation",
            "page_choice",
            "page_range",
            "comment",
        ):
            self.assertIn(f'name="{name}"', settings)
        self.assertContains(
            response,
            f'data-submit-url="{reverse("printing:submit_request", args=[self.shop.slug])}"',
        )
        self.assertNotContains(
            response, '<form method="post" enctype="multipart/form-data"'
        )

    def test_custom_upload_endpoint_returns_the_otp_page(self):
        payload = self.upload_payload()
        payload["comment"] = "Please print as soon as possible."
        response = self.client.post(
            reverse("printing:submit_request", args=[self.shop.slug]),
            payload,
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 201)
        job = PrintJob.objects.get()
        self.assertEqual(job.comment, "Please print as soon as possible.")
        self.assertEqual(
            response.json()["redirect_url"], reverse("printing:otp", args=[job.uuid])
        )
        otp = self.client.get(response.json()["redirect_url"])
        self.assertContains(otp, "YOUR PRINT OTP")
        self.assertContains(otp, job.request_code)
        self.assertNotContains(otp, "PZ-")

    def test_stale_upload_post_redirects_to_a_fresh_form_instead_of_raw_csrf_error(
        self,
    ):
        csrf_client = Client(enforce_csrf_checks=True)
        response = csrf_client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]),
            {"customer_name": "Ravi"},
        )
        expected = f'{reverse("printing:shop_upload", args=[self.shop.slug])}?upload_error=expired'
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response["Location"], expected)
        self.assertIn("no-store", response["Cache-Control"])
        fresh = csrf_client.get(response["Location"])
        self.assertContains(fresh, "previous upload could not be safely resubmitted")

    def test_repeated_submission_token_cannot_create_a_duplicate(self):
        payload = self.upload_payload()
        self.assertEqual(
            self.client.post(
                reverse("printing:shop_upload", args=[self.shop.slug]), payload
            ).status_code,
            302,
        )
        payload["document"] = pdf_file()
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]), payload
        )
        self.assertContains(response, "already submitted or expired")
        self.assertEqual(PrintJob.objects.count(), 1)

    @override_settings(MAX_UPLOAD_SIZE_MB=1)
    def test_oversized_file_is_rejected(self):
        response = self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]),
            self.upload_payload(pdf_file(size_padding=1024 * 1024)),
        )
        self.assertContains(response, "1 MB or smaller")
        self.assertFalse(PrintJob.objects.exists())

    def test_unsupported_file_is_rejected(self):
        bad = SimpleUploadedFile(
            "malware.exe", b"MZ", content_type="application/octet-stream"
        )
        self.client.post(
            reverse("printing:shop_upload", args=[self.shop.slug]),
            self.upload_payload(bad),
        )
        self.assertFalse(PrintJob.objects.exists())

    def test_inactive_shop_is_rejected(self):
        self.shop.is_active = False
        self.shop.save()
        self.assertEqual(
            self.client.get(
                reverse("printing:shop_upload", args=[self.shop.slug])
            ).status_code,
            404,
        )

    def test_anonymous_user_cannot_preview_or_print(self):
        job = self.create_job()
        routes = [
            reverse("staff_dashboard:preview", args=[job.uuid]),
            reverse("staff_dashboard:print_page", args=[job.uuid]),
            reverse("staff_dashboard:preview_page", args=[job.uuid, 1]),
            reverse("staff_dashboard:print_page_asset", args=[job.uuid, 1]),
        ]
        for url in routes:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("accounts:login"), response.url)

    def test_staff_can_preview_own_shop_pdf_as_watermarked_images(self):
        job = self.create_job()
        self.client.force_login(self.user)
        response = self.client.get(reverse("staff_dashboard:preview", args=[job.uuid]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, 'Page <span id="preview-current">1</span> / 2', html=True
        )
        self.assertNotContains(response, "iframe")
        self.assertNotContains(response, "application/pdf")
        self.assert_no_store(response)
        page_response = self.client.get(response.context["page_urls"][0])
        self.assertEqual(page_response.status_code, 200)
        self.assertEqual(page_response["Content-Type"], "image/png")
        self.assertNotIn("Content-Disposition", page_response)
        self.assert_no_store(page_response)
        self.assertTrue(job.document.storage.exists(preview_artifact_name(job, 1)))
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.PENDING)

    def test_staff_can_preview_image_without_original_file_response(self):
        job = self.create_job(document=png_file(), file_type="png")
        self.client.force_login(self.user)
        viewer = self.client.get(reverse("staff_dashboard:preview", args=[job.uuid]))
        page = self.client.get(viewer.context["page_urls"][0])
        self.assertEqual(page["Content-Type"], "image/png")
        self.assertNotIn("Content-Disposition", page)

    def test_staff_receives_authorized_pdf_as_inline_pdf_response(self):
        job = self.create_job(document=pdf_file(pages=20))
        original_path = job.document.path
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("staff_dashboard:print_page", args=[job.uuid])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(
            response["Content-Disposition"], 'inline; filename="request-4827.pdf"'
        )
        self.assert_no_store(response)
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:print_page_asset", args=[job.uuid, 1])
            ).status_code,
            404,
        )
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.PENDING)
        self.assertTrue(os.path.exists(original_path))

    def test_shop_isolation_blocks_detail_preview_print_and_page_assets(self):
        other = self.create_job(shop=self.other_shop)
        self.client.force_login(self.user)
        for route in ("job_detail", "preview", "print_page"):
            self.assertEqual(
                self.client.get(
                    reverse(f"staff_dashboard:{route}", args=[other.uuid])
                ).status_code,
                404,
            )
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:preview_page", args=[other.uuid, 1])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:print_page_asset", args=[other.uuid, 1])
            ).status_code,
            404,
        )

    def test_expired_cancelled_and_completed_jobs_cannot_be_previewed_or_printed(self):
        expired = self.create_job(expires_at=timezone.now() - timedelta(seconds=1))
        cancelled = self.create_job(status=PrintJob.Status.CANCELLED)
        completed = self.create_job(status=PrintJob.Status.COMPLETED)
        self.client.force_login(self.user)
        for job in (expired, cancelled, completed):
            for route in ("preview", "print_page"):
                response = self.client.get(
                    reverse(f"staff_dashboard:{route}", args=[job.uuid])
                )
                self.assertEqual(response.status_code, 410)
                self.assertContains(response, "Document deleted", status_code=410)

    def test_inactive_staff_cannot_access_document(self):
        job = self.create_job()
        self.shop.is_active = False
        self.shop.save(update_fields=["is_active"])
        self.client.force_login(self.user)
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:preview", args=[job.uuid])
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:print_page", args=[job.uuid])
            ).status_code,
            403,
        )

    def test_invalid_uuid_returns_safe_404(self):
        self.client.force_login(self.user)
        self.assertEqual(
            self.client.get("/staff/job/not-a-uuid/preview/").status_code, 404
        )

    def test_completed_job_deletes_original_and_preview_artifacts(self):
        job = self.create_job()
        original_path = job.document.path
        get_preview_page(job, 1)
        artifact = preview_artifact_name(job, 1)
        self.assertTrue(job.document.storage.exists(artifact))
        self.client.force_login(self.user)
        self.client.post(reverse("staff_dashboard:complete_job", args=[job.uuid]))
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.COMPLETED)
        self.assertFalse(job.document)
        self.assertFalse(os.path.exists(original_path))
        self.assertFalse(job.document.storage.exists(artifact))
        self.assertEqual(job.completed_by, self.user)

    def test_cancelled_job_deletes_document_and_preview_artifacts(self):
        job = self.create_job()
        original_path = job.document.path
        get_preview_page(job, 1)
        artifact = preview_artifact_name(job, 1)
        self.client.force_login(self.user)
        self.client.post(reverse("staff_dashboard:cancel_job", args=[job.uuid]))
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.CANCELLED)
        self.assertFalse(os.path.exists(original_path))
        self.assertFalse(job.document.storage.exists(artifact))

    def test_expiry_cleanup_deletes_document_and_preview_artifacts_and_is_idempotent(
        self,
    ):
        job = self.create_job()
        original_path = job.document.path
        get_preview_page(job, 1)
        PrintJob.objects.filter(pk=job.pk).update(expires_at=timezone.now() - timedelta(minutes=1))
        artifact = preview_artifact_name(job, 1)
        call_command("cleanup_expired_print_jobs")
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.EXPIRED)
        self.assertFalse(os.path.exists(original_path))
        self.assertFalse(job.document.storage.exists(artifact))
        call_command("cleanup_expired_print_jobs")

    def test_expiry_revokes_job_when_cleanup_fails_and_retries_file_deletion(self):
        job = self.create_job(expires_at=timezone.now() - timedelta(minutes=1))
        original_name = job.document.name

        with patch(
            "printing.services.delete_preview_artifacts",
            side_effect=[False, True],
        ):
            call_command("cleanup_expired_print_jobs")
            job.refresh_from_db()
            self.assertEqual(job.status, PrintJob.Status.EXPIRED)
            self.assertTrue(job.document.storage.exists(original_name))

            call_command("cleanup_expired_print_jobs")

        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.EXPIRED)
        self.assertFalse(job.document)

    def test_missing_already_deleted_file_does_not_crash_cleanup(self):
        job = self.create_job(expires_at=timezone.now() - timedelta(minutes=1))
        os.remove(job.document.path)
        call_command("cleanup_expired_print_jobs")
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.EXPIRED)
        self.assertFalse(job.document)

    def test_no_public_storage_route_or_document_download_action_exists(self):
        job = self.create_job()
        self.assertEqual(
            self.client.get(f"/media/{job.document.name}").status_code, 404
        )
        self.client.force_login(self.user)
        for route in ("dashboard",):
            html = (
                self.client.get(reverse(f"staff_dashboard:{route}"))
                .content.decode()
                .lower()
            )
            self.assertNotRegex(html, re.compile(r"<a[^>]+download[^>]*>"))
        detail = (
            self.client.get(reverse("staff_dashboard:job_detail", args=[job.uuid]))
            .content.decode()
            .lower()
        )
        self.assertNotRegex(
            detail, re.compile(r">\s*(download|save|open original)\s*<")
        )
        self.assertNotIn(job.document.name.lower(), detail)

    def test_existing_pages_search_filters_qr_and_admin_still_work(self):
        job = self.create_job()
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)
        self.assertEqual(
            self.client.get(
                reverse("printing:shop_upload", args=[self.shop.slug])
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get(reverse("accounts:login")).status_code, 200)
        self.client.force_login(self.user)
        self.assertContains(
            self.client.get(reverse("staff_dashboard:dashboard") + "?q=4827"),
            job.customer_name,
        )
        self.assertContains(
            self.client.get(reverse("staff_dashboard:dashboard") + "?status=PENDING"),
            job.customer_name,
        )
        self.assertEqual(
            self.client.get(reverse("staff_dashboard:qr")).status_code, 200
        )
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:shop_qr", args=[self.shop.uuid])
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_complete_customer_shopkeeper_approval_and_deletion_workflow(self):
        password = "Correct-Horse-Battery-72!"

        # Register a new shop owner.
        registration = self.client.post(
            reverse("register"),
            {
                "full_name": "Final Workflow Owner",
                "email": "workflow@example.com",
                "phone": "9876543211",
                "password1": password,
                "password2": password,
                "accept_terms": "on",
            },
        )

        self.assertRedirects(
            registration,
            reverse("business:setup"),
        )

        owner = User.objects.get(email="workflow@example.com")

        # Create the shop.
        setup = self.client.post(
            reverse("business:setup"),
            {
                "name": "Final Workflow Prints",
                "address": "7 Queue Road",
                "city": "Pune",
                "state": "Maharashtra",
                "pin_code": "411001",
                "phone": "9876543211",
                "shop_type": Shop.ShopType.PRINT_SHOP,
                "description": "End-to-end workflow test",
                "supports_bw": "on",
                "supports_color": "on",
                "supports_a4": "on",
                "supports_a3": "on",
                "supports_single_sided": "on",
                "supports_double_sided": "on",
            },
        )

        self.assertRedirects(
            setup,
            reverse("business:dashboard"),
        )

        shop = Shop.objects.get(owner=owner)

        self.assertEqual(
            shop.status,
            Shop.Status.PENDING_APPROVAL,
        )

        # Pending shops should not have access to the active jobs workflow.
        pending_dashboard = self.client.get(reverse("business:dashboard"))

        self.assertContains(
            pending_dashboard,
            "Pending approval",
        )

        self.assertNotContains(
            pending_dashboard,
            "Print jobs",
        )

        # Approve the shop as a platform administrator.
        root = User.objects.create_superuser(
            "workflow-root",
            "root-workflow@example.com",
            password,
        )

        self.client.force_login(root)

        approval = self.client.post(
            reverse("admin:printing_shop_changelist"),
            {
                "action": "approve_shops",
                "_selected_action": [shop.pk],
            },
        )

        self.assertEqual(
            approval.status_code,
            302,
        )

        shop.refresh_from_db()

        self.assertEqual(
            shop.status,
            Shop.Status.ACTIVE,
        )

        self.assertTrue(shop.is_active)

        # The approved owner should now have the active shopkeeper navigation.
        self.client.force_login(owner)

        dashboard = self.client.get(reverse("business:dashboard"))

        for label in (
            "Jobs",
            "QR",
            "Reports",
        ):
            self.assertContains(
                dashboard,
                label,
            )

        self.assertEqual(
            self.client.get(reverse("business:qr")).status_code,
            200,
        )

        # Customer uploads a print request anonymously.
        self.client.logout()

        upload_url = reverse(
            "printing:shop_upload",
            args=[shop.slug],
        )

        upload_page = self.client.get(upload_url)

        self.assertContains(
            upload_page,
            "Review print request",
        )

        self.assertContains(
            upload_page,
            "REVIEW YOUR PRINT",
        )

        self.assertContains(
            upload_page,
            "temporarily stored for printing",
        )

        token = self.client.session["upload_tokens"][-1]

        submitted = self.client.post(
            upload_url,
            {
                "submission_token": token,
                "customer_name": "Ravi",
                "document": pdf_file("assignment.pdf"),
                "color_mode": PrintJob.ColorMode.BW,
                "copies": 2,
                "paper_size": PrintJob.PaperSize.A4,
                "print_side": PrintJob.PrintSide.DOUBLE,
                "page_choice": "all",
                "page_range": "",
                "orientation": PrintJob.Orientation.PORTRAIT,
            },
        )

        job = PrintJob.objects.get(shop=shop)

        self.assertRedirects(
            submitted,
            reverse(
                "printing:otp",
                args=[job.uuid],
            ),
        )

        success = self.client.get(submitted.url)

        self.assertContains(
            success,
            job.request_code,
        )

        self.assertNotContains(
            success,
            "PZ-",
        )

        self.assertContains(
            success,
            "Tell this OTP to the print operator",
        )

        # Shop owner should find the pending request on the Jobs page.
        self.client.force_login(owner)

        jobs_page = self.client.get(
            reverse("staff_dashboard:jobs"),
            {
                "q": job.request_code,
            },
        )

        self.assertEqual(
            jobs_page.status_code,
            200,
        )

        self.assertContains(
            jobs_page,
            job.request_code,
        )

        self.assertNotContains(
            jobs_page,
            "PZ-",
        )

        # The dynamically refreshed Jobs fragment must expose direct controls.
        fragment = self.client.get(
            reverse("staff_dashboard:jobs_fragment"),
            {
                "q": job.request_code,
            },
        )

        self.assertEqual(
            fragment.status_code,
            200,
        )

        self.assertContains(
            fragment,
            job.request_code,
        )

        self.assertContains(
            fragment,
            reverse(
                "staff_dashboard:preview",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            fragment,
            reverse(
                "staff_dashboard:print_page",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            fragment,
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
        )
        self.assertNotContains(fragment, reverse("staff_dashboard:mark_printing", args=[job.uuid]))

        self.assertContains(
            fragment,
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            fragment,
            "Preview",
        )

        self.assertContains(
            fragment,
            "Print",
        )

        self.assertContains(
            fragment,
            "Done",
        )
        self.assertNotContains(fragment, 'name="actual_copies"')

        self.assertContains(
            fragment,
            "Cancel",
        )

        # Cancelling from the Jobs page must return to the Jobs page.
        self.assertContains(
            fragment,
            'name="return_to" value="jobs"',
            count=2,
        )

        # Detailed request information remains available.
        detail = self.client.get(
            reverse(
                "staff_dashboard:job_detail",
                args=[job.uuid],
            )
        )

        self.assertContains(
            detail,
            "Double-sided",
        )

        self.assertContains(
            detail,
            "2",
        )

        # Previewing and printing must not automatically complete the job.
        preview = self.client.get(
            reverse(
                "staff_dashboard:preview",
                args=[job.uuid],
            )
        )

        self.assertEqual(
            preview.status_code,
            200,
        )

        # Previewing the request must not automatically complete it.
        job.refresh_from_db()

        self.assertEqual(
            job.status,
            PrintJob.Status.PENDING,
        )

        # The Print action itself was verified above through the Jobs fragment.
        # The actual streaming PDF response is covered separately by
        # test_staff_receives_authorized_pdf_as_inline_pdf_response.

        self.assertEqual(
            job.status,
            PrintJob.Status.PENDING,
        )

        original_name = job.document.name

        self.assertTrue(job.document.storage.exists(original_name))

        # Requests already in the legacy printing state can still be completed.
        self.client.post(
            reverse("staff_dashboard:mark_printing", args=[job.uuid]),
        )
        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.PRINTING)

        printing_fragment = self.client.get(
            reverse("staff_dashboard:jobs_fragment"),
            {"status": PrintJob.Status.PRINTING},
        )
        self.assertContains(
            printing_fragment,
            reverse("staff_dashboard:complete_job", args=[job.uuid]),
        )
        self.assertNotContains(printing_fragment, "Mark as Printing")

        # Explicitly complete the in-progress request from the Jobs workflow.
        completed = self.client.post(
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
            {
                "return_to": "jobs",
            },
        )

        self.assertRedirects(
            completed,
            reverse("staff_dashboard:jobs"),
        )

        job.refresh_from_db()

        self.assertEqual(
            job.status,
            PrintJob.Status.COMPLETED,
        )

        self.assertFalse(job.document)

        self.assertFalse(job.document.storage.exists(original_name))

        # Completed requests must no longer expose their customer document.
        unavailable_preview = self.client.get(
            reverse(
                "staff_dashboard:preview",
                args=[job.uuid],
            )
        )

        self.assertEqual(
            unavailable_preview.status_code,
            410,
        )

        # Completion should be reflected in reporting without exposing storage keys.
        report = self.client.get(reverse("business:analytics"))

        self.assertContains(
            report,
            "Reports",
        )

        self.assertContains(
            report,
            "Completed",
        )

        self.assertNotContains(
            report,
            original_name,
        )
