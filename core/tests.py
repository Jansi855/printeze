import re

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
        for name in ("How it works", "For print shops", "Privacy", "Login", "Register your shop"):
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
        for name in ("Platform admin", "Login", "Register your shop"):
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
        for name in ("Login", "Register your shop"):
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
