import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
NOMINATIM_URL = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org/reverse")
NOMINATIM_USER_AGENT = os.getenv("NOMINATIM_USER_AGENT", "Printeze/1.0 (https://printeze.in)")
GEOCODING_CACHE_DIR = Path(os.getenv("GEOCODING_CACHE_DIR", str(BASE_DIR / ".geocoding-cache")))


def env_bool(name, default=False):
    """Parse common environment boolean spellings without treating 'False' as true."""
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be one of: true, false, 1, 0, yes, no, on, off.")


def env_int(name, default, *, minimum=0):
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be an integer.") from exc
    if parsed < minimum:
        raise ImproperlyConfigured(f"{name} must be at least {minimum}.")
    return parsed


def env_list(name, default=""):
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


def database_config(database_url=""):
    url = database_url.strip() or f"sqlite:///{BASE_DIR / 'db.sqlite3'}"
    config = dj_database_url.parse(url, conn_max_age=600, conn_health_checks=True)
    if config["ENGINE"] == "django.db.backends.postgresql":
        # Transaction poolers can switch PostgreSQL sessions between cursor
        # creation and fetching, including during stale-job cleanup.
        config["DISABLE_SERVER_SIDE_CURSORS"] = True
    return config


S3_STORAGE_BACKENDS = {"storages.backends.s3.S3Storage", "storages.backends.s3boto3.S3Boto3Storage"}


def default_storage_config(backend):
    config = {"BACKEND": backend}
    if backend not in S3_STORAGE_BACKENDS:
        return config
    required = {
        "AWS_ACCESS_KEY_ID": os.getenv("AWS_ACCESS_KEY_ID", "").strip(),
        "AWS_SECRET_ACCESS_KEY": os.getenv("AWS_SECRET_ACCESS_KEY", "").strip(),
        "AWS_STORAGE_BUCKET_NAME": os.getenv("AWS_STORAGE_BUCKET_NAME", "").strip(),
        "AWS_S3_ENDPOINT_URL": os.getenv("AWS_S3_ENDPOINT_URL", "").strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise ImproperlyConfigured("Private S3 storage requires: " + ", ".join(missing))
    config["OPTIONS"] = {
        "access_key": required["AWS_ACCESS_KEY_ID"],
        "secret_key": required["AWS_SECRET_ACCESS_KEY"],
        "bucket_name": required["AWS_STORAGE_BUCKET_NAME"],
        "endpoint_url": required["AWS_S3_ENDPOINT_URL"],
        "region_name": os.getenv("AWS_S3_REGION_NAME", "auto").strip() or "auto",
        "addressing_style": os.getenv("AWS_S3_ADDRESSING_STYLE", "path").strip() or "path",
        "default_acl": None,
        "querystring_auth": True,
        "file_overwrite": False,
        "max_memory_size": 1024 * 1024,
    }
    return config


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
CSRF_FAILURE_VIEW = "core.views.csrf_failure"

if not DEBUG and SECRET_KEY in {"", "change-me-in-production", "dev-only-insecure-key-change-me"}:
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be set to a strong non-placeholder value when DJANGO_DEBUG=False."
    )

INSTALLED_APPS = [
    "core.admin_config.PlatformAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core",
    "printing",
    "accounts",
    "staff_dashboard",
    "business",
    "analytics",
]

MIDDLEWARE = [
    "core.observability.RequestLoggingMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "analytics.middleware.AnalyticsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "printezy.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "core.context_processors.public_site",
        "analytics.context_processors.analytics_page",
    ]},
}]
WSGI_APPLICATION = "printezy.wsgi.application"
ASGI_APPLICATION = "printezy.asgi.application"

