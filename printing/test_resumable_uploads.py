import io
import json
from datetime import timedelta
from unittest.mock import patch

from botocore.exceptions import ClientError
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .conversion import ConversionError
from .models import PrintJob, PrintSubmission, ResumableUpload, ResumableUploadFile, Shop, ShopPricingTier


S3_SETTINGS = {
    "FILE_STORAGE_BACKEND": "storages.backends.s3.S3Storage",
    "AWS_ACCESS_KEY_ID": "test-key",
    "AWS_SECRET_ACCESS_KEY": "test-secret",
    "AWS_STORAGE_BUCKET_NAME": "test-bucket",
    "AWS_S3_ENDPOINT_URL": "https://storage.example.test",
    "AWS_S3_REGION_NAME": "auto",
    "AWS_S3_ADDRESSING_STYLE": "path",
    "RESUMABLE_UPLOADS_ENABLED": True,
}


class FakeS3Client:
    def __init__(self):
        self.uploads = {}
        self.objects = {}
        self.aborted = []
        self.cors = None
        self.counter = 0

    def create_multipart_upload(self, *, Bucket, Key, ContentType):
        self.counter += 1
        upload_id = f"upload-{self.counter}"
        self.uploads[upload_id] = {"key": Key, "content_type": ContentType, "parts": {}}
        return {"UploadId": upload_id}

    def generate_presigned_url(self, operation, *, Params, ExpiresIn, HttpMethod):
        return f"https://storage.example.test/{Params['UploadId']}/{Params['PartNumber']}"

    def list_parts(self, *, Bucket, Key, UploadId, PartNumberMarker=None):
        upload = self.uploads[UploadId]
        parts = [
            {"PartNumber": number, "ETag": f'"etag-{number}"', "Size": len(content)}
            for number, content in sorted(upload["parts"].items())
            if PartNumberMarker is None or number > PartNumberMarker
        ]
        return {"Parts": parts, "IsTruncated": False}

    def complete_multipart_upload(self, *, Bucket, Key, UploadId, MultipartUpload):
        upload = self.uploads.pop(UploadId)
        self.objects[Key] = b"".join(upload["parts"][part["PartNumber"]] for part in MultipartUpload["Parts"])
        return {"ETag": '"complete"'}

    def head_object(self, *, Bucket, Key):
        return {"ContentLength": len(self.objects[Key])}

    def get_object(self, *, Bucket, Key, Range):
        start, end = (int(value) for value in Range.removeprefix("bytes=").split("-"))
        return {"Body": io.BytesIO(self.objects[Key][start:end + 1])}

    def abort_multipart_upload(self, *, Bucket, Key, UploadId):
        self.uploads.pop(UploadId, None)
        self.aborted.append(UploadId)

    def delete_object(self, *, Bucket, Key):
        self.objects.pop(Key, None)

    def put_bucket_cors(self, *, Bucket, CORSConfiguration):
        self.cors = CORSConfiguration


