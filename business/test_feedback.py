from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from printing.models import Shop, StaffProfile
from .feedback_forms import PrintShopFeedbackForm
from .feedback_models import PrintShopFeedback
from .models import ShopMembership


class PrintShopFeedbackTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user("feedback-owner", password="Feedback-test-72!")
        cls.other = get_user_model().objects.create_user("other-owner")
        cls.shop = Shop.objects.create(owner=cls.owner, name="Feedback Shop", slug="feedback-shop")
        cls.other_shop = Shop.objects.create(owner=cls.other, name="Other Shop", slug="other-feedback-shop")

    def setUp(self):
        self.client.force_login(self.owner)
        self.url = reverse("business:feedback")
        self.data = {
            "rating": "4", "features_used": ["qr_scanning", "dashboard"],
            "worked_well": "Quick uploads", "improvements": "More paper sizes",
            "had_issue": "yes", "issue_description": "A request took a while to appear.",
        }

    def test_valid_submission_persists_fields_and_redirects_to_success(self):
        response = self.client.post(self.url, self.data)
        self.assertRedirects(response, reverse("business:feedback_success"))
        feedback = PrintShopFeedback.objects.get()
        self.assertEqual(feedback.shop, self.shop)
        self.assertEqual(feedback.submitted_by, self.owner)
        self.assertEqual(feedback.rating, 4)
        self.assertEqual(feedback.features_used, ["qr_scanning", "dashboard"])
        self.assertEqual(feedback.worked_well, self.data["worked_well"])
        self.assertEqual(feedback.improvements, self.data["improvements"])
        self.assertTrue(feedback.had_issue)
        self.assertEqual(feedback.issue_description, self.data["issue_description"])
        self.assertIsNotNone(feedback.created_at)
        self.assertIsNotNone(feedback.updated_at)
        for _ in range(2):
            page = self.client.get(response.url)
            self.assertContains(page, "Thanks for your feedback")
            self.assertContains(page, "Your response has been submitted.")
            self.assertContains(page, reverse("business:dashboard"))
        self.assertEqual(PrintShopFeedback.objects.count(), 1)

    def test_posted_and_querystring_identities_cannot_select_another_shop(self):
        data = {**self.data, "shop": self.other_shop.pk, "shop_id": self.other_shop.pk,
                "submitted_by": self.other.pk, "user_id": self.other.pk}
        self.client.post(f"{self.url}?shop={self.other_shop.uuid}", data)
        feedback = PrintShopFeedback.objects.get()
        self.assertEqual(feedback.shop, self.shop)
        self.assertEqual(feedback.submitted_by, self.owner)

    def test_rating_rejects_missing_out_of_range_and_non_integer_values(self):
        for value in ("", "0", "6", "-1", "2.5", "great"):
            with self.subTest(value=value):
                response = self.client.post(self.url, {**self.data, "rating": value})
                self.assertFormError(response.context["form"], "rating", response.context["form"].errors["rating"])
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_all_five_ratings_are_valid(self):
        for rating in range(1, 6):
            with self.subTest(rating=rating):
                form = PrintShopFeedbackForm({**self.data, "rating": str(rating)})
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["rating"], rating)

    def test_yes_requires_non_whitespace_issue_description(self):
        for description in ("", "   \n  "):
            response = self.client.post(self.url, {**self.data, "issue_description": description})
            self.assertFormError(response.context["form"], "issue_description", "Describe the issue you faced.")
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_no_issue_allows_empty_description_and_optional_fields(self):
        response = self.client.post(self.url, {"rating": "5", "had_issue": "no"})
        self.assertEqual(response.status_code, 302)
        feedback = PrintShopFeedback.objects.get()
        self.assertFalse(feedback.had_issue)
        self.assertEqual(feedback.features_used, [])
        self.assertEqual(feedback.issue_description, "")

    def test_no_issue_clears_stale_description(self):
        self.client.post(self.url, {**self.data, "had_issue": "no"})
        self.assertEqual(PrintShopFeedback.objects.get().issue_description, "")

    def test_invalid_feature_and_issue_choices_are_rejected(self):
        for field, value in (("features_used", ["dashboard", "invented"]), ("had_issue", "maybe"), ("had_issue", "")):
            with self.subTest(field=field, value=value):
                response = self.client.post(self.url, {**self.data, field: value})
                self.assertIn(field, response.context["form"].errors)
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_anonymous_requests_require_login(self):
        self.client.logout()
        for method in (self.client.get, self.client.post):
            response = method(self.url)
            self.assertRedirects(response, f"{reverse('login')}?next={self.url}")
        self.assertEqual(self.client.get(reverse("business:feedback_success")).status_code, 302)
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_legacy_staff_and_membership_do_not_authorize_feedback(self):
        user = get_user_model().objects.create_user("legacy-feedback-staff")
        StaffProfile.objects.create(user=user, shop=self.shop)
        ShopMembership.objects.create(user=user, shop=self.shop, role=ShopMembership.Role.OWNER)
        self.client.force_login(user)
        for method in (self.client.get, self.client.post):
            self.assertEqual(method(self.url, self.data).status_code, 404)
        self.assertEqual(self.client.get(reverse("business:feedback_success")).status_code, 404)
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_superuser_cannot_use_dashboard_shop_override_to_submit_feedback(self):
        user = get_user_model().objects.create_superuser("feedback-admin", "admin@example.com", "Feedback-test-72!")
        self.client.force_login(user)
        self.assertEqual(self.client.post(f"{self.url}?shop={self.shop.uuid}", self.data).status_code, 403)
        page = self.client.get(f"{reverse('business:dashboard')}?shop={self.shop.uuid}")
        self.assertRedirects(page, reverse("platform:dashboard"))
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_csrf_is_required_and_valid_token_is_accepted(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.post(self.url, self.data).status_code, 403)
        client.get(self.url)
        token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(self.url, {**self.data, "csrfmiddlewaretoken": token}).status_code, 302)

    def test_rating_prefill_is_read_only_and_invalid_prefill_is_ignored(self):
        page = self.client.get(self.url, {"rating": "3"})
        self.assertEqual(page.context["form"].initial["rating"], "3")
        page = self.client.get(self.url, {"rating": "100"})
        self.assertNotIn("rating", page.context["form"].initial)
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_entry_point_is_on_owner_dashboard_and_public_pages_load_no_feedback_assets(self):
        self.assertContains(self.client.get(reverse("business:dashboard")), "data-feedback-open")
        self.client.logout()
        for name in ("home", "login", "register"):
            page = self.client.get(reverse(name))
            self.assertEqual(page.status_code, 200)
            self.assertNotContains(page, "feedback.css")
            self.assertNotContains(page, "feedback.js")

    def test_success_requires_a_submission_and_empty_post_is_bound(self):
        self.assertRedirects(self.client.get(reverse("business:feedback_success")), self.url)
        page = self.client.post(self.url, {})
        self.assertTrue(page.context["form"].is_bound)
        self.assertIn("rating", page.context["form"].errors)
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_model_validation_rejects_bad_rating_features_and_missing_issue(self):
        for changes in ({"rating": 0}, {"rating": 6}, {"features_used": ["unknown"]},
                        {"features_used": "dashboard"}, {"had_issue": True, "issue_description": "  "}):
            with self.subTest(changes=changes):
                feedback = PrintShopFeedback(shop=self.shop, submitted_by=self.owner, rating=5, had_issue=False)
                for key, value in changes.items():
                    setattr(feedback, key, value)
                with self.assertRaises(ValidationError):
                    feedback.full_clean()

    def test_admin_registration_has_requested_columns_and_filters(self):
        registration = admin.site._registry[PrintShopFeedback]
        self.assertEqual(registration.list_display, ("shop", "rating", "had_issue", "submitted_by", "created_at"))
        self.assertEqual(registration.list_filter, ("rating", "had_issue", "created_at"))

    def test_dashboard_reminder_shown_to_owner_without_feedback(self):
        response = self.client.get(reverse("business:dashboard"))
        self.assertContains(response, "data-feedback-reminder ", count=1)
        self.assertContains(response, "How is Printeze working for you?")
        self.assertContains(response, "Your feedback helps us improve the experience for print shops.")
        self.assertContains(response, "data-feedback-reminder-close", count=2)
        self.assertContains(response, f'<a class="feedback-submit" href="{self.url}">Share Feedback</a>', html=True)
        self.assertFalse(PrintShopFeedback.objects.exists())

    def test_dashboard_reminder_hidden_after_existing_feedback_submission(self):
        self.client.post(self.url, self.data)
        response = self.client.get(reverse("business:dashboard"))
        self.assertNotContains(response, "data-feedback-reminder")
        self.assertContains(response, "data-feedback-open")
        self.assertEqual(PrintShopFeedback.objects.count(), 1)

    def test_another_shops_feedback_does_not_hide_dashboard_reminder(self):
        PrintShopFeedback.objects.create(shop=self.other_shop, submitted_by=self.other, rating=4, had_issue=False)
        self.assertContains(self.client.get(reverse("business:dashboard")), "data-feedback-reminder ")

    def test_dashboard_reminder_not_available_to_nonowners(self):
        self.client.logout()
        response = self.client.get(reverse("business:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertNotIn(b"data-feedback-reminder", response.content)
        user = get_user_model().objects.create_user("reminder-nonowner")
        self.client.force_login(user)
        response = self.client.get(reverse("business:dashboard"))
        self.assertRedirects(response, reverse("business:setup"))
        self.assertNotIn(b"data-feedback-reminder", response.content)
        user.is_superuser = True
        user.save(update_fields=["is_superuser"])
        response = self.client.get(f"{reverse('business:dashboard')}?shop={self.shop.uuid}")
        self.assertRedirects(response, reverse("platform:dashboard"))

    def test_reminder_is_not_rendered_on_feedback_or_success_page(self):
        self.assertNotContains(self.client.get(self.url), "data-feedback-reminder")
        self.client.post(self.url, self.data)
        self.assertNotContains(self.client.get(reverse("business:feedback_success")), "data-feedback-reminder")
