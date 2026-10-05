import io
import subprocess
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pymupdf
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from business.models import BusinessProfile
from .conversion import ConversionError, convert_office_file
from .models import PrintJob, ResumableUpload, ResumableUploadFile, Shop
from .services import (
    delete_replaced_uploads,
    persist_prepared_jobs,
    prepare_print_files,
    prepare_print_jobs_from_storage,
)
from .test_storage_portability import PATHLESS_STORAGES, PathlessMemoryStorage


def pdf_bytes():
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Converted page")
        return document.tobytes()


OFFICE_FILES = (
    ("letter.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "application/msword"),
    ("letter.docx", b"PK\x03\x04", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("slides.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "application/vnd.ms-powerpoint"),
    ("slides.pptx", b"PK\x03\x04", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
)


@override_settings(STORAGES=PATHLESS_STORAGES)
class OfficePaymentTests(TestCase):
    def setUp(self):
        PathlessMemoryStorage.files.clear()
        self.shop = Shop.objects.create(name="Test & Print", slug="test-print")
        self.user = get_user_model().objects.create_user("owner", password="test-pass")
        self.shop.owner = self.user
        self.shop.save(update_fields=["owner"])
        BusinessProfile.objects.create(user=self.user, phone="9876543210", terms_accepted_at=timezone.now())

    def upload_payload(self, document):
        self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        return {
            "submission_token": self.client.session["upload_tokens"][-1],
            "customer_name": "Ravi", "document": document,
            "color_mode": "BW", "copies": 2, "paper_size": "A4",
            "print_side": "SINGLE", "page_choice": "all", "page_range": "",
            "orientation": "AUTO",
        }

    def test_office_uploads_become_printable_pdfs(self):
        for name, header, mime in OFFICE_FILES:
            with self.subTest(name=name):
                with patch("printing.services.convert_office_file", return_value=ContentFile(pdf_bytes(), name="document.pdf")):
                    response = self.client.post(
                        reverse("printing:shop_upload", args=[self.shop.slug]),
                        self.upload_payload(SimpleUploadedFile(name, header + b"sample", content_type=mime)),
                    )
                self.assertEqual(response.status_code, 302)
                job = PrintJob.objects.latest("pk")
                self.assertEqual(job.original_filename, name)
                self.assertEqual(job.file_type, "pdf")
                self.assertTrue(job.is_previewable)
                self.assertEqual(job.document_page_count, 1)
                self.assertTrue(job.document.name.endswith(".pdf"))
                with job.document.open("rb") as source:
                    self.assertTrue(source.read().startswith(b"%PDF-"))

    def test_conversion_failure_does_not_create_a_job(self):
        name, header, mime = OFFICE_FILES[1]
        with patch("printing.services.convert_office_file", side_effect=ConversionError("Office conversion failed. Try a PDF instead.")):
            response = self.client.post(
                reverse("printing:submit_request", args=[self.shop.slug]),
                self.upload_payload(SimpleUploadedFile(name, header, content_type=mime)),
            )
        self.assertEqual(response.status_code, 422)
        self.assertIn("Try a PDF", response.json()["error"])
        self.assertFalse(PrintJob.objects.exists())

    def test_direct_upload_stages_before_shop_lock_and_rechecks_shop_after_conversion(self):
        name, header, mime = OFFICE_FILES[1]
        original_save = default_storage.save
        events = []

        def save_before_lock(path, content, *args, **kwargs):
            self.assertEqual(lock.call_count, 0)
            events.append("storage")
            return original_save(path, content, *args, **kwargs)

        def convert_and_close_shop(*args, **kwargs):
            self.assertEqual(lock.call_count, 0)
            events.append("conversion")
            self.shop.accepting_jobs = False
            self.shop.save(update_fields=["accepting_jobs"])
            return ContentFile(pdf_bytes(), name="document.pdf")

        def price_before_lock(**_kwargs):
            self.assertEqual(lock.call_count, 0)
            events.append("pricing")
            return {}

        with patch.object(Shop.objects, "select_for_update", wraps=Shop.objects.select_for_update) as lock:
            with patch("printing.services.default_storage.save", side_effect=save_before_lock):
                with patch("printing.services.convert_office_file", side_effect=convert_and_close_shop):
                    with patch("printing.services.pricing_snapshot", side_effect=price_before_lock):
                        response = self.client.post(
                            reverse("printing:shop_upload", args=[self.shop.slug]),
                            self.upload_payload(SimpleUploadedFile(name, header + b"sample", content_type=mime)),
                        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(events, ["conversion", "storage", "pricing"])
        self.assertEqual(lock.call_count, 1)
        self.assertFalse(PrintJob.objects.exists())
        self.assertEqual(PathlessMemoryStorage.files, {})

    def test_concurrent_direct_submission_token_is_reserved_before_conversion(self):
        name, header, mime = OFFICE_FILES[1]
        token_payload = self.upload_payload(SimpleUploadedFile(name, header + b"sample", content_type=mime))
        second_client = self.client.__class__()
        for key, morsel in self.client.cookies.items():
            second_client.cookies[key] = morsel.value
        responses = []

        def convert_and_retry(*args, **kwargs):
            duplicate_payload = dict(token_payload)
            duplicate_payload["document"] = SimpleUploadedFile(name, header + b"again", content_type=mime)
            responses.append(second_client.post(
                reverse("printing:shop_upload", args=[self.shop.slug]), duplicate_payload,
            ))
            return ContentFile(pdf_bytes(), name="document.pdf")

        with patch("printing.services.convert_office_file", side_effect=convert_and_retry):
            response = self.client.post(
                reverse("printing:shop_upload", args=[self.shop.slug]), token_payload,
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(responses), 1)
        self.assertEqual(responses[0].status_code, 409)
        self.assertEqual(PrintJob.objects.count(), 1)

    def test_direct_office_files_share_one_batch_conversion_deadline(self):
        name, header, mime = OFFICE_FILES[1]
        form = SimpleNamespace(
            cleaned_data={
                "customer_name": "Ravi", "color_mode": "BW", "copies": 1,
                "paper_size": "A4", "print_side": "SINGLE", "page_range": "",
                "orientation": "AUTO", "comment": "",
            },
            documents=[
                SimpleUploadedFile(name, header + b"first", content_type=mime),
                SimpleUploadedFile(name, header + b"second", content_type=mime),
            ],
        )
        times = iter([0, 0, 1, 2, 3, 55, 56, 57, 58, 59])
        conversion_timeouts = []

        def convert(_source, _filename, *, timeout):
            conversion_timeouts.append(timeout)
            return ContentFile(pdf_bytes(), name="document.pdf")

        with patch("printing.services.time.monotonic", side_effect=lambda: next(times)):
            with patch("printing.services.convert_office_file", side_effect=convert):
                with patch("printing.services.pricing_snapshot", return_value={}):
                    prepared = prepare_print_files(form=form, shop=self.shop, deadline=100)

        self.assertEqual(conversion_timeouts, [60, 44])
        self.assertEqual(len(prepared.files), 2)
        for key in prepared.staged_keys:
            default_storage.delete(key)

    def test_database_failure_after_direct_staging_removes_the_staged_file(self):
        payload = self.upload_payload(SimpleUploadedFile(
            "assignment.pdf", pdf_bytes(), content_type="application/pdf",
        ))

        with patch.object(PrintJob, "save", side_effect=RuntimeError("database unavailable")):
            response = self.client.post(
                reverse("printing:shop_upload", args=[self.shop.slug]), payload,
            )

        self.assertEqual(response.status_code, 503)
        self.assertFalse(PrintJob.objects.exists())
        self.assertEqual(PathlessMemoryStorage.files, {})

    def test_receipt_links_back_to_upload_and_encodes_upi_payment(self):
        job = PrintJob.objects.create(
            shop=self.shop, request_code="4821", customer_name="Ravi",
            original_filename="file.pdf", file_type="pdf", file_size=10,
            expires_at=timezone.now() + timedelta(hours=1),
            estimated_price=Decimal("12.50"),
        )
        receipt_url = reverse("printing:otp", args=[job.uuid])
        receipt = self.client.get(receipt_url)
        self.assertContains(receipt, "Print another")
        self.assertContains(receipt, reverse("printing:shop_upload", args=[self.shop.slug]))
        self.assertNotContains(receipt, "Pay with UPI")
        self.client.force_login(self.user)
        account_url = reverse("business:account")
        self.assertContains(self.client.get(account_url), "Shop UPI ID")
        invalid = self.client.post(account_url, {"action": "profile", "full_name": "Owner", "mobile_number": "", "upi_id": "not a vpa"})
        self.assertContains(invalid, "Enter a valid UPI ID")
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.upi_id, "")
        saved = self.client.post(account_url, {"action": "profile", "full_name": "Owner", "mobile_number": "", "upi_id": "print.shop@bank"})
        self.assertEqual(saved.status_code, 302)
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.upi_id, "print.shop@bank")
        self.client.logout()
        receipt = self.client.get(receipt_url)
        self.assertContains(receipt, "Pay with UPI")
        self.assertContains(receipt, 'id="pay-with-upi" class="button" href="upi://pay?')
        self.assertContains(receipt, '<summary class="button button-secondary">UPI ID</summary>', html=True)
        self.assertContains(receipt, 'value="print.shop@bank"')
        self.assertContains(receipt, "Copy ID")
        self.assertNotContains(receipt, "Open payment link")
        self.assertNotContains(receipt, "on iPhone")
        params = parse_qs(urlsplit(receipt.context["upi_url"]).query)
        self.assertRegex(params.pop("tr")[0], r"^[a-f0-9]{32}$")
        self.assertEqual(params, {
            "pa": ["print.shop@bank"], "pn": ["Test & Print"], "cu": ["INR"],
            "tn": ["Printeze print request"], "am": ["12.50"],
        })
        self.assertEqual(receipt.context["upi_amount"], Decimal("12.50"))
        self.assertEqual(receipt["Cache-Control"], "private, no-store")
        job.status = PrintJob.Status.COMPLETED
        job.save(update_fields=["status"])
        self.assertNotContains(self.client.get(receipt_url), "Pay with UPI")

    def test_single_shop_choices_are_hidden_and_submit_valid_values(self):
        self.shop.supports_color = False
        self.shop.supports_a3 = False
        self.shop.supports_double_sided = False
        self.shop.save(update_fields=["supports_color", "supports_a3", "supports_double_sided"])
        page = self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        for field, value in (("color_mode", "BW"), ("paper_size", "A4"), ("print_side", "SINGLE")):
            self.assertContains(page, f'type="hidden" name="{field}" value="{value}"')
        self.assertNotContains(page, "<legend>Print type</legend>")
        self.assertEqual(page.context["form"].fields["color_mode"].initial, "BW")

    def test_resumable_office_conversion_uses_pathless_storage_and_removes_source(self):
        original_key = f"printjobs/{uuid.uuid4()}/document.pptx"
        default_storage.save(original_key, ContentFile(b"PK\x03\x04sample"))
        upload = ResumableUpload.objects.create(
            shop=self.shop, session_key_hash="a" * 64, submission_token="token",
            preferences={"customer_name": "Ravi", "color_mode": "BW", "copies": 1,
                         "paper_size": "A4", "print_side": "SINGLE", "page_range": "",
                         "orientation": "AUTO", "comment": "", "request_metadata": []},
            expires_at=timezone.now() + timedelta(hours=1),
        )
        ResumableUploadFile.objects.create(
            upload=upload, original_filename="slides.pptx", file_size=12,
            content_type=OFFICE_FILES[3][2], object_key=original_key,
            multipart_upload_id="finished", part_size=5242880,
            status=ResumableUploadFile.Status.COMPLETED,
        )
        with patch("printing.services.convert_office_file", return_value=ContentFile(pdf_bytes(), name="document.pdf")):
            with self.captureOnCommitCallbacks(execute=True):
                prepared = prepare_print_jobs_from_storage(upload=upload)
                with transaction.atomic():
                    job = persist_prepared_jobs(
                        prepared=prepared,
                        shop=self.shop,
                        upload_batch=upload.upload_batch,
                        preferences=upload.preferences,
                        expires_at=timezone.now() + timedelta(hours=1),
                    )[0]
                    transaction.on_commit(
                        lambda: delete_replaced_uploads(prepared.originals_to_delete)
                    )
        self.assertEqual(job.file_type, "pdf")
        self.assertEqual(job.original_filename, "slides.pptx")
        self.assertTrue(default_storage.exists(job.document.name))
        self.assertFalse(default_storage.exists(original_key))


class ConversionRunnerTests(TestCase):
    def test_converter_validates_generated_pdf(self):
        def produce_pdf(command, **_kwargs):
            outdir = Path(command[command.index("--outdir") + 1])
            (outdir / "source.pdf").write_bytes(pdf_bytes())
            return subprocess.CompletedProcess(command, 0)

        with patch("printing.conversion.shutil.which", return_value="/usr/bin/soffice"), patch("printing.conversion._run_office", side_effect=produce_pdf):
            result = convert_office_file(io.BytesIO(b"PK\x03\x04sample"), "slides.pptx")
        self.assertEqual(result.name, "document.pdf")
        self.assertTrue(result.read().startswith(b"%PDF-"))

    def test_converter_reports_missing_binary(self):
        with patch("printing.conversion.shutil.which", return_value=None):
            with self.assertRaisesRegex(ConversionError, "temporarily unavailable"):
                convert_office_file(io.BytesIO(b"sample"), "slides.ppt")

    def test_converter_accepts_a_shorter_batch_timeout(self):
        def produce_pdf(command, **_kwargs):
            outdir = Path(command[command.index("--outdir") + 1])
            (outdir / "source.pdf").write_bytes(pdf_bytes())
            return subprocess.CompletedProcess(command, 0)

        with patch("printing.conversion.shutil.which", return_value="/usr/bin/soffice"), patch(
            "printing.conversion._run_office", side_effect=produce_pdf,
        ) as run:
            convert_office_file(io.BytesIO(b"PK\x03\x04sample"), "slides.pptx", timeout=3)
        self.assertEqual(run.call_args.kwargs["timeout"], 3)
