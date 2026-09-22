from datetime import date

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.forms.models import model_to_dict
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from .context_processors import public_site
from .forms import SiteSettingsForm
from .models import SiteSettings


class SiteSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = get_user_model().objects.create_superuser("site-root", "root@example.com", "test-password")
        cls.owner = get_user_model().objects.create_user("site-owner", is_staff=True)

    def payload(self, **changes):
        data = model_to_dict(SiteSettings(), fields=SiteSettingsForm.Meta.fields)
        data["terms_effective_date"] = "2026-09-21"
        data.update(changes)
        return data

    def test_access_denied_for_anonymous_and_staff_shopkeeper_get_and_post(self):
        url = reverse("platform:site_settings")
        for method in (self.client.get, self.client.post):
            self.assertRedirects(method(url), f"/login/?next={url}", fetch_redirect_response=False)
        self.client.force_login(self.owner)
        for method in (self.client.get, self.client.post):
            self.assertEqual(method(url, self.payload()).status_code, 403)
        self.assertEqual(SiteSettings.objects.count(), 0)

    def test_superuser_edits_same_record_and_navigation(self):
        self.client.force_login(self.root)
        url = reverse("platform:site_settings")
        self.assertContains(self.client.get(url), "Save Changes")
        self.assertContains(self.client.get(reverse("platform:dashboard")), f'href="{url}"')
        for title in ("Our story", "About our service"):
            response = self.client.post(url, self.payload(about_title=title), follow=True)
            self.assertContains(response, "Site settings saved successfully.")
            self.assertEqual(SiteSettings.objects.get().about_title, title)
        self.assertEqual(SiteSettings.objects.count(), 1)
        self.assertContains(self.client.get(reverse("about")), "About our service")

    def test_csrf_required(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.root)
        self.assertEqual(client.post(reverse("platform:site_settings"), self.payload()).status_code, 403)

    def test_database_enforces_singleton(self):
        SiteSettings.objects.create()
        with self.assertRaises(IntegrityError), transaction.atomic():
            SiteSettings.objects.create(id=2)

    def test_urls_require_valid_full_http_or_https_and_allow_blank(self):
        for field in ("linkedin_url", "instagram_url", "x_url", "youtube_url", "facebook_url"):
            for value in ("linkedin", "myinstagram", "#", "javascript:alert(1)", "ftp://example.com", "www.example.com"):
                with self.subTest(field=field, value=value):
                    form = SiteSettingsForm(self.payload(**{field: value}))
                    self.assertFalse(form.is_valid())
                    self.assertIn(field, form.errors)
            for value in ("", "https://example.com/profile", "http://example.com/profile"):
                form = SiteSettingsForm(self.payload(**{field: value}))
                self.assertTrue(form.is_valid(), form.errors)

    def test_invalid_submission_keeps_previous_values(self):
        SiteSettings.objects.create(linkedin_url="https://www.linkedin.com/company/example/")
        self.client.force_login(self.root)
        response = self.client.post(reverse("platform:site_settings"), self.payload(linkedin_url="javascript:alert(1)"))
        self.assertContains(response, "Please correct the errors below.")
        self.assertEqual(SiteSettings.objects.get().linkedin_url, "https://www.linkedin.com/company/example/")

    def test_public_defaults_without_record_and_single_query(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Scan. Upload. Print. Deleted.")
        self.assertNotContains(response, 'aria-label="Social media"')
        self.assertContains(response, ">Follow Us<")
        self.assertNotContains(response, "ZaraIT")
        self.assertEqual(SiteSettings.objects.count(), 0)
        request = RequestFactory().get("/")
        with self.assertNumQueries(1):
            public_site(request)
            public_site(request)

    def test_footer_links_brand_credit_features_and_dynamic_year(self):
        from django.utils import timezone
        SiteSettings.objects.create(instagram_url="https://www.instagram.com/example/")
        response = self.client.get(reverse("home"))
        for expected in ('href="/about/"', 'href="/privacy/"', 'href="/terms/"', 'href="/contact/"',
                         'href="https://www.instagram.com/example/"', 'rel="noopener noreferrer"',
                         'class="brand-mark" aria-hidden="true"><img src="/static/images/printer-mark.png"', "Secure", "Private", "Fast", "Auto-delete",
                         "Navigation", "For Print Shops", "Stay in the Loop", "Made with ❤️ by Printeze",
                         f"© {timezone.now().year} Printeze. All rights reserved."):
            self.assertContains(response, expected)
        self.assertNotContains(response, ">LinkedIn")
        self.assertNotContains(response, "ZaraIT")

    def test_all_networks_render_and_unsafe_database_urls_are_hidden(self):
        current = SiteSettings.objects.create(**{name: "https://example.com/" + name for name in
            ("linkedin_url", "instagram_url", "x_url", "youtube_url", "facebook_url")})
        response = self.client.get(reverse("home"))
        for label in ("LinkedIn", "Instagram", "X / Twitter", "YouTube", "Facebook"):
            self.assertContains(response, label)
        current.linkedin_url = "javascript:alert(1)"
        current.save()
        self.assertNotContains(self.client.get(reverse("home")), 'href="javascript:')

    def test_shared_footer_renders_on_key_public_pages(self):
        for route in ("home", "about", "privacy", "terms", "contact", "login", "register", "for_print_shops"):
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="site-footer premium-footer"')
                self.assertContains(response, "Made with ❤️ by Printeze")
                self.assertNotContains(response, "ZaraIT")

    def test_about_terms_and_home_escape_editable_content(self):
        attack = '<script>alert("stored")</script>'
        SiteSettings.objects.create(about_title=attack, about_short_text=attack, about_content=attack,
                                   terms_content=attack, terms_title=attack, terms_governing_law=attack,
                                   terms_effective_date=date(2026, 9, 21))
        for route in ("home", "about", "terms"):
            response = self.client.get(reverse(route))
            self.assertContains(response, "&lt;script&gt;")
            self.assertNotContains(response, '<script>alert(')
        response = self.client.get(reverse("terms"))
        for section in ("September 21, 2026", "Platform purpose", "Customer responsibilities", "Shopkeeper responsibilities",
                        "Temporary document handling", "Service availability", "Accounts, suspension, and termination",
                        "Acceptable use and prohibited content", "Disclaimers and limitation structure",
                        "Professional legal review required"):
            self.assertContains(response, section)

    def test_contacts_shared_across_public_pages_and_can_be_cleared(self):
        current = SiteSettings.objects.create(contact_email="help@example.com", contact_phone="+91 1234567890")
        for route in ("home", "terms", "privacy", "contact"):
            response = self.client.get(reverse(route))
            self.assertContains(response, "help@example.com")
            self.assertContains(response, "+91 1234567890")
        current.contact_email = current.contact_phone = ""
        current.save()
        self.assertNotContains(self.client.get(reverse("contact")), "help@example.com")

    def test_sitemap_seo_and_unconfigured_jurisdiction(self):
        self.assertContains(self.client.get(reverse("sitemap")), "https://printeze.in/about/")
        response = self.client.get(reverse("about"))
        self.assertContains(response, "About Printeze | QR-Based Printing Platform")
        self.assertContains(response, '<link rel="canonical" href="https://printeze.in/about/">', html=True)
        SiteSettings.objects.create()
        self.assertNotContains(self.client.get(reverse("terms")), "<h2>Governing law</h2>")
