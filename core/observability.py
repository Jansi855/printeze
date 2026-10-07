"""JSON logs with bounded fields and no request bodies or exception values."""
import functools
import inspect
import json
import logging
import math
import re
import time
import traceback
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from django.core.exceptions import BadRequest, PermissionDenied, SuspiciousOperation
from django.http import Http404


request_context = ContextVar("printeze_log_context", default={})
logger = logging.getLogger("printeze")
UUID_FIELDS = {"request_id", "job_uuid", "upload_uuid", "upload_batch", "shop_uuid", "attempt_uuid"}
NUMBER_FIELDS = {
    "shop_id", "user_id", "status_code", "duration_ms", "file_count", "bytes",
    "page", "expired", "deletion_failed", "aborted", "cleaned", "removed",
    "upload_failed", "orphaned", "orphan_failed", "available_memory_mb", "free_disk_mb",
}
TEXT_FIELDS = {"event", "route", "method", "reason", "operation", "file_type", "status", "mode"}


def _safe_fields(values):
    result = {}
    for key, value in values.items():
        if key in UUID_FIELDS:
            try:
                result[key] = str(uuid.UUID(str(value)))
            except (ValueError, TypeError, AttributeError):
                pass
        elif key in NUMBER_FIELDS and isinstance(value, (int, float)) and not isinstance(value, bool):
            if math.isfinite(value):
                result[key] = round(value, 3) if isinstance(value, float) else value
        elif key in TEXT_FIELDS and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:/<>-]{1,160}", value):
            result[key] = value
    return result


class JsonLogFormatter(logging.Formatter):
    def __init__(self, environment="development"):
        super().__init__()
        self.environment = environment

    def format(self, record):
        # Only the static message template is retained; interpolation arguments
        # often contain URLs, customer filenames, email addresses or SQL values.
        own_logger = record.name.split(".")[0] in {"printing", "business", "accounts", "core", "printeze"}
        message = str(record.msg)[:512] if own_logger else "Framework or server log entry"
        message = re.sub(r"(?i)(password|token|secret|authorization|api_key)\s*[:=]\s*\S+", r"\1=[redacted]", message)
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "service": "printeze", "environment": self.environment,
            "level": record.levelname, "logger": record.name,
            "message": message, "module": record.module, "function": record.funcName,
            "process": record.process,
        }
        entry.update(_safe_fields(request_context.get()))
        entry.update(_safe_fields(record.__dict__))
        entry.setdefault("event", re.sub(r"[^a-z0-9]+", ".", message.lower()).strip(".")[:100] or "log")
        if record.exc_info and record.exc_info[0]:
            entry["exception_type"] = record.exc_info[0].__name__
            # Frame locations diagnose failures without leaking exception text,
            # source lines, locals, chained SQL errors or storage object names.
            entry["exception_frames"] = [
                {"file": Path(frame.filename).name, "line": frame.lineno, "function": frame.name}
                for frame in traceback.extract_tb(record.exc_info[2], limit=25)
            ]
        return json.dumps(entry, ensure_ascii=True, separators=(",", ":"))


def _request_fields(request):
    match = getattr(request, "resolver_match", None)
    route = getattr(match, "view_name", None) or "unmatched"
    fields = {"request_id": request.request_id, "method": request.method, "route": route}
    if match:
        kwargs = getattr(match, "kwargs", {})
        fields.update({key: kwargs[key] for key in ("job_uuid", "upload_uuid") if key in kwargs})
    return _safe_fields(fields)


