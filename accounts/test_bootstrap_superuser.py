import os
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase


class BootstrapSuperuserCommandTests(TestCase):
    credentials = {
        "CREATE_SUPERUSER": "True",
        "DJANGO_SUPERUSER_USERNAME": "production-admin",
        "DJANGO_SUPERUSER_EMAIL": "admin@example.test",
        "DJANGO_SUPERUSER_PASSWORD": "Strong-Test-Password-91!",
    }

    def run_enabled_command(self, *, stdout=None):
        with patch.dict(os.environ, self.credentials, clear=False):
            call_command("bootstrap_superuser", stdout=stdout or StringIO())

    def created_user(self):
        self.run_enabled_command()
        return get_user_model().objects.get(username=self.credentials["DJANGO_SUPERUSER_USERNAME"])

    def test_switch_disabled_exits_without_creating_user(self):
        disabled = dict(self.credentials, CREATE_SUPERUSER="False")
        output = StringIO()
        with patch.dict(os.environ, disabled, clear=False):
            call_command("bootstrap_superuser", stdout=output)
        self.assertFalse(get_user_model().objects.exists())
        self.assertIn("disabled", output.getvalue().lower())

    def test_successful_creation(self):
        output = StringIO()
        self.run_enabled_command(stdout=output)
        user = get_user_model().objects.get(username="production-admin")
        self.assertEqual(user.email, "admin@example.test")
        self.assertIn("created successfully", output.getvalue().lower())

    def test_existing_superuser_exits_successfully_without_resetting_password(self):
        user = get_user_model().objects.create_superuser(
            username="production-admin",
            email="admin@example.test",
            password="Original-Password-57!",
        )
        output = StringIO()
        self.run_enabled_command(stdout=output)
        user.refresh_from_db()
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertTrue(user.check_password("Original-Password-57!"))
        self.assertIn("already exists", output.getvalue().lower())

    def test_missing_credentials_raise_clear_configuration_error(self):
        incomplete = {
            "CREATE_SUPERUSER": "True",
            "DJANGO_SUPERUSER_USERNAME": "production-admin",
            "DJANGO_SUPERUSER_EMAIL": "",
            "DJANGO_SUPERUSER_PASSWORD": "",
        }
        with patch.dict(os.environ, incomplete, clear=False):
            with self.assertRaisesMessage(CommandError, "required environment variables are missing"):
                call_command("bootstrap_superuser", stdout=StringIO())
        self.assertFalse(get_user_model().objects.exists())

    def test_created_user_is_superuser(self):
        self.assertTrue(self.created_user().is_superuser)

    def test_created_user_is_staff(self):
        self.assertTrue(self.created_user().is_staff)

    def test_password_is_hashed_and_check_password_succeeds(self):
        user = self.created_user()
        plaintext = self.credentials["DJANGO_SUPERUSER_PASSWORD"]
        self.assertNotEqual(user.password, plaintext)
        self.assertTrue(user.check_password(plaintext))
