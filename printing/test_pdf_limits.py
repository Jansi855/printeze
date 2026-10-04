import io

import pymupdf
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .models import PrintJob, Shop
from .pdf_limits import PDFLimitError
from .pricing import document_page_count
from .test_storage_portability import PATHLESS_STORAGES, PathlessMemoryStorage


def pdf_bytes(pages=1, width=595, height=842):
    with pymupdf.open() as document:
        for _ in range(pages):
            document.new_page(width=width, height=height)
        return document.tobytes()


class PDFLimitTests(SimpleTestCase):
    def test_page_count_boundary(self):
        self.assertEqual(document_page_count("pdf", io.BytesIO(pdf_bytes(500))), 500)
        with self.assertRaisesRegex(PDFLimitError, "500 pages or fewer"):
            document_page_count("pdf", io.BytesIO(pdf_bytes(501)))

    def test_pixel_budget_at_300_dpi_including_later_pages(self):
        self.assertEqual(document_page_count("pdf", io.BytesIO(pdf_bytes(width=2400, height=960))), 1)
        with pymupdf.open(stream=pdf_bytes(), filetype="pdf") as document:
            document.new_page(width=2401, height=960)
            source = io.BytesIO(document.tobytes())
        with self.assertRaisesRegex(PDFLimitError, "page that is too large"):
            document_page_count("pdf", source)
        self.assertEqual(source.tell(), 0)

    def test_rotation_does_not_change_the_pixel_budget(self):
        with pymupdf.open(stream=pdf_bytes(width=2400, height=960), filetype="pdf") as document:
            document[0].set_rotation(90)
            self.assertEqual(document_page_count("pdf", io.BytesIO(document.tobytes())), 1)


@override_settings(STORAGES=PATHLESS_STORAGES)
class PDFLimitUploadTests(TestCase):
    def setUp(self):
        PathlessMemoryStorage.files.clear()
        self.shop = Shop.objects.create(name="PDF Limits", slug="pdf-limits")

    def submit(self, content):
        page = self.client.get(reverse("printing:shop_upload", args=[self.shop.slug]))
        self.assertContains(page, 'data-pdf-dpi="300"')
        return self.client.post(reverse("printing:submit_request", args=[self.shop.slug]), {
            "submission_token": self.client.session["upload_tokens"][-1],
            "customer_name": "PDF Test", "copies": 1, "color_mode": "BW",
            "paper_size": "A4", "print_side": "SINGLE", "page_choice": "all",
            "orientation": "AUTO", "document": SimpleUploadedFile("document.pdf", content, content_type="application/pdf"),
        })

    def test_rejected_pdfs_leave_no_jobs_or_staged_files(self):
        for content, message in (
            (pdf_bytes(501), "500 pages or fewer"),
            (pdf_bytes(width=2401, height=960), "page that is too large"),
        ):
            with self.subTest(message=message):
                response = self.submit(content)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, str(response.json()["fields"]["document"]))
                self.assertFalse(PrintJob.objects.exists())
                self.assertFalse(PathlessMemoryStorage.files)

    def test_500_page_pdf_creates_a_job(self):
        self.assertEqual(self.submit(pdf_bytes(500)).status_code, 201)
        self.assertEqual(PrintJob.objects.get().document_page_count, 500)
