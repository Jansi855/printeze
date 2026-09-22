import logging
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect

logger = logging.getLogger("printing")


def _safe_storage_name(name):
    """Return a normalized private-storage key, rejecting path traversal."""
    path = PurePosixPath(name)
    if not name or path.is_absolute() or ".." in path.parts or "\\" in name:
        raise ValueError("Unsafe private storage name")
    return str(path)


def signed_object_url(storage, name, *, content_type, filename=None, expires_at=None):
    """Build a short-lived S3 URL without fetching the object through Django."""
    if not settings.DIRECT_OBJECT_DELIVERY_ENABLED:
        return None
    if settings.FILE_STORAGE_BACKEND not in settings.S3_STORAGE_BACKENDS:
        return None

    ttl = settings.DOCUMENT_URL_TTL_SECONDS
    if expires_at is not None:
        from django.utils import timezone

        ttl = min(ttl, max(1, int((expires_at - timezone.now()).total_seconds())))

    parameters = {
        "ResponseContentType": content_type,
        "ResponseCacheControl": "private, no-store, no-cache, must-revalidate, max-age=0",
    }
    if filename:
        safe_filename = filename.replace('"', "").replace("\r", "").replace("\n", "")
        parameters["ResponseContentDisposition"] = f'inline; filename="{safe_filename}"'
    try:
        safe_name = _safe_storage_name(name)
    except ValueError:
        return None
    try:
        return storage.url(
            safe_name,
            parameters=parameters,
            expire=ttl,
            http_method="GET",
        )
    except Exception:
        logger.warning("Could not create direct object-delivery URL", exc_info=True)
        return None


def object_delivery_origin(storage, name):
    """Return the origin browsers must allow after a signed-URL redirect."""
    url = signed_object_url(storage, name, content_type="application/octet-stream")
    if not url:
        return None
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def accelerated_object_response(
    storage,
    name,
    *,
    content_type,
    filename=None,
    expires_at=None,
):
    """Return an S3 redirect or Nginx X-Accel response when configured."""
    url = signed_object_url(
        storage,
        name,
        content_type=content_type,
        filename=filename,
        expires_at=expires_at,
    )
    if url:
        response = HttpResponseRedirect(url)
        response["Referrer-Policy"] = "no-referrer"
        return response

    if not settings.PROTECTED_MEDIA_ACCEL_REDIRECT:
        return None
    try:
        storage.path(name)
    except (AttributeError, NotImplementedError, ValueError):
        return None

    response = HttpResponse(content_type=content_type)
    response["X-Accel-Redirect"] = (
        settings.PROTECTED_MEDIA_ACCEL_PREFIX.rstrip("/")
        + "/"
        + quote(_safe_storage_name(name), safe="/")
    )
    if filename:
        safe_filename = filename.replace('"', "").replace("\r", "").replace("\n", "")
        response["Content-Disposition"] = f'inline; filename="{safe_filename}"'
    return response
