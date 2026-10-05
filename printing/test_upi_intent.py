from datetime import timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from business.forms import AccountForm
from business.models import BusinessProfile
from .models import PrintJob, Shop


class UpiIntentTests(TestCase):
    def setUp(self):
        self.shop = Shop.objects.create(name="Print shop", slug="upi-shop", upi_id="shop@bank")
        self.job = PrintJob.objects.create(
            shop=self.shop, request_code="4821", customer_name="Ravi",
            original_filename="file.pdf", file_type="pdf", file_size=10,
            expires_at=timezone.now() + timedelta(hours=1), estimated_price=Decimal("5.00"),
        )
        self.url = reverse("printing:otp", args=[self.job.uuid])

    def payment_params(self):
        return parse_qs(urlsplit(self.client.get(self.url).context["upi_url"]).query)

    def test_each_payment_link_has_a_unique_reference_and_no_guessed_merchant_code(self):
        first, second = self.payment_params(), self.payment_params()
        self.assertRegex(first["tr"][0], r"^[a-f0-9]{32}$")
        self.assertNotEqual(first["tr"], second["tr"])
        self.assertNotIn("mc", first)
        self.assertEqual(first["am"], ["5.00"])

    def test_payment_link_uses_the_saved_merchant_code(self):
        self.shop.upi_merchant_code = "1234"
        self.shop.save(update_fields=["upi_merchant_code"])
        self.assertEqual(self.payment_params()["mc"], ["1234"])

    def test_account_form_accepts_only_blank_or_four_ascii_digits_for_merchant_code(self):
        for code in ("", "1234", " 1234 "):
            form = AccountForm(data={"full_name": "Owner", "upi_merchant_code": code})
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.cleaned_data["upi_merchant_code"], code.strip())
        for code in ("123", "12345", "12ab", "१२३४"):
            form = AccountForm(data={"full_name": "Owner", "upi_merchant_code": code})
            self.assertFalse(form.is_valid())
            self.assertIn("upi_merchant_code", form.errors)

    def test_owner_can_save_and_reload_merchant_code(self):
        owner = get_user_model().objects.create_user("upi-owner")
        BusinessProfile.objects.create(user=owner, phone="9876543210", terms_accepted_at=timezone.now())
        self.shop.owner = owner
        self.shop.save(update_fields=["owner"])
        self.client.force_login(owner)
        account_url = reverse("business:account")
        response = self.client.post(account_url, {
            "action": "profile", "full_name": "Owner", "upi_id": "shop@bank",
            "upi_merchant_code": "1234",
        })
        self.assertRedirects(response, account_url)
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.upi_merchant_code, "1234")
        account = self.client.get(account_url)
        self.assertEqual(account.context["form"].initial["upi_merchant_code"], "1234")
