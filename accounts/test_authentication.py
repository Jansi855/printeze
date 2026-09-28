from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from business.models import BusinessProfile
from printing.models import Shop


class LoginIdentifierTests(TestCase):
    password = "Correct-Horse-Battery-72!"

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(
            "printowner", email="owner@example.com", password=cls.password
        )
        BusinessProfile.objects.create(
            user=cls.owner,
            phone="+919876543210",
            mobile_number="+919876543210",
            terms_accepted_at=timezone.now(),
        )
        Shop.objects.create(owner=cls.owner, name="Login Shop", slug="login-shop")

    def login(self, identifier, password=None):
        return self.client.post(
            reverse("login"),
            {"username": identifier, "password": password or self.password},
        )

    def test_username_email_and_normalized_mobile_formats_login(self):
        for identifier in (
            "printowner",
            "owner@example.com",
            "9876543210",
            "+919876543210",
            "91 9876543210",
            "98765 43210",
        ):
            with self.subTest(identifier=identifier):
                self.client.logout()
                self.assertRedirects(self.login(identifier), reverse("business:dashboard"))
                self.assertEqual(self.client.session["_auth_user_id"], str(self.owner.pk))

    def test_wrong_password_and_unknown_mobile_use_generic_error(self):
        for identifier, password in (
            ("9876543210", "wrong-password"),
            ("9999999999", self.password),
        ):
            with self.subTest(identifier=identifier):
                response = self.login(identifier, password)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Invalid login credentials.")
                self.assertNotIn("_auth_user_id", self.client.session)

    def test_inactive_account_is_rejected_generically(self):
        self.owner.is_active = False
        self.owner.save(update_fields=["is_active"])
        response = self.login("9876543210")
        self.assertContains(response, "Invalid login credentials.")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_existing_user_without_profile_or_mobile_still_logs_in(self):
        user = get_user_model().objects.create_user(
            "legacy-owner", email="legacy@example.com", password=self.password
        )
        for identifier in ("legacy-owner", "legacy@example.com"):
            with self.subTest(identifier=identifier):
                self.client.logout()
                response = self.login(identifier)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_login_form_exposes_one_identifier_field(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, "Email, username or mobile number")
        self.assertContains(response, 'autocomplete="username"')
        self.assertContains(response, 'autocomplete="current-password"')
