import re
from html import unescape

from django.utils.html import strip_tags

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class NavigationTests(TestCase):
    def navbar(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        return re.search(r'<nav id="site-nav".*?</nav>', response.content.decode(), re.S).group()

    def test_anonymous_navigation(self):
        nav = self.navbar()
        for name in ("How It Works", "For Print Shops", "Privacy", "Login", "Register Your Shop"):
            self.assertIn(name, nav)
        for name in ("Platform admin", "Dashboard", "Logout"):
            self.assertNotIn(name, nav)
        self.assertIn('href="/register/"', nav)
        self.assertIn('href="/login/"', nav)
        self.assertEqual(self.client.get("/register/").status_code, 200)

    def test_shopkeeper_navigation(self):
        user = get_user_model().objects.create_user("shopkeeper")
        self.client.force_login(user)
        nav = self.navbar()
        self.assertIn('href="/business/dashboard/"', nav)
        self.assertIn("Dashboard", nav)
        self.assertIn("Logout", nav)
        for name in ("Platform admin", "Login", "Register Your Shop"):
            self.assertNotIn(name, nav)

    def test_superuser_navigation_and_registration_never_redirects_to_admin(self):
        user = get_user_model().objects.create_superuser("root", "root@example.com", "test-pass")
        self.client.force_login(user)
        nav = self.navbar()
        self.assertIn('href="/platform/"', nav)
        self.assertIn("Platform Dashboard", nav)
        self.assertIn("Shops", nav)
        self.assertIn("Approvals", nav)
        self.assertIn("Logout", nav)
        for name in ("Login", "Register Your Shop"):
            self.assertNotIn(name, nav)
        self.assertNotIn('href="/business/dashboard/"', nav)
        response = self.client.get("/register/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Log out to create a new shopkeeper account")
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_authenticated_registration_post_preserves_session(self):
        user = get_user_model().objects.create_user("existing")
        self.client.force_login(user)
        self.assertEqual(self.client.post("/register/", {}).status_code, 200)
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))

    def test_logout_is_post_only_and_returns_home_for_both_routes(self):
        user = get_user_model().objects.create_user("shopkeeper")
        for route in ("logout", "accounts:logout"):
            self.client.force_login(user)
            self.assertEqual(self.client.get(reverse(route)).status_code, 405)
            self.assertRedirects(self.client.post(reverse(route)), reverse("home"))
            self.assertNotIn("_auth_user_id", self.client.session)


class PublicLaunchReadinessTests(TestCase):
    public_routes = ("home", "for_print_shops", "privacy", "terms", "contact")

    def test_public_pages_have_canonical_and_metadata(self):
        for route in self.public_routes:
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, f'<link rel="canonical" href="https://printeze.in{reverse(route)}">', html=True)
            self.assertContains(response, 'property="og:title"')
            self.assertContains(response, 'property="og:description"')
            self.assertContains(response, 'property="og:url"')
            self.assertRegex(response.content.decode(), r'<meta\s+name="description"\s+content="[^" ]')

    def test_public_brand_has_no_legacy_spelling(self):
        for route in (*self.public_routes, "login", "register", "password_reset"):
            content = self.client.get(reverse(route)).content.decode()
            self.assertNotIn("Printezy", content)
            self.assertNotIn("PRINTEZY", content)

    def test_home_uses_required_customer_and_shop_workflows(self):
        response = self.client.get(reverse("home"))
        visible_text = " ".join(unescape(strip_tags(response.content.decode())).split())
        for phrase in (
            "Print documents without sharing your phone number.", "Scan", "Upload", "Get OTP",
            "Temporary File Deleted",
        ):
            self.assertIn(phrase, visible_text)
        # The revised homepage links to the dedicated shop workflow page.
        self.assertContains(response, f'href="{reverse("for_print_shops")}"')
        shop_response = self.client.get(reverse("for_print_shops"))
        for phrase in ("Register", "Get Approved", "Display QR", "Receive Requests", "Print &amp; Complete"):
            self.assertContains(shop_response, phrase)

    def test_registration_links_terms_and_privacy(self):
        response = self.client.get(reverse("register"))
        self.assertContains(response, f'href="{reverse("terms")}"')
        self.assertContains(response, f'href="{reverse("privacy")}"')
        self.assertContains(response, "Registration does not activate a shop automatically")

    def test_robots_excludes_private_and_token_routes(self):
        response = self.client.get(reverse("robots_txt"))
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        body = response.content.decode()
        for path in ("/admin/", "/platform/", "/staff/", "/business/", "/reset/", "/s/"):
            self.assertIn(f"Disallow: {path}", body)
        self.assertIn("Sitemap: https://printeze.in/sitemap.xml", body)

    def test_sitemap_contains_only_public_marketing_pages(self):
        response = self.client.get(reverse("sitemap"))
        self.assertEqual(response["Content-Type"], "application/xml")
        body = response.content.decode()
        for route in self.public_routes:
            self.assertIn(f"https://printeze.in{reverse(route)}", body)
        for path in ("/admin/", "/platform/", "/staff/", "/reset/"):
            self.assertNotIn(path, body)
