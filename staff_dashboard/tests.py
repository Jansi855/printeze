from datetime import timedelta
from io import BytesIO
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from printing.models import PrintJob, Shop


User = get_user_model()


class ShopkeeperDashboardExperienceTests(TestCase):
    def setUp(self):
        self.owner_a = User.objects.create_user("owner-a", password="test-password", first_name="Anita")
        self.owner_b = User.objects.create_user("owner-b", password="test-password", first_name="Bilal")
        self.shop_a = Shop.objects.create(owner=self.owner_a, name="Alpha Prints", slug="alpha-prints", status=Shop.Status.ACTIVE, is_active=True)
        self.shop_b = Shop.objects.create(owner=self.owner_b, name="Beta Prints", slug="beta-prints", status=Shop.Status.ACTIVE, is_active=True)

    def make_job(self, shop, code="1234", filename="assignment.pdf"):
        return PrintJob.objects.create(
            shop=shop, request_code=code, customer_name="Customer", original_filename=filename,
            file_type="pdf", file_size=2048, copies=2, paper_size=PrintJob.PaperSize.A4,
            color_mode=PrintJob.ColorMode.BW, print_side=PrintJob.PrintSide.SINGLE,
            expires_at=timezone.now() + timedelta(hours=2),
        )

    def test_shared_navbar_and_active_state_across_shopkeeper_pages(self):
        self.client.force_login(self.owner_a)
        pages = (
            ("business:dashboard", "Dashboard"),
            ("staff_dashboard:dashboard", "Queue"),
            ("business:qr", "QR"),
            ("business:analytics", "Reports"),
        )
        for route, active_label in pages:
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="dashboard-navbar"')
                for label in ("Dashboard", "Queue", "QR", "Reports", "Logout"):
                    self.assertContains(response, label)
                self.assertNotContains(response, ">Overview<")
                self.assertNotContains(response, ">Log out<")
                self.assertContains(response, f'class="active" aria-current="page">{active_label}</a>')

    def test_updates_require_login_and_return_only_the_owners_jobs(self):
        endpoint = reverse("staff_dashboard:jobs_updates")
        self.assertEqual(self.client.get(endpoint).status_code, 302)
        since = (timezone.now() - timedelta(minutes=1)).isoformat()
        own = self.make_job(self.shop_a, "1001", "alpha.pdf")
        other = self.make_job(self.shop_b, "2002", "beta.pdf")
        self.client.force_login(self.owner_a)
        response = self.client.get(f"{endpoint}?{urlencode({'since': since})}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual([job["id"] for job in payload["new_jobs"]], [str(own.uuid)])
        self.assertEqual(payload["new_jobs"][0]["request_code"], "1001")
        self.assertNotContains(response, str(other.uuid))
        self.assertNotContains(response, "beta.pdf")
        self.assertEqual(payload["pending_count"], 1)

    def test_initial_poll_sets_baseline_and_job_is_not_repeated(self):
        job = self.make_job(self.shop_a)
        self.client.force_login(self.owner_a)
        endpoint = reverse("staff_dashboard:jobs_updates")
        initial = self.client.get(endpoint).json()
        self.assertEqual(initial["new_jobs"], [])
        self.assertIsNotNone(initial["latest_created_at"])
        self.assertIsNotNone(initial["cursor"])
        repeated = self.client.get(f"{endpoint}?{urlencode({'since': initial['cursor']})}").json()
        self.assertEqual(repeated["new_jobs"], [])

    def test_empty_queue_cursor_delivers_the_first_future_job(self):
        self.client.force_login(self.owner_a)
        endpoint = reverse("staff_dashboard:jobs_updates")
        initial = self.client.get(endpoint).json()
        self.assertEqual(initial["new_jobs"], [])
        self.assertIsNone(initial["latest_created_at"])

        job = self.make_job(self.shop_a)
        update = self.client.get(f"{endpoint}?{urlencode({'since': initial['cursor']})}").json()
        self.assertEqual([item["id"] for item in update["new_jobs"]], [str(job.uuid)])

    def test_dashboard_recent_jobs_fragment_is_live_and_shop_scoped(self):
        endpoint = reverse("business:dashboard_jobs_fragment")
        self.assertEqual(self.client.get(endpoint).status_code, 302)
        own = self.make_job(self.shop_a, "1001", "alpha.pdf")
        other = self.make_job(self.shop_b, "2002", "beta.pdf")

        self.client.force_login(self.owner_a)
        dashboard = self.client.get(reverse("business:dashboard"))
        self.assertContains(dashboard, f'data-dashboard-recent-url="{endpoint}"')
        fragment = self.client.get(endpoint)
        self.assertContains(fragment, own.request_code)
        self.assertContains(fragment, "alpha.pdf")
        self.assertNotContains(fragment, other.request_code)
        self.assertNotContains(fragment, "beta.pdf")
        self.assertEqual(fragment["Cache-Control"], "private, no-store")

    def test_dashboard_has_no_blocking_page_loader(self):
        self.client.force_login(self.owner_a)
        page = self.client.get(reverse("business:dashboard"))
        self.assertNotContains(page, "data-dashboard-loader")
        self.assertNotContains(page, "dashboard-page-enter")

    def test_qr_page_and_high_resolution_poster_belong_to_authenticated_shop(self):
        self.client.force_login(self.owner_a)
        page = self.client.get(reverse("business:qr"))
        self.assertContains(page, "Customer upload QR")
        self.assertContains(page, reverse("business:qr_poster_image"))
        self.assertContains(page, f"/s/{self.shop_a.slug}/")
        poster = self.client.get(reverse("business:qr_poster_image"))
        self.assertEqual(poster.status_code, 200)
        self.assertEqual(poster["Content-Type"], "image/png")
        self.assertIn(self.shop_a.slug, poster["Content-Disposition"])
        image = Image.open(BytesIO(poster.content))
        self.assertEqual(image.size, (1400, 1800))
        self.assertEqual(self.client.get(reverse("staff_dashboard:shop_qr", args=[self.shop_b.uuid])).status_code, 404)

    def test_qr_image_is_privately_cached_for_one_login_session(self):
        self.client.force_login(self.owner_a)
        page = self.client.get(reverse("business:qr"))
        version = page.context["qr_cache_version"]
        image_url = f'{reverse("business:qr_image")}?v={version}'

        self.assertContains(page, image_url)
        image = self.client.get(image_url)
        self.assertEqual(image["Cache-Control"], "private, max-age=31536000, immutable")
        self.assertEqual(self.client.get(reverse("business:qr_image"))["Cache-Control"], "private, no-store")
        self.assertEqual(self.client.get(reverse("business:qr")).context["qr_cache_version"], version)

        self.client.logout()
        self.client.force_login(self.owner_a)
        next_version = self.client.get(reverse("business:qr")).context["qr_cache_version"]
        self.assertNotEqual(next_version, version)

    def test_staff_qr_page_reuses_the_same_version_for_preview_and_download(self):
        self.client.force_login(self.owner_a)
        page = self.client.get(reverse("staff_dashboard:qr"))
        version = page.context["qr_cache_version"]
        image_url = f'{reverse("staff_dashboard:shop_qr", args=[self.shop_a.uuid])}?v={version}'

        self.assertContains(page, image_url, count=2)
        self.assertEqual(
            self.client.get(image_url)["Cache-Control"],
            "private, max-age=31536000, immutable",
        )