@override_settings(**S3_SETTINGS)
class ResumableUploadTests(TestCase):
    def setUp(self):
        self.shop = Shop.objects.create(name="Reliable Prints", slug="reliable-prints")
        self.s3 = FakeS3Client()
        self.client_patch = patch("printing.resumable.get_s3_client", return_value=self.s3)
        self.client_patch.start()
        self.addCleanup(self.client_patch.stop)
        self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        self.token = self.client.session["upload_tokens"][-1]

    def payload(self, *, name="document.pdf", size=12, content_type="application/pdf"):
        return {
            "submission_token": self.token,
            "customer_name": "Ravi Tiwari",
            "color_mode": "BW",
            "copies": "2",
            "paper_size": "A4",
            "print_side": "SINGLE",
            "page_choice": "all",
            "page_range": "",
            "orientation": "AUTO",
            "files": [{"name": name, "size": size, "type": content_type, "last_modified": 1}],
        }

    def start(self, payload=None, **extra):
        return self.client.post(
            reverse("printing:resumable_start", args=[self.shop.slug]),
            data=json.dumps(payload or self.payload()),
            content_type="application/json",
            **extra,
        )

    def put_parts(self, content):
        upload_file = ResumableUpload.objects.get().files.get()
        upload = self.s3.uploads[upload_file.multipart_upload_id]
        for number, start in enumerate(range(0, len(content), upload_file.part_size), start=1):
            upload["parts"][number] = content[start:start + upload_file.part_size]
        return upload_file

    def test_page_enables_resumable_uploads_only_for_s3_storage(self):
        response = self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        self.assertContains(response, "data-resumable-init-url")
        with override_settings(FILE_STORAGE_BACKEND="django.core.files.storage.FileSystemStorage"):
            response = self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        self.assertNotContains(response, "data-resumable-init-url")

    def test_expired_direct_submission_reservations_are_cleaned_up(self):
        submission = PrintSubmission.objects.create(
            shop=self.shop,
            session_key_hash="a" * 64,
            submission_token="expired-token",
            expires_at=timezone.now() - timedelta(seconds=1),
        )

        call_command("cleanup_expired_print_jobs")

        self.assertFalse(PrintSubmission.objects.filter(pk=submission.pk).exists())

    def test_start_validates_metadata_and_returns_signed_part_urls(self):
        size = 5 * 1024 * 1024 + 8
        response = self.start(self.payload(size=size))
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(len(data["files"][0]["parts"]), 2)
        self.assertEqual(data["files"][0]["parts"][0]["start"], 0)
        self.assertEqual(data["files"][0]["parts"][1]["end"], size)
        self.assertEqual(ResumableUpload.objects.get().session_key_hash.__len__(), 64)

    def test_start_remembers_validated_customer_name_for_the_next_visit(self):
        payload = self.payload()
        payload["customer_name"] = "  Ravi   Tiwari  "

        response = self.start(payload)

        self.assertEqual(response.status_code, 201)
        cookie = response.cookies["printeze_customer_name"]
        self.assertEqual(cookie.value, "Ravi Tiwari")
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        next_page = self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        self.assertContains(next_page, 'value="Ravi Tiwari"')

    def test_retried_start_request_reuses_the_existing_storage_upload(self):
        first = self.start().json()
        second_response = self.start()
        self.assertEqual(second_response.status_code, 201)
        self.assertEqual(second_response.json()["id"], first["id"])
        self.assertEqual(ResumableUpload.objects.count(), 1)
        self.assertEqual(self.s3.counter, 1)

    def test_resume_uses_session_cookie_not_client_ip_and_skips_saved_parts(self):
        content = b"%PDF-" + (b"x" * (5 * 1024 * 1024))
        started = self.start(self.payload(size=len(content)), REMOTE_ADDR="192.0.2.1").json()
        upload_file = ResumableUpload.objects.get().files.get()
        self.s3.uploads[upload_file.multipart_upload_id]["parts"][1] = content[:upload_file.part_size]
        response = self.client.post(started["parts_url"], data="{}", content_type="application/json", REMOTE_ADDR="198.51.100.8")
        self.assertEqual(response.status_code, 200)
        file_data = response.json()["files"][0]
        self.assertEqual(file_data["uploaded_parts"], [1])
        self.assertEqual([part["number"] for part in file_data["parts"]], [2])

    def test_resume_resigns_parts_uploaded_with_wrong_size(self):
        started = self.start(self.payload(size=5 * 1024 * 1024 + 8)).json()
        upload_file = ResumableUpload.objects.get().files.get()
        self.s3.uploads[upload_file.multipart_upload_id]["parts"][1] = b"short"
        response = self.client.post(started["parts_url"], data="{}", content_type="application/json")
        data = response.json()["files"][0]
        self.assertEqual(data["uploaded_parts"], [])
        self.assertEqual([part["number"] for part in data["parts"]], [1, 2])

    def test_resource_busy_completion_is_retryable_and_keeps_completed_source(self):
        from .processing import ProcessingBusy
        content = b"%PDF-1.7 test"
        started = self.start(self.payload(size=len(content))).json()
        upload_file = self.put_parts(content)
        with patch("printing.resumable.prepare_print_jobs_from_storage", side_effect=ProcessingBusy("Busy")):
            response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json().get("retryable"))
        self.assertEqual(response["Retry-After"], "5")
        self.assertEqual(self.s3.objects.get(upload_file.object_key), content)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.UPLOADING)

    def test_stale_cancellation_cannot_delete_a_completed_job_source(self):
        from .resumable import abort_upload
        content = b"%PDF-1.7 test"
        started = self.start(self.payload(size=len(content))).json()
        upload_file = self.put_parts(content)
        stale = ResumableUpload.objects.get()
        with patch("printing.services.default_storage.open", return_value=ContentFile(content)):
            response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 200)
        abort_upload(stale)
        self.assertEqual(self.s3.objects.get(upload_file.object_key), content)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.COMPLETED)

    def test_stale_cancellation_cannot_interrupt_active_completion(self):
        from .resumable import abort_upload, IncompleteUpload
        self.start()
        stale = ResumableUpload.objects.get()
        upload_file = stale.files.get()
        ResumableUpload.objects.filter(pk=stale.pk).update(status=ResumableUpload.Status.COMPLETING)
        with self.assertRaises(IncompleteUpload):
            abort_upload(stale)
        self.assertIn(upload_file.multipart_upload_id, self.s3.uploads)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.COMPLETING)

    def test_complete_verifies_object_creates_job_and_is_idempotent(self):
        content = b"%PDF-1.7 test"
        payload = self.payload(size=len(content))
        payload["comment"] = "Print only pages 1–5."
        started = self.start(payload).json()
        upload_file = self.put_parts(content)
        with patch("printing.services.default_storage.open", return_value=ContentFile(content)):
            response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 200)
        job = PrintJob.objects.get()
        self.assertEqual(response.json()["redirect_url"], reverse("printing:otp", args=[job.uuid]))
        self.assertEqual(job.uuid, upload_file.job_uuid)
        self.assertEqual(job.document.name, upload_file.object_key)
        self.assertEqual(job.customer_name, "Ravi Tiwari")
        self.assertEqual(job.comment, "Print only pages 1–5.")
        self.assertNotIn(self.token, self.client.session["upload_tokens"])
        repeated = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(PrintJob.objects.count(), 1)

    def test_resumable_upload_prices_selected_color_and_paper_size(self):
        from .tests import png_file

        ShopPricingTier.objects.create(shop=self.shop, min_pages=1, rate_per_page='2')
        ShopPricingTier.objects.create(shop=self.shop, min_pages=1, rate_per_page='20', color_mode='COLOR', paper_size='A3')
        content = png_file().read()
        payload = self.payload(name='image.png', size=len(content), content_type='image/png')
        payload.update(color_mode='COLOR', paper_size='A3')
        started = self.start(payload).json()
        self.put_parts(content)
        with patch('printing.services.default_storage.open', return_value=ContentFile(content)):
            response = self.client.post(started['complete_url'], data='{}', content_type='application/json')
        self.assertEqual(response.status_code, 200)
        job = PrintJob.objects.get()
        self.assertEqual(job.rate_per_page, 20)
        self.assertEqual(job.estimated_price, 40)

    @override_settings(MAX_IMAGE_PIXELS=100)
    def test_resumable_image_pixel_limit_rejects_and_deletes_object(self):
        from .tests import png_file
        content = png_file().read()
        started = self.start(self.payload(name="image.png", size=len(content), content_type="image/png")).json()
        upload_file = self.put_parts(content)
        response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(PrintJob.objects.exists())
        self.assertNotIn(upload_file.object_key, self.s3.objects)

    def test_incomplete_upload_can_be_retried_without_creating_a_job(self):
        size = 5 * 1024 * 1024 + 8
        started = self.start(self.payload(size=size)).json()
        response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["incomplete"])
        self.assertFalse(PrintJob.objects.exists())
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.UPLOADING)

    def test_completion_recovers_object_finished_before_database_update(self):
        content = b"%PDF-1.7 test"
        started = self.start(self.payload(size=len(content))).json()
        upload_file = self.put_parts(content)
        self.s3.uploads.pop(upload_file.multipart_upload_id)
        self.s3.objects[upload_file.object_key] = content
        missing = ClientError({"Error": {"Code": "NoSuchUpload"}}, "ListParts")
        with patch.object(self.s3, "list_parts", side_effect=missing):
            with patch("printing.services.default_storage.open", return_value=ContentFile(content)):
                response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PrintJob.objects.get().document.name, upload_file.object_key)

    def test_failed_abort_remains_retryable_and_does_not_claim_cleanup(self):
        started = self.start().json()
        unavailable = ClientError({"Error": {"Code": "ServiceUnavailable"}}, "AbortMultipartUpload")
        with patch.object(self.s3, "abort_multipart_upload", side_effect=unavailable):
            response = self.client.post(started["abort_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.UPLOADING)
        self.assertEqual(self.client.post(started["abort_url"], data="{}", content_type="application/json").status_code, 204)
        self.assertEqual(ResumableUpload.objects.get().files.get().status, ResumableUploadFile.Status.ABORTED)

    def test_invalid_final_signature_is_deleted_and_rejected(self):
        content = b"not-a-real-pdf"
        started = self.start(self.payload(size=len(content))).json()
        upload_file = self.put_parts(content)
        response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(PrintJob.objects.exists())
        self.assertNotIn(upload_file.object_key, self.s3.objects)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.FAILED)

    def test_conversion_failure_rejects_and_deletes_uploaded_office_source(self):
        content = b"PK\x03\x04sample"
        started = self.start(self.payload(
            name="slides.pptx", size=len(content),
            content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )).json()
        upload_file = self.put_parts(content)
        with patch("printing.resumable.prepare_print_jobs_from_storage", side_effect=ConversionError("Office conversion failed. Try a PDF instead.")):
            response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 422)
        self.assertIn("Try a PDF", response.json()["error"])
        self.assertFalse(PrintJob.objects.exists())
        self.assertNotIn(upload_file.object_key, self.s3.objects)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.FAILED)

    def test_pdf_page_limit_rejects_and_deletes_completed_resumable_object(self):
        from .test_pdf_limits import pdf_bytes

        content = pdf_bytes(501)
        started = self.start(self.payload(size=len(content))).json()
        upload_file = self.put_parts(content)
        with patch("printing.services.default_storage.open", return_value=ContentFile(content)):
            response = self.client.post(started["complete_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 422)
        self.assertIn("500 pages or fewer", response.json()["error"])
        self.assertFalse(PrintJob.objects.exists())
        self.assertNotIn(upload_file.object_key, self.s3.objects)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.FAILED)

    def test_shop_closing_during_resumable_conversion_discards_staged_pdf(self):
        content = b"PK\x03\x04sample"
        started = self.start(self.payload(
            name="slides.pptx", size=len(content),
            content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )).json()
        upload_file = self.put_parts(content)
        staged = {}

        def open_storage(key, mode="rb"):
            return ContentFile(staged.get(key, self.s3.objects.get(key, b"")), name="source")

        def save_storage(key, content_file):
            self.assertEqual(upload_lock.call_count, 1)
            self.assertEqual(shop_lock.call_count, 0)
            staged[key] = content_file.read()
            return key

        def convert_and_close(*args, **kwargs):
            self.assertEqual(upload_lock.call_count, 1)
            self.assertEqual(shop_lock.call_count, 0)
            self.shop.accepting_jobs = False
            self.shop.save(update_fields=["accepting_jobs"])
            return ContentFile(b"%PDF-test", name="document.pdf")

        def price_before_lock(**_kwargs):
            self.assertEqual(upload_lock.call_count, 1)
            self.assertEqual(shop_lock.call_count, 0)
            return {}

        with patch.object(ResumableUpload.objects, "select_for_update", wraps=ResumableUpload.objects.select_for_update) as upload_lock:
            with patch.object(Shop.objects, "select_for_update", wraps=Shop.objects.select_for_update) as shop_lock:
                with patch("printing.services.default_storage.open", side_effect=open_storage):
                    with patch("printing.services.default_storage.save", side_effect=save_storage):
                        with patch("printing.services.default_storage.delete", side_effect=staged.pop):
                            with patch("printing.services.convert_office_file", side_effect=convert_and_close):
                                with patch("printing.services.pricing_snapshot", side_effect=price_before_lock):
                                    response = self.client.post(started["complete_url"], data="{}", content_type="application/json")

        self.assertEqual(response.status_code, 409)
        self.assertEqual(upload_lock.call_count, 2)
        self.assertEqual(shop_lock.call_count, 1)
        self.assertFalse(PrintJob.objects.exists())
        self.assertEqual(staged, {})
        self.assertIn(upload_file.object_key, self.s3.objects)
        self.assertEqual(ResumableUpload.objects.get().status, ResumableUpload.Status.UPLOADING)

    def test_another_browser_session_cannot_resume_upload(self):
        started = self.start().json()
        self.client.cookies.clear()
        response = self.client.post(started["parts_url"], data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 404)

    def test_start_rejects_too_many_files_and_bad_extension(self):
        payload = self.payload(name="payload.exe", content_type="application/octet-stream")
        response = self.start(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Upload a PDF", response.json()["fields"]["files"][0])
        self.assertFalse(ResumableUpload.objects.exists())

    def test_start_returns_field_errors_for_invalid_print_preferences(self):
        payload = self.payload()
        payload["copies"] = "99"
        response = self.start(payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("copies", response.json()["fields"])
        self.assertFalse(ResumableUpload.objects.exists())

    @override_settings(
        SITE_URL="https://printeze.in/path",
        CSRF_TRUSTED_ORIGINS=["https://www.printeze.in", "https://printeze.in"],
    )
    def test_cors_command_allows_only_browser_part_uploads_from_site_origins(self):
        call_command("configure_upload_cors", verbosity=0)
        rule = self.s3.cors["CORSRules"][0]
        self.assertEqual(rule["AllowedMethods"], ["PUT"])
        self.assertEqual(rule["AllowedOrigins"], ["https://printeze.in", "https://www.printeze.in"])
