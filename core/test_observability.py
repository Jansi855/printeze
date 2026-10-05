import io
import json
import logging
import sys
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.contrib.auth.signals import user_login_failed

from core.observability import JsonLogFormatter, RequestLoggingMiddleware, observed, request_context


@contextmanager
def captured_logs(name="printeze"):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter(environment="test"))
    logger = logging.getLogger(name)
    previous = logger.handlers[:], logger.level, logger.propagate
    logger.handlers, logger.level, logger.propagate = [handler], logging.INFO, False
    try:
        yield stream
    finally:
        logger.handlers, logger.level, logger.propagate = previous


class StructuredLoggingTests(TestCase):
    def test_exceptions_preserve_stack_locations_without_values_or_source_lines(self):
        try:
            raise ValueError("secret-password customer@example.test private-document.docx")
        except ValueError:
            record = logging.LogRecord("printing", logging.ERROR, __file__, 1,
                                       "Upload failed", (), sys.exc_info())
        record.job_uuid = uuid.UUID("aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa")
        record.object_key = "private-document.docx"
        record.password = "secret-password"
        record.request = SimpleNamespace(POST={"otp": "123456"})
        rendered = JsonLogFormatter(environment="test").format(record)
        entry = json.loads(rendered)
        self.assertEqual(entry["job_uuid"], "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa")
        self.assertEqual(entry["exception_type"], "ValueError")
        self.assertTrue(entry["exception_frames"])
        for private in ("secret-password", "customer@example.test", "private-document.docx", "123456"):
            self.assertNotIn(private, rendered)

    def test_request_context_is_correlated_and_sensitive_routes_are_templates(self):
        factory = RequestFactory()
        request = factory.post("/reset/user/private-token/?password=hidden", {"otp": "123456"})
        request.resolver_match = SimpleNamespace(view_name="password_reset_confirm", route="reset/<uidb64>/<token>/")
        with captured_logs() as stream:
            def respond(req):
                logging.getLogger("printeze").info("inside", extra={"event": "inside"})
                return HttpResponse("ok")
            response = RequestLoggingMiddleware(respond)(request)
            logging.getLogger("printeze").info("outside", extra={"event": "outside"})
        entries = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual(entries[0]["request_id"], response["X-Request-ID"])
        self.assertEqual(entries[1]["event"], "http.request.completed")
        self.assertEqual(entries[1]["route"], "password_reset_confirm")
        self.assertEqual(entries[1]["status_code"], 200)
        self.assertNotIn("request_id", entries[2])
        for private in ("private-token", "password=hidden", "123456"):
            self.assertNotIn(private, stream.getvalue())

    def test_only_canonical_uuid_request_ids_are_accepted(self):
        for supplied in ("garbage", "user@example.test", "00000000-0000-4000-8000-000000000001"):
            request = RequestFactory().get("/", HTTP_X_REQUEST_ID=supplied)
            response = RequestLoggingMiddleware(lambda req: HttpResponse())(request)
            parsed = str(uuid.UUID(response["X-Request-ID"]))
            if supplied.startswith("0000"):
                self.assertEqual(parsed, supplied)
            else:
                self.assertNotEqual(parsed, supplied)

    def test_health_success_is_quiet_but_health_failure_is_logged(self):
        for status, expected in ((200, False), (503, True)):
            with captured_logs() as stream:
                RequestLoggingMiddleware(lambda req: HttpResponse(status=status))(RequestFactory().get("/health/"))
            self.assertEqual(bool(stream.getvalue()), expected)

    def test_stream_errors_are_correlated_without_context_leaking_between_yields(self):
        def body():
            yield b"first"
            raise ValueError("private document")
        request = RequestFactory().get("/stream/")
        with captured_logs() as stream:
            response = RequestLoggingMiddleware(lambda req: StreamingHttpResponse(body()))(request)
            iterator = iter(response.streaming_content)
            self.assertEqual(next(iterator), b"first")
            self.assertEqual(request_context.get(), {})
            with self.assertRaises(ValueError):
                next(iterator)
        entry = json.loads(stream.getvalue().splitlines()[-1])
        self.assertEqual(entry["event"], "http.stream.failed")
        self.assertEqual(entry["request_id"], response["X-Request-ID"])
        self.assertNotIn("private document", stream.getvalue())

    def test_operation_reports_failure_and_does_not_swallow_exception(self):
        @observed("conversion")
        def fail(source, filename):
            raise ValueError(filename)
        with captured_logs() as stream:
            with self.assertRaises(ValueError):
                fail(b"document", "private-name.docx")
        entries = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual([entry["event"] for entry in entries], ["conversion.started", "conversion.failed"])
        self.assertGreaterEqual(entries[1]["duration_ms"], 0)
        self.assertNotIn("private-name", stream.getvalue())

    def test_login_failures_do_not_log_credentials(self):
        with captured_logs() as stream:
            user_login_failed.send(sender=__name__, credentials={"username": "private@email.test", "password": "secret"}, request=None)
        entry = json.loads(stream.getvalue())
        self.assertEqual(entry["event"], "auth.login.failed")
        self.assertNotIn("private@email", stream.getvalue())
        self.assertNotIn("secret", stream.getvalue())

    def test_expected_http_exceptions_do_not_inflate_server_error_alerts(self):
        request = RequestFactory().get("/missing/")
        request.request_id = str(uuid.uuid4())
        middleware = RequestLoggingMiddleware(lambda req: HttpResponse())
        with captured_logs() as stream:
            middleware.process_exception(request, Http404("private job"))
            middleware.process_exception(request, RuntimeError("internal failure"))
        entries = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual([entry["level"] for entry in entries], ["WARNING", "ERROR"])
        self.assertNotIn("private job", stream.getvalue())

    @override_settings(ROOT_URLCONF="printezy.urls")
    def test_logging_covers_middleware_rejections_and_returns_request_id(self):
        with override_settings(DEBUG=False, ALLOWED_HOSTS=["allowed.test"]), captured_logs() as stream:
            response = self.client.get("/", HTTP_HOST="invalid.test")
        self.assertEqual(response.status_code, 400)
        self.assertIn("X-Request-ID", response)
        self.assertIn('"status_code":400', stream.getvalue())