class RequestLoggingMiddleware:
    """Outermost middleware logs even CSRF, host and throttle rejections."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        supplied = request.META.get("HTTP_X_REQUEST_ID", "")
        try:
            request_id = str(uuid.UUID(supplied))
            if request_id != supplied:
                raise ValueError("Noncanonical request ID")
        except (ValueError, TypeError, AttributeError):
            request_id = str(uuid.uuid4())
        request.request_id = request_id
        token = request_context.set(_request_fields(request))
        started = time.monotonic()
        try:
            response = self.get_response(request)
            context = _request_fields(request)
            response["X-Request-ID"] = request_id
            if request.path != "/health/" or response.status_code >= 400:
                level = logging.ERROR if response.status_code >= 500 else logging.WARNING if response.status_code >= 400 else logging.INFO
                logger.log(level, "Request completed", extra={
                    **context, "event": "http.request.completed", "status_code": response.status_code,
                    "duration_ms": (time.monotonic() - started) * 1000,
                })
            if response.streaming:
                original = response.streaming_content
                if response.is_async:
                    response.streaming_content = self._async_stream(original, context)
                else:
                    response.streaming_content = self._stream(original, context)
            return response
        except Exception:
            logger.exception("Request failed", extra={**_request_fields(request), "event": "http.request.failed"})
            raise
        finally:
            request_context.reset(token)

    def process_view(self, request, view_func, view_args, view_kwargs):
        request_context.set(_request_fields(request))

    def process_exception(self, request, exception):
        expected = isinstance(exception, (Http404, PermissionDenied, BadRequest, SuspiciousOperation))
        logger.log(logging.WARNING if expected else logging.ERROR, "Request exception",
                   exc_info=(type(exception), exception, exception.__traceback__),
                   extra={**_request_fields(request), "event": "http.request.exception"})

    @staticmethod
    def _stream(original, context):
        iterator = iter(original)
        while True:
            token = request_context.set(context)
            try:
                chunk = next(iterator)
            except StopIteration:
                return
            except Exception:
                logger.exception("Streaming response failed", extra={"event": "http.stream.failed"})
                raise
            finally:
                request_context.reset(token)
            yield chunk

    @staticmethod
    async def _async_stream(original, context):
        iterator = aiter(original)
        while True:
            token = request_context.set(context)
            try:
                chunk = await anext(iterator)
            except StopAsyncIteration:
                return
            except Exception:
                logger.exception("Streaming response failed", extra={"event": "http.stream.failed"})
                raise
            finally:
                request_context.reset(token)
            yield chunk


def observed(event):
    """Log operation boundaries; preserve return values and exceptions exactly."""
    def decorate(function):
        signature = inspect.signature(function)

        @functools.wraps(function)
        def call(*args, **kwargs):
            arguments = signature.bind(*args, **kwargs).arguments
            fields = {}
            for name, field in (("job", "job_uuid"), ("upload", "upload_uuid"), ("shop", "shop_uuid")):
                obj = arguments.get(name)
                if obj is not None:
                    fields[field] = getattr(obj, "uuid", None)
            size = getattr(arguments.get("source"), "size", None)
            if isinstance(size, int):
                fields["bytes"] = size
            fields = _safe_fields(fields)
            started = time.monotonic()
            logger.info("Operation started", extra={**fields, "event": event + ".started"})
            try:
                result = function(*args, **kwargs)
            except Exception as exc:
                expected = type(exc).__name__ in {
                    "ProcessingBusy", "IncompleteUpload", "ShopUnavailable", "ShopNoLongerAccepting",
                    "SubmissionInProgress", "ValidationError", "PermissionDenied",
                }
                logger.log(logging.WARNING if expected else logging.ERROR, "Operation failed", exc_info=True,
                           extra={**fields, "event": event + ".failed", "reason": type(exc).__name__,
                                  "duration_ms": (time.monotonic() - started) * 1000})
                raise
            if isinstance(result, list):
                fields["file_count"] = len(result)
                if result:
                    fields["job_uuid"] = getattr(result[0], "uuid", None)
            elif isinstance(result, dict) and "id" in result:
                fields["upload_uuid"] = result["id"]
            fields = _safe_fields(fields)
            logger.info("Operation completed", extra={**fields, "event": event + ".completed",
                         "duration_ms": (time.monotonic() - started) * 1000})
            return result
        return call
    return decorate
