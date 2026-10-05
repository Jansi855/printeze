import os
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase
from django.urls import reverse

from printezy.settings import database_config, default_storage_config, env_bool, env_int, env_list


class DeploymentConfigurationTests(SimpleTestCase):
    def test_health_check_is_anonymous_and_contains_no_configuration(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertNotIn("secret", response.content.decode().lower())
        self.assertNotIn("database", response.content.decode().lower())

    def test_blank_database_url_uses_local_sqlite(self):
        config = database_config("")
        self.assertEqual(config["ENGINE"], "django.db.backends.sqlite3")
        self.assertEqual(config["NAME"], str(settings.BASE_DIR / "db.sqlite3"))

    def test_database_url_builds_postgresql_configuration_without_connecting(self):
        config = database_config("postgresql://demo:password@db.example.test:5432/printezy")
        self.assertEqual(config["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(config["HOST"], "db.example.test")
        self.assertEqual(config["PORT"], 5432)
        self.assertEqual(config["NAME"], "printezy")

    def test_postgresql_connections_disable_cursors_incompatible_with_transaction_pooling(self):
        for host in ("db.example.test", "db-pooler.example.test"):
            with self.subTest(host=host):
                config = database_config(f"postgresql://demo:password@{host}/printezy")
                self.assertTrue(config.get("DISABLE_SERVER_SIDE_CURSORS", False))

    def test_sqlite_configuration_keeps_default_cursor_setting(self):
        self.assertFalse(database_config("").get("DISABLE_SERVER_SIDE_CURSORS", False))

    def test_boolean_list_and_integer_parsing(self):
        with patch.dict(os.environ, {"BOOL_VALUE": "False", "LIST_VALUE": " one, two ", "INT_VALUE": "20"}):
            self.assertFalse(env_bool("BOOL_VALUE", True))
            self.assertEqual(env_list("LIST_VALUE"), ["one", "two"])
            self.assertEqual(env_int("INT_VALUE", 1, minimum=1), 20)

    def test_invalid_environment_values_fail_clearly(self):
        with patch.dict(os.environ, {"BOOL_VALUE": "perhaps", "INT_VALUE": "many"}):
            with self.assertRaises(ImproperlyConfigured):
                env_bool("BOOL_VALUE")
            with self.assertRaises(ImproperlyConfigured):
                env_int("INT_VALUE", 1)

    def test_s3_storage_requires_credentials_and_stays_private(self):
        backend = "storages.backends.s3.S3Storage"
        names = {
            "AWS_ACCESS_KEY_ID": "",
            "AWS_SECRET_ACCESS_KEY": "",
            "AWS_STORAGE_BUCKET_NAME": "",
            "AWS_S3_ENDPOINT_URL": "",
        }
        with patch.dict(os.environ, names):
            with self.assertRaises(ImproperlyConfigured):
                default_storage_config(backend)

        names.update({
            "AWS_ACCESS_KEY_ID": "example-access",
            "AWS_SECRET_ACCESS_KEY": "example-secret",
            "AWS_STORAGE_BUCKET_NAME": "private-documents",
            "AWS_S3_ENDPOINT_URL": "https://storage.example.test",
        })
        with patch.dict(os.environ, names):
            config = default_storage_config(backend)
        self.assertIsNone(config["OPTIONS"]["default_acl"])
        self.assertTrue(config["OPTIONS"]["querystring_auth"])
        self.assertFalse(config["OPTIONS"]["file_overwrite"])

    def test_production_exception_logging_uses_console_without_debug(self):
        request_logger = settings.LOGGING["loggers"]["django.request"]
        self.assertEqual(request_logger["level"], "ERROR")
        self.assertEqual(request_logger["handlers"], ["console"])
        self.assertFalse(request_logger["propagate"])
        import json
        import logging
        from core.observability import JsonLogFormatter
        entry = json.loads(JsonLogFormatter().format(logging.LogRecord(
            "printing", logging.ERROR, __file__, 1, "Upload failed", (), None,
        )))
        self.assertEqual(entry["level"], "ERROR")
        self.assertEqual(entry["logger"], "printing")
        self.assertEqual(entry["message"], "Upload failed")

    def test_local_gunicorn_can_serve_source_static_assets(self):
        configured_debug = env_bool("DJANGO_DEBUG", True)
        self.assertEqual(settings.WHITENOISE_USE_FINDERS, configured_debug)
        self.assertEqual(settings.WHITENOISE_AUTOREFRESH, configured_debug)

    def test_deployment_manages_upload_limits_and_413_recovery(self):
        nginx_config = (settings.BASE_DIR / "deploy/nginx/printezy.conf").read_text()
        self.assertIn("client_max_body_size 256M;", nginx_config)
        self.assertIn("error_page 413 = @upload_too_large;", nginx_config)
        self.assertIn("return 303 https://$host$uri?upload_error=too_large;", nginx_config)
        deploy_script = (settings.BASE_DIR / "scripts/deploy.sh").read_text()
        self.assertIn('sudo install -m 0644 "$NGINX_CONFIG_SOURCE" "$NGINX_CONFIG_TARGET"', deploy_script)
        self.assertIn("sudo nginx -s reload", deploy_script)
