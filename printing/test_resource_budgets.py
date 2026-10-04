"""Regression tests for the resource limits described in issue #26."""

import io
import tempfile
from datetime import timedelta
from unittest.mock import patch

import pymupdf
from PIL import Image, ImageOps
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import PrintJob, Shop
from .preview import PreviewError, get_print_page, prepare_preview


def pdf_upload(*, pages=1, page_size=(100, 100)):
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page(width=page_size[0], height=page_size[1])
    content = document.tobytes()
    document.close()
    return SimpleUploadedFile("budget.pdf", content, content_type="application/pdf")


def png_upload(*, size):
    output = io.BytesIO()
    Image.new("RGB", size, "white").save(output, format="PNG")
    return SimpleUploadedFile("budget.png", output.getvalue(), content_type="image/png")


class ResourceBudgetTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media = tempfile.TemporaryDirectory(prefix="printeze-budget-tests-")
        cls.media_settings = override_settings(MEDIA_ROOT=cls.media.name)
        cls.media_settings.enable()

    @classmethod
    def tearDownClass(cls):
        cls.media_settings.disable()
        cls.media.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.owner = get_user_model().objects.create_user("budget-owner", password="test-pass")
        self.shop = Shop.objects.create(name="Budget Shop", slug="budget-shop", owner=self.owner)

    def submit(self, upload):
        self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        token = self.client.session["upload_tokens"][-1]
        return self.client.post(
            reverse("printing:submit_request", args=[self.shop.slug]),
            {
                "submission_token": token,
                "customer_name": "Budget Tester",
                "document": upload,
                "color_mode": PrintJob.ColorMode.BW,
                "copies": 1,
                "paper_size": PrintJob.PaperSize.A4,
                "print_side": PrintJob.PrintSide.SINGLE,
                "page_choice": "all",
                "page_range": "",
                "orientation": PrintJob.Orientation.AUTO,
            },
        )

    def saved_job(self, upload, file_type):
        return PrintJob.objects.create(
            request_code="4827",
            customer_name="Budget Tester",
            shop=self.shop,
            original_filename=upload.name,
            document=upload,
            file_type=file_type,
            file_size=upload.size,
            expires_at=timezone.now() + timedelta(hours=1),
        )

    @override_settings(MAX_PDF_PAGES=2)
    def test_pdf_page_budget_accepts_below_and_at_limit_and_rejects_above(self):
        for pages, expected_status in ((1, 201), (2, 201), (3, 400)):
            with self.subTest(pages=pages):
                before = PrintJob.objects.count()
                response = self.submit(pdf_upload(pages=pages))
                self.assertEqual(response.status_code, expected_status)
                self.assertEqual(PrintJob.objects.count(), before + (pages <= 2))
                if pages == 3:
                    self.assertIn("page", str(response.json()["fields"]["document"]).lower())
        # Rejection must not leave this worker unable to accept a small file.
        self.assertEqual(self.submit(pdf_upload()).status_code, 201)

    @override_settings(MAX_IMAGE_PIXELS=10_000)
    def test_image_pixel_budget_accepts_below_and_at_limit_and_rejects_above(self):
        for size, expected_status in (((99, 100), 201), ((100, 100), 201), ((101, 100), 400)):
            with self.subTest(size=size):
                before = PrintJob.objects.count()
                response = self.submit(png_upload(size=size))
                self.assertEqual(response.status_code, expected_status)
                self.assertEqual(PrintJob.objects.count(), before + (size[0] * size[1] <= 10_000))
                if size == (101, 100):
                    self.assertIn("pixel", str(response.json()["fields"]["document"]).lower())

    @override_settings(MAX_PDF_PAGES=2)
    def test_existing_over_budget_pdf_is_not_rendered_or_given_preview_urls(self):
        job = self.saved_job(pdf_upload(pages=3), "pdf")
        self.client.force_login(self.owner)
        with patch.object(pymupdf.Page, "get_pixmap", side_effect=AssertionError("rasterized")) as raster:
            response = self.client.get(reverse("staff_dashboard:preview", args=[job.uuid]))
        self.assertEqual(response.status_code, 410)
        raster.assert_not_called()
        self.assertTemplateUsed(response, "staff/document_unavailable.html")

    def test_pdf_raster_pixel_budget_checks_geometry_before_rendering(self):
        # A 100pt square at the preview zoom of 1.6 becomes 160x160 pixels.
        for budget, accepted in ((25_599, False), (25_600, True), (25_601, True)):
            with self.subTest(budget=budget), override_settings(MAX_PDF_RASTER_PIXELS=budget):
                job = self.saved_job(pdf_upload(), "pdf")
                if accepted:
                    self.assertEqual(prepare_preview(job), 1)
                else:
                    with patch.object(pymupdf.Page, "get_pixmap", side_effect=AssertionError("rasterized")) as raster:
                        with self.assertRaises(PreviewError):
                            prepare_preview(job)
                    raster.assert_not_called()

    @override_settings(MAX_PDF_RASTER_PIXELS=25_600)
    def test_upload_rejects_oversized_pdf_geometry(self):
        response = self.submit(pdf_upload(page_size=(1_000, 1_000)))
        self.assertEqual(response.status_code, 400)
        self.assertIn("document", response.json()["fields"])
        self.assertFalse(PrintJob.objects.exists())

    @override_settings(MAX_PDF_RASTER_PIXELS=25_600)
    def test_oversized_pdf_page_is_rejected_before_raster_allocation(self):
        job = self.saved_job(pdf_upload(page_size=(1_000, 1_000)), "pdf")
        with patch.object(pymupdf.Page, "get_pixmap", side_effect=AssertionError("rasterized")) as raster:
            with self.assertRaises(PreviewError):
                prepare_preview(job)
        raster.assert_not_called()

    def test_print_raster_budget_checks_full_resolution_before_rendering(self):
        # The print zoom of 2.4 makes a 100pt square 240x240 pixels.
        for budget, accepted in ((57_599, False), (57_600, True), (57_601, True)):
            with self.subTest(budget=budget), override_settings(MAX_PDF_RASTER_PIXELS=budget):
                job = self.saved_job(pdf_upload(), "pdf")
                if accepted:
                    self.assertTrue(get_print_page(job, 1).startswith(b"\x89PNG"))
                else:
                    with patch.object(pymupdf.Page, "get_pixmap", side_effect=AssertionError("rasterized")) as raster:
                        with self.assertRaises(PreviewError):
                            get_print_page(job, 1)
                    raster.assert_not_called()

    @override_settings(MAX_IMAGE_PIXELS=10_000)
    def test_existing_over_budget_image_is_rejected_before_full_size_conversion(self):
        job = self.saved_job(png_upload(size=(101, 100)), "png")
        with patch.object(ImageOps, "exif_transpose", side_effect=AssertionError("decoded")) as transpose:
            with self.assertRaises(PreviewError):
                prepare_preview(job)
        transpose.assert_not_called()
