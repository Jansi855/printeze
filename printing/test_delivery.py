from datetime import timedelta

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from .delivery import accelerated_object_response, object_delivery_origin, signed_object_url


class FakeS3Storage:
    def __init__(self):
        self.calls = []

    def url(self, name, **kwargs):
        self.calls.append((name, kwargs))
        return f"https://private-bucket.example.test/{name}?signed=yes"


class FakeLocalStorage:
    def path(self, name):
        return f"/private/media/{name}"


S3_SETTINGS = {
    "DIRECT_OBJECT_DELIVERY_ENABLED": True,
    "FILE_STORAGE_BACKEND": "storages.backends.s3.S3Storage",
    "DOCUMENT_URL_TTL_SECONDS": 300,
}


class PrivateObjectDeliveryTests(SimpleTestCase):
    @override_settings(**S3_SETTINGS)
    def test_s3_url_is_short_lived_inline_and_no_store(self):
        storage = FakeS3Storage()

        url = signed_object_url(
            storage,
            "printjobs/job/document.pdf",
            content_type="application/pdf",
            filename="request-1234.pdf",
            expires_at=timezone.now() + timedelta(seconds=90),
        )

        self.assertIn("signed=yes", url)
        name, kwargs = storage.calls[0]
        self.assertEqual(name, "printjobs/job/document.pdf")
        self.assertLessEqual(kwargs["expire"], 90)
        self.assertEqual(kwargs["http_method"], "GET")
        self.assertEqual(kwargs["parameters"]["ResponseContentType"], "application/pdf")
        self.assertIn("no-store", kwargs["parameters"]["ResponseCacheControl"])
        self.assertEqual(
            kwargs["parameters"]["ResponseContentDisposition"],
            'inline; filename="request-1234.pdf"',
        )

    @override_settings(**S3_SETTINGS)
    def test_s3_delivery_redirect_and_origin(self):
        storage = FakeS3Storage()
        response = accelerated_object_response(
            storage,
            "printpreviews/job/preview-0001.png",
            content_type="image/png",
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("https://private-bucket.example.test/"))
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            object_delivery_origin(storage, "printjobs/job/document.pdf"),
            "https://private-bucket.example.test",
        )

    @override_settings(
        DIRECT_OBJECT_DELIVERY_ENABLED=False,
        FILE_STORAGE_BACKEND="django.core.files.storage.FileSystemStorage",
        PROTECTED_MEDIA_ACCEL_REDIRECT=True,
        PROTECTED_MEDIA_ACCEL_PREFIX="/_protected-media",
    )
    def test_local_private_file_uses_internal_nginx_redirect(self):
        response = accelerated_object_response(
            FakeLocalStorage(),
            "printjobs/job/document.pdf",
            content_type="application/pdf",
            filename="request-1234.pdf",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["X-Accel-Redirect"],
            "/_protected-media/printjobs/job/document.pdf",
        )
        self.assertEqual(response["Content-Disposition"], 'inline; filename="request-1234.pdf"')

    @override_settings(**S3_SETTINGS)
    def test_unsafe_storage_name_is_never_signed(self):
        storage = FakeS3Storage()
        self.assertIsNone(
            signed_object_url(storage, "../secret", content_type="application/octet-stream")
        )
        self.assertEqual(storage.calls, [])
