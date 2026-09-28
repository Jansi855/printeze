from django.contrib.auth import authenticate, get_user_model
from django.db import connection
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from printing.models import Shop
from .models import AuditLog, BusinessProfile


class OwnerAccountSecurityTests(TestCase):
    old_password = "Correct-Horse-Battery-72!"
    new_password = "Much-Better-Password-84!"

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            "account-owner", email="account@example.com", password=cls.old_password
        )
        cls.profile = BusinessProfile.objects.create(
            user=cls.owner,
            phone="9876543210",
            terms_accepted_at=timezone.now(),
        )
        cls.shop = Shop.objects.create(
            owner=cls.owner, name="Account Shop", slug="account-shop"
        )
        cls.other = User.objects.create_user("other-owner", password=cls.old_password)
        BusinessProfile.objects.create(
            user=cls.other,
            phone="+919999999999",
            mobile_number="+919999999999",
            terms_accepted_at=timezone.now(),
        )

    def setUp(self):
        self.client.force_login(self.owner)
        self.url = reverse("business:account")

    def password_post(self, **changes):
        data = {
            "action": "password",
            "current_password": self.old_password,
            "new_password1": self.new_password,
            "new_password2": self.new_password,
        }
        data.update(changes)
        return self.client.post(self.url, data)

    def test_authenticated_owner_changes_password_and_session_stays_active(self):
        response = self.password_post()
        self.assertRedirects(response, self.url)
        self.owner.refresh_from_db()
        self.assertFalse(self.owner.check_password(self.old_password))
        self.assertTrue(self.owner.check_password(self.new_password))
        self.assertEqual(self.client.session["_auth_user_id"], str(self.owner.pk))
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertIsNone(authenticate(username=self.owner.username, password=self.old_password))
        self.assertEqual(authenticate(username=self.owner.email, password=self.new_password), self.owner)
        self.assertTrue(
            AuditLog.objects.filter(action="ACCOUNT_PASSWORD_CHANGED", actor=self.owner).exists()
        )
        self.assertEqual(
            AuditLog.objects.get(action="ACCOUNT_PASSWORD_CHANGED", actor=self.owner).metadata,
            {},
        )

    def test_incorrect_current_mismatch_weak_and_reused_passwords_are_rejected(self):
        cases = (
            ({"current_password": "incorrect"}, "Your current password is incorrect."),
            ({"new_password2": "Different-Password-93!"}, "The new passwords do not match."),
            ({"new_password1": "123", "new_password2": "123"}, "This password is too short."),
            ({"new_password1": self.old_password, "new_password2": self.old_password}, "Choose a password different"),
        )
        for changes, error in cases:
            with self.subTest(error=error):
                response = self.password_post(**changes)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, error)
                self.assertNotContains(response, self.old_password)
                self.assertNotContains(response, self.new_password)
                self.owner.refresh_from_db()
                self.assertTrue(self.owner.check_password(self.old_password))
                self.assertEqual(self.client.session["_auth_user_id"], str(self.owner.pk))

    def test_mobile_number_is_normalized_and_can_be_added_later(self):
        response = self.client.post(
            self.url,
            {"action": "profile", "full_name": "Updated Owner", "mobile_number": "91 98765 43210"},
        )
        self.assertRedirects(response, self.url)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.mobile_number, "+919876543210")
        self.assertEqual(self.profile.phone, "+919876543210")
        self.client.logout()
        self.assertRedirects(
            self.client.post(reverse("login"), {"username": "9876543210", "password": self.old_password}),
            reverse("business:dashboard"),
        )

    def test_duplicate_mobile_number_is_rejected(self):
        response = self.client.post(
            self.url,
            {"action": "profile", "full_name": "Owner", "mobile_number": "99999 99999"},
        )
        self.assertContains(response, "This mobile number is already associated with another account.")
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.mobile_number)

    def test_duplicate_mobile_is_rejected_during_registration(self):
        self.client.logout()
        response = self.client.post(
            reverse("register"),
            {
                "full_name": "Duplicate Owner",
                "email": "duplicate@example.com",
                "phone": "91 99999 99999",
                "password1": self.new_password,
                "password2": self.new_password,
                "accept_terms": "on",
            },
        )
        self.assertContains(response, "This mobile number is already associated with another account.")
        self.assertFalse(get_user_model().objects.filter(email="duplicate@example.com").exists())

    def test_mobile_backfill_skips_ambiguous_legacy_numbers(self):
        from importlib import import_module
        from django.apps import apps
        from types import SimpleNamespace

        first = get_user_model().objects.create_user("legacy-one")
        second = get_user_model().objects.create_user("legacy-two")
        unique = get_user_model().objects.create_user("legacy-unique")
        profiles = [
            BusinessProfile.objects.create(user=first, phone="98765 00000", terms_accepted_at=timezone.now()),
            BusinessProfile.objects.create(user=second, phone="+91 9876500000", terms_accepted_at=timezone.now()),
            BusinessProfile.objects.create(user=unique, phone="9123456789", terms_accepted_at=timezone.now()),
        ]
        migration = import_module("business.migrations.0005_businessprofile_mobile_number")
        migration.backfill_unique_mobile_numbers(apps, SimpleNamespace(connection=connection))
        for profile in profiles:
            profile.refresh_from_db()
        self.assertIsNone(profiles[0].mobile_number)
        self.assertIsNone(profiles[1].mobile_number)
        self.assertEqual(profiles[2].mobile_number, "+919123456789")

    def test_account_security_forms_have_csrf_and_password_autocomplete(self):
        response = self.client.get(self.url)
        self.assertContains(response, "SECURITY")
        self.assertContains(response, "Change password")
        self.assertContains(response, 'autocomplete="current-password"')
        self.assertContains(response, 'autocomplete="new-password"', count=2)
        account_forms = response.content.decode().split('class="account-settings-grid">', 1)[1]
        self.assertEqual(account_forms.count('name="csrfmiddlewaretoken"'), 2)
