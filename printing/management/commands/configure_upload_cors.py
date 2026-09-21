from urllib.parse import urlparse

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from printing.resumable import configure_bucket_cors


class Command(BaseCommand):
    help = "Allow browser multipart PUT requests from this site's configured HTTPS origins."

    def handle(self, *args, **options):
        if settings.FILE_STORAGE_BACKEND not in settings.S3_STORAGE_BACKENDS:
            raise CommandError("Private S3-compatible storage is not configured.")
        candidates = [settings.SITE_URL, *settings.CSRF_TRUSTED_ORIGINS]
        origins = []
        for candidate in candidates:
            parsed = urlparse(candidate)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                continue
            origin = f"{parsed.scheme}://{parsed.netloc}"
            if origin not in origins:
                origins.append(origin)
        if not origins:
            raise CommandError("No valid SITE_URL or CSRF_TRUSTED_ORIGINS are configured.")
        configure_bucket_cors(origins)
        self.stdout.write(self.style.SUCCESS(f"Configured resumable upload CORS for: {', '.join(origins)}"))