DATABASES = {"default": database_config(os.getenv("DATABASE_URL", ""))}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
# Local Gunicorn should serve source assets without requiring a collectstatic
# build. Production keeps WhiteNoise restricted to STATIC_ROOT.
WHITENOISE_USE_FINDERS = DEBUG
WHITENOISE_AUTOREFRESH = DEBUG
FILE_STORAGE_BACKEND = os.getenv(
    "FILE_STORAGE_BACKEND", "django.core.files.storage.FileSystemStorage"
).strip()
AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "").strip()
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "").strip()
AWS_STORAGE_BUCKET_NAME = os.getenv("AWS_STORAGE_BUCKET_NAME", "").strip()
AWS_S3_ENDPOINT_URL = os.getenv("AWS_S3_ENDPOINT_URL", "").strip()
AWS_S3_REGION_NAME = os.getenv("AWS_S3_REGION_NAME", "auto").strip() or "auto"
AWS_S3_ADDRESSING_STYLE = os.getenv("AWS_S3_ADDRESSING_STYLE", "path").strip() or "path"
STORAGES = {
    "default": default_storage_config(FILE_STORAGE_BACKEND),
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
MEDIA_ROOT = BASE_DIR / "media"
# Original documents are intentionally not mapped to a public URL.
MEDIA_URL = None
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "staff_dashboard:dashboard"
LOGOUT_REDIRECT_URL = "home"
MAX_UPLOAD_SIZE_MB = env_int("MAX_UPLOAD_SIZE_MB", 200, minimum=1)
MAX_UPLOAD_FILES = env_int("MAX_UPLOAD_FILES", 10, minimum=1)
OFFICE_CONVERSION_TIMEOUT_SECONDS = env_int("OFFICE_CONVERSION_TIMEOUT_SECONDS", 60, minimum=1)
PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS = env_int("PRINT_BATCH_PROCESSING_TIMEOUT_SECONDS", 90, minimum=1)
RESUMABLE_UPLOADS_ENABLED = env_bool("RESUMABLE_UPLOADS_ENABLED", False)
PRINT_PROCESSING_ROOT = Path(os.getenv("PRINT_PROCESSING_ROOT", str(BASE_DIR / "tmp" / "processing")))
PRINT_PROCESSING_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
MAX_DOCUMENT_PROCESSING_CONCURRENCY = env_int("MAX_DOCUMENT_PROCESSING_CONCURRENCY", 1, minimum=1)
MAX_OFFICE_CONVERSION_CONCURRENCY = env_int("MAX_OFFICE_CONVERSION_CONCURRENCY", 1, minimum=1)
MIN_PROCESSING_FREE_MEMORY_MB = env_int("MIN_PROCESSING_FREE_MEMORY_MB", 192, minimum=0)
MIN_PROCESSING_FREE_DISK_MB = env_int("MIN_PROCESSING_FREE_DISK_MB", 256, minimum=0)
PROCESSING_WORKSPACE_TTL_SECONDS = env_int("PROCESSING_WORKSPACE_TTL_SECONDS", 3600, minimum=120)
MAX_PDF_RASTER_PIXELS = env_int("MAX_PDF_RASTER_PIXELS", 8_000_000, minimum=1)
MAX_IMAGE_PIXELS = env_int("MAX_IMAGE_PIXELS", 20_000_000, minimum=1)
MAX_PDF_PAGES = env_int("MAX_PDF_PAGES", 500, minimum=1)
# Keep request bodies off RAM-backed /tmp, including uploads below Django's
# usual in-memory threshold. This directory must live on a disk filesystem.
FILE_UPLOAD_TEMP_DIR = str(PRINT_PROCESSING_ROOT)
FILE_UPLOAD_MAX_MEMORY_SIZE = 0
FILE_UPLOAD_HANDLERS = ["printing.upload_handlers.LeasedTemporaryFileUploadHandler"]
PRINT_JOB_EXPIRY_MINUTES = env_int("PRINT_JOB_EXPIRY_MINUTES", 60, minimum=1)
DIRECT_OBJECT_DELIVERY_ENABLED = env_bool("DIRECT_OBJECT_DELIVERY_ENABLED", True)
DOCUMENT_URL_TTL_SECONDS = env_int("DOCUMENT_URL_TTL_SECONDS", 300, minimum=30)
PROTECTED_MEDIA_ACCEL_REDIRECT = env_bool("PROTECTED_MEDIA_ACCEL_REDIRECT", False)
PROTECTED_MEDIA_ACCEL_PREFIX = "/_protected-media"
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", False)
SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", False)
CSRF_COOKIE_SECURE = env_bool("CSRF_COOKIE_SECURE", False)
# The deployment proxy sets this header after terminating HTTPS. Django trusts only
# this exact header/value pair when determining whether a request is secure.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 0, minimum=0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", False)
SECURE_HSTS_PRELOAD = env_bool("SECURE_HSTS_PRELOAD", False)
SESSION_COOKIE_HTTPONLY = True
X_FRAME_OPTIONS = "DENY"
FILE_UPLOAD_PERMISSIONS = 0o600
DATA_UPLOAD_MAX_MEMORY_SIZE = (MAX_UPLOAD_SIZE_MB + 1) * 1024 * 1024
AUTHENTICATION_BACKENDS = ["accounts.backends.EmailOrUsernameBackend"]
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = env_int("EMAIL_PORT", 25, minimum=1)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Printeze <noreply@printeze.in>")
if EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend" and not EMAIL_HOST.strip():
    raise ImproperlyConfigured("EMAIL_HOST is required when the SMTP email backend is selected.")
SESSION_COOKIE_SAMESITE = "Lax"
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24
SITE_URL = os.getenv("SITE_URL", "https://printeze.in").rstrip("/")
SUPPORT_EMAIL = os.getenv("SUPPORT_EMAIL", "").strip()
LEGAL_EFFECTIVE_DATE = os.getenv("LEGAL_EFFECTIVE_DATE", "September 20, 2026").strip()
GOVERNING_LAW = os.getenv("GOVERNING_LAW", "").strip()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "console": {
            "()": "core.observability.JsonLogFormatter",
            "environment": os.getenv("LOG_ENVIRONMENT", "development" if DEBUG else "production"),
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "console",
        },
    },
    "loggers": {
        "printeze": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "core": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "accounts": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
        "business": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "printing": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
}

# Analytics is opt-in until migrations and maintenance are installed.
ANALYTICS_ENABLED = env_bool("ANALYTICS_ENABLED", False)
ANALYTICS_BUDGET_BYTES = min(500_000_000, env_int("ANALYTICS_BUDGET_BYTES", 500_000_000, minimum=1))
ANALYTICS_GAP_FILE = BASE_DIR / "tmp" / "analytics-gap"
