import re

from datetime import timedelta
from io import BytesIO
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from printing.models import PrintJob, Shop, ShopPricingTier
from business.models import QRDesign

User = get_user_model()


class ShopkeeperDashboardExperienceTests(TestCase):
    def setUp(self):
        self.owner_a = User.objects.create_user(
            "owner-a", password="test-password", first_name="Anita"
        )
        self.owner_b = User.objects.create_user(
            "owner-b", password="test-password", first_name="Bilal"
        )
        self.shop_a = Shop.objects.create(
            owner=self.owner_a,
            name="Alpha Prints",
            slug="alpha-prints",
            status=Shop.Status.ACTIVE,
            is_active=True,
        )
        self.shop_b = Shop.objects.create(
            owner=self.owner_b,
            name="Beta Prints",
            slug="beta-prints",
            status=Shop.Status.ACTIVE,
            is_active=True,
        )

    def make_job(self, shop, code="1234", filename="assignment.pdf", comment=""):
        return PrintJob.objects.create(
            shop=shop,
            request_code=code,
            customer_name="Customer",
            comment=comment,
            original_filename=filename,
            file_type="pdf",
            file_size=2048,
            copies=2,
            paper_size=PrintJob.PaperSize.A4,
            color_mode=PrintJob.ColorMode.BW,
            print_side=PrintJob.PrintSide.SINGLE,
            expires_at=timezone.now() + timedelta(hours=2),
        )

    def test_shared_navbar_and_active_state_across_shopkeeper_pages(self):
        self.client.force_login(self.owner_a)

        pages = (
            ("business:dashboard", "Dashboard"),
            ("staff_dashboard:jobs", "Jobs"),
            ("business:qr", "QR"),
            ("business:analytics", "Reports"),
        )

        for route, active_label in pages:
            with self.subTest(route=route):
                route_url = reverse(route)
                response = self.client.get(route_url)

                self.assertEqual(response.status_code, 200)

                self.assertContains(
                    response,
                    'class="dashboard-navbar"',
                )

                for label in (
                    "Dashboard",
                    "Jobs",
                    "QR",
                    "Reports",
                    "Logout",
                ):
                    self.assertContains(response, label)

                self.assertNotContains(
                    response,
                    ">Overview<",
                )

                self.assertNotContains(
                    response,
                    ">Log out<",
                )

                content = response.content.decode()

                active_link_pattern = (
                    rf"<a"
                    rf'[^>]*href="{re.escape(route_url)}"'
                    rf'[^>]*class="active"'
                    rf'[^>]*aria-current="page"'
                    rf"[^>]*>"
                    rf"\s*{re.escape(active_label)}\s*"
                    rf"</a>"
                )

                self.assertRegex(
                    content,
                    active_link_pattern,
                )

    def test_legacy_dashboard_and_jobs_routes_render_same_jobs_view(self):
        self.client.force_login(self.owner_a)

        legacy_response = self.client.get(reverse("staff_dashboard:dashboard"))
        jobs_response = self.client.get(reverse("staff_dashboard:jobs"))

        self.assertEqual(legacy_response.status_code, 200)
        self.assertEqual(jobs_response.status_code, 200)

        self.assertTemplateUsed(
            legacy_response,
            "staff/dashboard.html",
        )
        self.assertTemplateUsed(
            jobs_response,
            "staff/dashboard.html",
        )

        self.assertContains(legacy_response, "Print jobs")
        self.assertContains(jobs_response, "Print jobs")

    def test_complete_job_can_return_to_business_dashboard(self):
        job = self.make_job(self.shop_a)

        self.client.force_login(self.owner_a)

        response = self.client.post(
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
            {"return_to": "dashboard"},
        )

        self.assertRedirects(
            response,
            reverse("business:dashboard"),
        )

        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.COMPLETED)

    def test_owner_can_correct_billable_pages_and_price(self):
        job = self.make_job(self.shop_a)
        ShopPricingTier.objects.bulk_create(
            [
                ShopPricingTier(shop=self.shop_a, min_pages=1, rate_per_page="10.00"),
                ShopPricingTier(shop=self.shop_a, min_pages=2, rate_per_page="3.00"),
                ShopPricingTier(shop=self.shop_a, min_pages=11, rate_per_page="2.00"),
            ]
        )
        self.client.force_login(self.owner_a)
        response = self.client.post(
            reverse("staff_dashboard:update_job_price", args=[job.uuid]),
            {"billable_pages": 12},
        )
        self.assertRedirects(
            response, reverse("staff_dashboard:job_detail", args=[job.uuid])
        )
        job.refresh_from_db()
        self.assertEqual(job.billable_pages, 12)
        self.assertEqual(job.rate_per_page, 2)
        self.assertEqual(job.estimated_price, 24)

    def test_owner_cannot_update_another_shops_job_price(self):
        job = self.make_job(self.shop_b)
        ShopPricingTier.objects.create(
            shop=self.shop_b, min_pages=1, rate_per_page="5.00"
        )
        self.client.force_login(self.owner_a)
        response = self.client.post(
            reverse("staff_dashboard:update_job_price", args=[job.uuid]),
            {"billable_pages": 3},
        )
        self.assertEqual(response.status_code, 404)
        job.refresh_from_db()
        self.assertIsNone(job.estimated_price)

    def test_complete_job_can_return_to_jobs(self):
        job = self.make_job(self.shop_a)

        self.client.force_login(self.owner_a)

        response = self.client.post(
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
            {"return_to": "jobs"},
        )

        self.assertRedirects(
            response,
            reverse("staff_dashboard:jobs"),
        )

        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.COMPLETED)

    def test_cancel_job_can_return_to_business_dashboard(self):
        job = self.make_job(self.shop_a)

        self.client.force_login(self.owner_a)

        response = self.client.post(
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            ),
            {"return_to": "dashboard"},
        )

        self.assertRedirects(
            response,
            reverse("business:dashboard"),
        )

        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.CANCELLED)

    def test_cancel_job_can_return_to_jobs(self):
        job = self.make_job(self.shop_a)

        self.client.force_login(self.owner_a)

        response = self.client.post(
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            ),
            {"return_to": "jobs"},
        )

        self.assertRedirects(
            response,
            reverse("staff_dashboard:jobs"),
        )

        job.refresh_from_db()
        self.assertEqual(job.status, PrintJob.Status.CANCELLED)

    def test_complete_job_ignores_unknown_return_destination(self):
        job = self.make_job(self.shop_a)

        self.client.force_login(self.owner_a)

        response = self.client.post(
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
            {
                "return_to": "https://example.com",
            },
        )

        self.assertRedirects(
            response,
            reverse(
                "staff_dashboard:job_detail",
                args=[job.uuid],
            ),
        )

    def test_cancel_job_without_return_destination_goes_to_jobs(self):
        job = self.make_job(self.shop_a)

        self.client.force_login(self.owner_a)

        response = self.client.post(
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            )
        )

        self.assertRedirects(
            response,
            reverse("staff_dashboard:jobs"),
        )

    def test_complete_job_without_return_destination_stays_on_job_detail(self):
        job = self.make_job(self.shop_a)

        self.client.force_login(self.owner_a)

        response = self.client.post(
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            )
        )

        self.assertRedirects(
            response,
            reverse(
                "staff_dashboard:job_detail",
                args=[job.uuid],
            ),
        )

    def test_dashboard_jobs_expose_direct_management_actions(self):
        job = self.make_job(
            self.shop_a,
            "4821",
            "assignment.pdf",
        )

        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("business:dashboard_jobs_fragment"))

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:preview",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:print_page",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
        )
        self.assertNotContains(response, reverse("staff_dashboard:mark_printing", args=[job.uuid]))

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            'name="return_to" value="dashboard"',
            count=2,
        )

        self.assertContains(
            response,
            "Done",
        )
        self.assertNotContains(response, 'name="actual_copies"')

        self.assertContains(
            response,
            "✕ Cancel",
        )

    def test_dashboard_job_list_only_contains_active_jobs(self):
        pending = self.make_job(
            self.shop_a,
            "1001",
            "pending.pdf",
        )

        printing = self.make_job(
            self.shop_a,
            "1002",
            "printing.pdf",
        )
        printing.status = PrintJob.Status.PRINTING
        printing.save(update_fields=["status"])

        completed = self.make_job(
            self.shop_a,
            "1003",
            "completed.pdf",
        )
        completed.status = PrintJob.Status.COMPLETED
        completed.save(update_fields=["status"])

        cancelled = self.make_job(
            self.shop_a,
            "1004",
            "cancelled.pdf",
        )
        cancelled.status = PrintJob.Status.CANCELLED
        cancelled.save(update_fields=["status"])

        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("business:dashboard_jobs_fragment"))

        self.assertContains(response, pending.request_code)
        self.assertContains(response, printing.request_code)

        self.assertNotContains(
            response,
            completed.request_code,
        )

        self.assertNotContains(
            response,
            cancelled.request_code,
        )

    def test_shop_dashboard_expires_stale_jobs_before_listing_active_requests(self):
        stale = self.make_job(self.shop_a, "1005", "stale.pdf")
        stale.expires_at = timezone.now() - timedelta(hours=3)
        stale.save(update_fields=["expires_at"])
        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("business:dashboard_jobs_fragment"))

        self.assertNotContains(response, stale.request_code)
        stale.refresh_from_db()
        self.assertEqual(stale.status, PrintJob.Status.EXPIRED)

    def test_staff_jobs_dashboard_moves_stale_pending_jobs_to_expired(self):
        stale = self.make_job(self.shop_a, "1006", "stale.pdf")
        stale.expires_at = timezone.now() - timedelta(hours=3)
        stale.save(update_fields=["expires_at"])
        self.client.force_login(self.owner_a)

        pending = self.client.get(reverse("staff_dashboard:jobs"))

        self.assertNotContains(pending, stale.request_code)
        stale.refresh_from_db()
        self.assertEqual(stale.status, PrintJob.Status.EXPIRED)
        expired = self.client.get(
            reverse("staff_dashboard:jobs"), {"status": PrintJob.Status.EXPIRED}
        )
        self.assertContains(expired, stale.request_code)

    def test_jobs_updates_does_not_report_stale_jobs_as_pending(self):
        stale = self.make_job(self.shop_a, "1007", "stale.pdf")
        stale.expires_at = timezone.now() - timedelta(hours=3)
        stale.save(update_fields=["expires_at"])
        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("staff_dashboard:jobs_updates"))

        self.assertEqual(response.json()["pending_count"], 0)
        self.assertEqual(response.json()["pending_jobs"], [])
        stale.refresh_from_db()
        self.assertEqual(stale.status, PrintJob.Status.EXPIRED)

    def test_dashboard_orders_pending_before_printing(self):
        printing = self.make_job(
            self.shop_a,
            "2001",
            "printing.pdf",
        )
        printing.status = PrintJob.Status.PRINTING
        printing.save(update_fields=["status"])

        pending = self.make_job(
            self.shop_a,
            "2002",
            "pending.pdf",
        )

        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("business:dashboard_jobs_fragment"))

        content = response.content.decode()

        self.assertLess(
            content.index(pending.request_code),
            content.index(printing.request_code),
        )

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
        repeated = self.client.get(
            f"{endpoint}?{urlencode({'since': initial['cursor']})}"
        ).json()
        self.assertEqual(repeated["new_jobs"], [])

    def test_empty_queue_cursor_delivers_the_first_future_job(self):
        self.client.force_login(self.owner_a)
        endpoint = reverse("staff_dashboard:jobs_updates")
        initial = self.client.get(endpoint).json()
        self.assertEqual(initial["new_jobs"], [])
        self.assertIsNone(initial["latest_created_at"])

        job = self.make_job(self.shop_a)
        update = self.client.get(
            f"{endpoint}?{urlencode({'since': initial['cursor']})}"
        ).json()
        self.assertEqual([item["id"] for item in update["new_jobs"]], [str(job.uuid)])

    def test_dashboard_recent_jobs_fragment_is_live_and_shop_scoped(self):
        endpoint = reverse("business:dashboard_jobs_fragment")
        self.assertEqual(self.client.get(endpoint).status_code, 302)
        own = self.make_job(
            self.shop_a,
            "1001",
            "alpha.pdf",
            comment="Please check print clarity.",
        )
        self.make_job(self.shop_a, "1002", "no-comment.pdf")
        other = self.make_job(self.shop_b, "2002", "beta.pdf")

        self.client.force_login(self.owner_a)
        dashboard = self.client.get(reverse("business:dashboard"))
        self.assertContains(dashboard, f'data-dashboard-recent-url="{endpoint}"')
        fragment = self.client.get(endpoint)
        self.assertContains(fragment, own.request_code)
        self.assertContains(fragment, "alpha.pdf")
        self.assertContains(fragment, "Please check print clarity.")
        self.assertContains(fragment, "Comment: \u2014")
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
        self.assertContains(page, "Customer Upload QR")
        self.assertContains(page, "Customize QR")
        self.assertContains(page, 'id="qr-customization-panel" aria-label="Customize QR" hidden')
        self.assertNotContains(page, "What Customers Can Do")
        self.assertContains(page, reverse("business:qr_poster_image"))
        self.assertIn(f"/s/{self.shop_a.slug}/", page.context["upload_url"])
        self.assertNotContains(page, f"/s/{self.shop_a.slug}/")
        poster = self.client.get(reverse("business:qr_poster_image"))
        self.assertEqual(poster.status_code, 200)
        self.assertEqual(poster["Content-Type"], "image/png")
        self.assertIn(self.shop_a.slug, poster["Content-Disposition"])
        image = Image.open(BytesIO(poster.content))
        self.assertEqual(image.size, (2480, 3508))
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:shop_qr", args=[self.shop_b.uuid])
            ).status_code,
            404,
        )

    def test_qr_image_is_privately_cached_for_one_login_session(self):
        self.client.force_login(self.owner_a)
        page = self.client.get(reverse("business:qr"))
        version = page.context["qr_cache_version"]
        image_url = f'{reverse("business:qr_image")}?v={version}'

        self.assertEqual(page.context["qr_image_url"], image_url)
        self.assertNotContains(page, image_url)
        image = self.client.get(image_url)
        self.assertEqual(image["Cache-Control"], "private, max-age=31536000, immutable")
        self.assertEqual(
            self.client.get(reverse("business:qr_image"))["Cache-Control"],
            "private, no-store",
        )
        self.assertEqual(
            self.client.get(reverse("business:qr")).context["qr_cache_version"], version
        )

        self.client.logout()
        self.client.force_login(self.owner_a)
        next_version = self.client.get(reverse("business:qr")).context[
            "qr_cache_version"
        ]
        self.assertNotEqual(next_version, version)

    def test_staff_qr_page_reuses_the_same_version_for_preview_and_download(self):
        self.client.force_login(self.owner_a)
        page = self.client.get(reverse("staff_dashboard:qr"))
        version = page.context["qr_cache_version"]
        image_url = (
            f'{reverse("staff_dashboard:shop_qr", args=[self.shop_a.uuid])}?v={version}'
        )

        self.assertContains(page, image_url, count=2)
        self.assertEqual(
            self.client.get(image_url)["Cache-Control"],
            "private, max-age=31536000, immutable",
        )

    def test_jobs_default_filter_is_pending(self):
        pending = self.make_job(
            self.shop_a,
            "3001",
            "pending.pdf",
        )

        printing = self.make_job(
            self.shop_a,
            "3002",
            "printing.pdf",
        )
        printing.status = PrintJob.Status.PRINTING
        printing.save(update_fields=["status"])

        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("staff_dashboard:jobs"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, pending.request_code)
        self.assertNotContains(response, printing.request_code)

        self.assertEqual(
            response.context["selected_status"],
            PrintJob.Status.PENDING,
        )

    def test_jobs_all_statuses_filter_shows_multiple_statuses(self):
        pending = self.make_job(
            self.shop_a,
            "3101",
            "pending.pdf",
        )

        printing = self.make_job(
            self.shop_a,
            "3102",
            "printing.pdf",
        )
        printing.status = PrintJob.Status.PRINTING
        printing.save(update_fields=["status"])

        completed = self.make_job(
            self.shop_a,
            "3103",
            "completed.pdf",
        )
        completed.status = PrintJob.Status.COMPLETED
        completed.save(update_fields=["status"])

        self.client.force_login(self.owner_a)

        response = self.client.get(
            reverse("staff_dashboard:jobs"),
            {"status": ""},
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(response, pending.request_code)
        self.assertContains(response, printing.request_code)
        self.assertContains(response, completed.request_code)

        self.assertEqual(
            response.context["selected_status"],
            "",
        )

    def test_jobs_can_filter_to_printing(self):
        pending = self.make_job(
            self.shop_a,
            "3201",
            "pending.pdf",
        )

        printing = self.make_job(
            self.shop_a,
            "3202",
            "printing.pdf",
        )
        printing.status = PrintJob.Status.PRINTING
        printing.save(update_fields=["status"])

        self.client.force_login(self.owner_a)

        response = self.client.get(
            reverse("staff_dashboard:jobs"),
            {"status": PrintJob.Status.PRINTING},
        )

        self.assertEqual(response.status_code, 200)

        self.assertNotContains(response, pending.request_code)
        self.assertContains(response, printing.request_code)

        self.assertEqual(
            response.context["selected_status"],
            PrintJob.Status.PRINTING,
        )

    def test_active_jobs_expose_direct_actions_on_jobs_page(self):
        job = self.make_job(
            self.shop_a,
            "3301",
            "assignment.pdf",
        )

        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("staff_dashboard:jobs"))

        self.assertEqual(response.status_code, 200)

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:preview",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:print_page",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
        )
        self.assertNotContains(response, reverse("staff_dashboard:mark_printing", args=[job.uuid]))

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            'name="return_to"',
            count=2,
        )

        self.assertContains(
            response,
            'value="jobs"',
            count=2,
        )

    def test_completed_jobs_are_history_only_on_jobs_page(self):
        job = self.make_job(
            self.shop_a,
            "3401",
            "completed.pdf",
        )

        job.status = PrintJob.Status.COMPLETED
        job.save(update_fields=["status"])

        self.client.force_login(self.owner_a)

        response = self.client.get(
            reverse("staff_dashboard:jobs"),
            {"status": PrintJob.Status.COMPLETED},
        )

        self.assertEqual(response.status_code, 200)

        self.assertContains(response, job.request_code)
        self.assertContains(response, "Details")

        self.assertNotContains(
            response,
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
        )

        self.assertNotContains(
            response,
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            ),
        )

        self.assertNotContains(
            response,
            reverse(
                "staff_dashboard:print_page",
                args=[job.uuid],
            ),
        )

    def test_jobs_page_never_contains_another_shops_jobs(self):
        own = self.make_job(
            self.shop_a,
            "3501",
            "alpha.pdf",
        )

        other = self.make_job(
            self.shop_b,
            "3502",
            "beta.pdf",
        )

        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("staff_dashboard:jobs"))

        self.assertEqual(response.status_code, 200)

        self.assertContains(response, own.request_code)

        self.assertNotContains(
            response,
            other.request_code,
        )

        self.assertNotContains(
            response,
            str(other.uuid),
        )

    def test_owner_cannot_access_or_modify_another_shops_job(self):
        other_job = self.make_job(
            self.shop_b,
            "4001",
            "private-beta.pdf",
        )

        self.client.force_login(self.owner_a)

        protected_get_routes = (
            "staff_dashboard:job_detail",
            "staff_dashboard:preview",
            "staff_dashboard:print_page",
        )

        for route in protected_get_routes:
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=[other_job.uuid]))

                self.assertEqual(response.status_code, 404)

        protected_post_routes = (
            "staff_dashboard:mark_printing",
            "staff_dashboard:complete_job",
            "staff_dashboard:cancel_job",
        )

        for route in protected_post_routes:
            with self.subTest(route=route):
                response = self.client.post(reverse(route, args=[other_job.uuid]))

                self.assertEqual(response.status_code, 404)

        other_job.refresh_from_db()

        self.assertEqual(
            other_job.status,
            PrintJob.Status.PENDING,
        )

    def test_complete_and_cancel_actions_reject_get_requests(self):
        job = self.make_job(
            self.shop_a,
            "4002",
            "post-only.pdf",
        )

        self.client.force_login(self.owner_a)

        complete_response = self.client.get(
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            )
        )

        cancel_response = self.client.get(
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            )
        )

        self.assertEqual(
            complete_response.status_code,
            405,
        )

        self.assertEqual(
            cancel_response.status_code,
            405,
        )

        job.refresh_from_db()

        self.assertEqual(
            job.status,
            PrintJob.Status.PENDING,
        )

    def test_jobs_fragment_contains_direct_actions(self):
        job = self.make_job(
            self.shop_a,
            "4003",
            "refresh-actions.pdf",
            comment="Please print as soon as possible.",
        )

        self.client.force_login(self.owner_a)

        response = self.client.get(reverse("staff_dashboard:jobs_fragment"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please print as soon as possible.")

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:preview",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:print_page",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:complete_job",
                args=[job.uuid],
            ),
        )
        self.assertNotContains(response, reverse("staff_dashboard:mark_printing", args=[job.uuid]))

        self.assertContains(
            response,
            reverse(
                "staff_dashboard:cancel_job",
                args=[job.uuid],
            ),
        )

        self.assertContains(
            response,
            'value="jobs"',
            count=2,
        )

    def test_jobs_fragment_preserves_status_filter(self):
        pending = self.make_job(
            self.shop_a,
            "4101",
            "pending.pdf",
        )

        printing = self.make_job(
            self.shop_a,
            "4102",
            "printing.pdf",
        )

        printing.status = PrintJob.Status.PRINTING
        printing.save(update_fields=["status"])

        self.client.force_login(self.owner_a)

        response = self.client.get(
            reverse("staff_dashboard:jobs_fragment"),
            {
                "status": PrintJob.Status.PRINTING,
            },
        )

        self.assertEqual(response.status_code, 200)

        self.assertNotContains(
            response,
            pending.request_code,
        )

        self.assertContains(
            response,
            printing.request_code,
        )

    def test_qr_design_is_validated_saved_and_isolated_per_shop(self):
        self.client.force_login(self.owner_a)
        save_url = reverse("business:qr_design_save")
        settings = {
            "qr_foreground_color": "#1D4ED8",
            "poster_background_style": "gradient",
            "show_center_logo": "false",
            "corner_style": "circle",
            "show_shop_name": "true",
            "instruction_text": "Scan & send your files",
            "bottom_tagline": "Ready when you are.",
        }
        response = self.client.post(save_url, settings)
        self.assertEqual(response.status_code, 200)
        design = QRDesign.objects.get(shop=self.shop_a)
        self.assertEqual(design.qr_foreground_color, "#1D4ED8")
        self.assertEqual(design.corner_style, "circle")
        self.assertFalse(design.show_center_logo)
        self.assertFalse(QRDesign.objects.filter(shop=self.shop_b).exists())
        page = self.client.get(reverse("business:qr"))
        self.assertNotContains(page, "Scan &amp; send your files")
        self.assertEqual(page.context["design"]["qr_foreground_color"], "#1D4ED8")
        self.assertEqual(design.instruction_text, QRDesign.DEFAULT_INSTRUCTION)
        self.assertEqual(design.bottom_tagline, QRDesign.DEFAULT_TAGLINE)
        invalid = settings | {"qr_foreground_color": "#FFFF00"}
        response = self.client.post(save_url, invalid)
        self.assertEqual(response.status_code, 400)
        design.refresh_from_db()
        self.assertEqual(design.qr_foreground_color, "#1D4ED8")

    def test_unsaved_settings_render_preview_export_and_print_without_persisting(self):
        self.client.force_login(self.owner_a)
        params = {
            "qr_foreground_color": "#B91C1C",
            "poster_background_style": "white",
            "show_center_logo": "true",
            "corner_style": "square",
            "show_shop_name": "false",
            "instruction_text": "Upload PDFs & images",
            "bottom_tagline": "Private. Simple. Ready.",
        }
        preview = self.client.get(reverse("business:qr_poster_preview"), params)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(Image.open(BytesIO(preview.content)).size, (992, 1403))
        export = self.client.get(reverse("business:qr_poster_image"), params)
        self.assertEqual(export.status_code, 200)
        exported_image = Image.open(BytesIO(export.content))
        self.assertEqual(exported_image.size, (2480, 3508))
        # The fixed footer must be drawn into the PNG, not just the HTML page.
        footer = exported_image.crop((500, 3070, 1980, 3220))
        self.assertGreater(
            sum(red < 100 and green < 150 and blue < 120 for red, green, blue in footer.getdata()),
            100,
        )
        print_view = self.client.get(reverse("business:qr_poster"), params)
        self.assertContains(print_view, "qr/poster.png")
        self.assertNotContains(print_view, "Upload+PDFs+%26+images")
        self.assertNotContains(print_view, "Private.+Simple.+Ready.")
        self.assertContains(print_view, "inline=1")
        persisted = QRDesign.objects.get(shop=self.shop_a)
        self.assertEqual(persisted.qr_foreground_color, QRDesign.DEFAULT_QR_COLOR)
        self.assertTrue(persisted.show_shop_name)

    def test_enabled_qr_styles_keep_quiet_zone_and_center_logo(self):
        from business.qr_poster import PosterSettings, make_qr_image

        for style in QRDesign.CornerStyle.values:
            with self.subTest(style=style):
                image = make_qr_image(
                    "https://printeze.in/s/representative-long-shop-upload-url/",
                    PosterSettings(corner_style=style, show_center_logo=True),
                    840,
                )
                self.assertLessEqual(image.width, 840)
                self.assertGreater(image.width, 600)
                self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
                center = image.crop((image.width // 2 - 55, image.height // 2 - 55, image.width // 2 + 55, image.height // 2 + 55))
                self.assertTrue(any(red < 60 and 70 < green < 160 and blue > 120 for red, green, blue in center.getdata()))


class ActualPrintAccountingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user('actual-copy-owner')
        cls.other_owner = User.objects.create_user('actual-copy-other')
        cls.shop = Shop.objects.create(owner=cls.owner, name='Accounting shop', slug='accounting-shop')
        cls.other_shop = Shop.objects.create(owner=cls.other_owner, name='Other shop', slug='other-accounting')
        ShopPricingTier.objects.create(shop=cls.shop, min_pages=1, rate_per_page='2.00')

    def setUp(self):
        self.client.force_login(self.owner)
        self.job = PrintJob.objects.create(
            shop=self.shop, request_code='1384', customer_name='Customer', original_filename='notes.pdf',
            file_type='pdf', file_size=100, copies=1, document_page_count=10,
            billable_pages=10, rate_per_page='2.00', estimated_price='20.00',
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def submit(self, action, copies, **extra):
        url = reverse('staff_dashboard:' + action, args=[self.job.uuid])
        response = self.client.post(url, {'actual_copies': copies, **extra})
        self.assertEqual(response.status_code, 200)
        token = response.context['quote']['confirmation']
        return self.client.post(url, {'actual_copies': copies, 'stage': 'confirm', 'confirmation': token, **extra})

    def test_review_does_not_complete_and_actual_copies_drive_all_totals(self):
        from decimal import Decimal
        from business.models import AuditLog
        url = reverse('staff_dashboard:complete_job', args=[self.job.uuid])
        review = self.client.post(url, {'actual_copies': '3'})
        self.assertContains(review, 'Confirm &amp; Complete')
        self.assertEqual(review.context['quote']['billable_pages'], 30)
        self.assertEqual(review.context['quote']['estimated_price'], Decimal('60'))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, PrintJob.Status.PENDING)
        self.submit('complete_job', 3)
        self.job.refresh_from_db()
        self.assertEqual((self.job.copies, self.job.actual_copies, self.job.billable_pages), (1, 3, 30))
        for route in ('business:dashboard', 'staff_dashboard:jobs'):
            stats = self.client.get(reverse(route)).context['stats']
            self.assertEqual((stats['completed_today'], stats['pages_today'], stats['earnings_today']), (1, 30, Decimal('60')))
        report = self.client.get(reverse('business:analytics')).context['report']
        self.assertEqual((report['totals']['copies'], report['totals']['pages'], report['totals']['earnings']), (3, 30, Decimal('60')))
        before = self.job.printed_at
        self.client.post(url, {'actual_copies': 7})
        self.job.refresh_from_db()
        self.assertEqual(self.job.printed_at, before)
        self.assertEqual(self.job.actual_copies, 3)
        self.assertEqual(AuditLog.objects.filter(action='JOB_COMPLETED', object_uuid=str(self.job.uuid)).count(), 1)

    def test_status_based_detail_actions_are_clear(self):
        detail_url = reverse('staff_dashboard:job_detail', args=[self.job.uuid])
        waiting = self.client.get(detail_url)
        self.assertContains(waiting, 'Done')
        self.assertContains(waiting, reverse('staff_dashboard:complete_job', args=[self.job.uuid]))
        self.assertNotContains(waiting, 'Mark as Printing')
        self.assertContains(waiting, 'Cancel Request')
        self.assertNotContains(waiting, 'name="actual_copies"')
        self.assertContains(waiting, 'Edit Print Details')
        self.assertNotContains(waiting, 'data-copy-step=')
        self.assertNotContains(waiting, 'Chargeable pages')

        self.client.post(reverse('staff_dashboard:mark_printing', args=[self.job.uuid]))
        printing = self.client.get(detail_url)
        self.assertContains(printing, 'Done')
        self.assertContains(printing, 'Edit Print Details')
        self.assertNotContains(printing, 'data-copy-step=')
        self.assertNotContains(printing, 'Mark as Printing')

    def test_edit_print_details_saves_without_completing_or_changing_request(self):
        from decimal import Decimal
        from business.models import AuditLog

        url = reverse('staff_dashboard:edit_job', args=[self.job.uuid])
        edit = self.client.get(url)
        self.assertContains(edit, 'Requested copies')
        self.assertContains(edit, 'name="actual_copies"')
        self.assertContains(edit, 'Save Changes')
        self.assertContains(edit, 'Cancel Changes')
        response = self.client.post(url, {'actual_copies': '3', 'pages_per_copy': '8'})
        self.assertRedirects(response, reverse('staff_dashboard:job_detail', args=[self.job.uuid]))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, PrintJob.Status.PENDING)
        self.assertEqual((self.job.copies, self.job.actual_copies, self.job.billable_pages), (1, 3, 24))
        self.assertEqual(self.job.estimated_price, Decimal('48'))
        event = AuditLog.objects.get(action='JOB_PRINT_DETAILS_EDITED', object_uuid=str(self.job.uuid))
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.metadata['requested_copies'], 1)

    def test_edit_action_appears_in_active_job_actions_but_not_inactive_jobs(self):
        dashboard = self.client.get(reverse('staff_dashboard:jobs'))
        self.assertContains(dashboard, reverse('staff_dashboard:edit_job', args=[self.job.uuid]))
        self.job.status = PrintJob.Status.CANCELLED
        self.job.save(update_fields=['status'])
        inactive = self.client.get(reverse('staff_dashboard:jobs'))
        self.assertNotContains(inactive, reverse('staff_dashboard:edit_job', args=[self.job.uuid]))

    def test_completion_confirmation_has_only_completion_actions(self):
        PrintJob.objects.filter(pk=self.job.pk).update(status=PrintJob.Status.PRINTING)
        url = reverse('staff_dashboard:complete_job', args=[self.job.uuid])
        review = self.client.post(url, {'actual_copies': 3, 'pages_per_copy': 10})
        self.assertContains(review, 'Back to Print Job')
        self.assertContains(review, 'Confirm &amp; Complete')
        self.assertContains(review, '<dt>Total printed pages</dt><dd>30</dd>', html=True)
        self.assertNotContains(review, 'Cancel Request')
        self.assertNotContains(review, 'Mark as Printing')

        self.client.get(reverse('staff_dashboard:job_detail', args=[self.job.uuid]))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, PrintJob.Status.PRINTING)

    def test_page_count_correction_is_per_copy_during_completion(self):
        PrintJob.objects.filter(pk=self.job.pk).update(status=PrintJob.Status.PRINTING)
        url = reverse('staff_dashboard:complete_job', args=[self.job.uuid])
        review = self.client.post(url, {'actual_copies': 3, 'pages_per_copy': 8})
        quote = review.context['quote']
        self.assertEqual((quote['pages_per_copy'], quote['billable_pages'], quote['estimated_price']), (8, 24, 48))
        response = self.client.post(url, {
            'actual_copies': 3,
            'pages_per_copy': 8,
            'stage': 'confirm',
            'confirmation': quote['confirmation'],
        })
        self.assertEqual(response.status_code, 302)
        self.job.refresh_from_db()
        self.assertEqual(
            (self.job.document_page_count, self.job.copies, self.job.actual_copies,
             self.job.billable_pages, self.job.estimated_price),
            (10, 1, 3, 24, 48),
        )

    def test_completed_job_only_offers_existing_adjustment(self):
        self.submit('complete_job', 1)
        response = self.client.get(reverse('staff_dashboard:job_detail', args=[self.job.uuid]))
        self.assertContains(response, 'Adjust Print Details')
        self.assertNotContains(response, 'Mark as Printing')
        self.assertNotContains(response, 'Cancel Request')
        self.assertNotContains(response, 'Complete Print Job')

    def test_one_copy_and_audited_adjustment_keep_original_and_completion_date(self):
        from business.models import AuditLog
        self.submit('complete_job', 1)
        self.job.refresh_from_db()
        before = self.job.printed_at
        self.submit('adjust_job', 3, reason='Customer requested additional copies')
        self.job.refresh_from_db()
        self.assertEqual((self.job.copies, self.job.actual_copies, self.job.billable_pages, self.job.estimated_price), (1, 3, 30, 60))
        self.assertEqual(before, self.job.printed_at)
        event = AuditLog.objects.get(action='JOB_PRINT_DETAILS_ADJUSTED', object_uuid=str(self.job.uuid))
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.metadata['previous_actual_copies'], 1)
        self.assertEqual(event.metadata['new_actual_copies'], 3)
        self.assertIn('additional copies', event.metadata['reason'])
        stats = self.client.get(reverse('business:dashboard')).context['stats']
        self.assertEqual((stats['completed_today'], stats['pages_today'], stats['earnings_today']), (1, 30, 60))

    def test_invalid_quantities_are_rejected_before_and_after_completion(self):
        for action in ('complete_job', 'adjust_job'):
            if action == 'adjust_job':
                self.submit('complete_job', 1)
            for value in ('0', '-1', '1.5', '1.0', 'abc', '', '32768'):
                with self.subTest(action=action, value=value):
                    response = self.client.post(reverse('staff_dashboard:' + action, args=[self.job.uuid]), {'actual_copies': value})
                    self.assertEqual(response.status_code, 400)
        self.job.refresh_from_db()
        self.assertEqual(self.job.effective_copies, 1)

    def test_invalid_edit_quantity_keeps_edit_form_open(self):
        response = self.client.post(reverse('staff_dashboard:edit_job', args=[self.job.uuid]), {'actual_copies': '0'})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'Ensure this value is greater than or equal to 1.', status_code=400)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, PrintJob.Status.PENDING)
        self.assertEqual(self.job.effective_copies, 1)

    def test_correction_window_and_old_price_endpoint_cannot_bypass_it(self):
        self.submit('complete_job', 1)
        PrintJob.objects.filter(pk=self.job.pk).update(printed_at=timezone.now() - timedelta(hours=25))
        self.client.post(reverse('staff_dashboard:adjust_job', args=[self.job.uuid]), {'actual_copies': 3})
        self.client.post(reverse('staff_dashboard:update_job_price', args=[self.job.uuid]), {'billable_pages': 90})
        self.job.refresh_from_db()
        self.assertEqual((self.job.actual_copies, self.job.billable_pages), (1, 10))
        self.assertNotContains(self.client.get(reverse('staff_dashboard:job_detail', args=[self.job.uuid])), '<summary>Adjust Print Details</summary>')

    def test_cross_shop_cannot_review_or_modify_and_is_excluded_from_totals(self):
        self.submit('complete_job', 1)
        self.client.force_login(self.other_owner)
        for action in ('adjust_job', 'complete_job', 'update_job_price'):
            response = self.client.post(reverse('staff_dashboard:' + action, args=[self.job.uuid]), {'actual_copies': 3, 'billable_pages': 30})
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.get(reverse('business:dashboard')).context['stats']['pages_today'], 0)
        self.assertEqual(self.client.get(reverse('business:analytics')).context['report']['totals']['earnings'], 0)

    def test_stale_confirmation_reopens_review_and_cannot_overwrite(self):
        self.submit('complete_job', 1)
        url = reverse('staff_dashboard:adjust_job', args=[self.job.uuid])
        review = self.client.post(url, {'actual_copies': 2})
        self.submit('adjust_job', 3)
        response = self.client.post(url, {'actual_copies': 2, 'stage': 'confirm', 'confirmation': review.context['quote']['confirmation']})
        self.assertEqual(response.status_code, 200)
        self.job.refresh_from_db()
        self.assertEqual(self.job.actual_copies, 3)

    def test_existing_tier_threshold_and_selected_pages_are_respected(self):
        from printing.pricing import actual_print_snapshot
        ShopPricingTier.objects.create(shop=self.shop, min_pages=12, rate_per_page='1.50')
        self.job.page_range = '2-5'
        self.job.billable_pages = 4
        self.job.estimated_price = 8
        quote = actual_print_snapshot(self.job, 3)
        self.assertEqual((quote['billable_pages'], quote['rate_per_page'], quote['estimated_price']), (12, 1.5, 18))
        self.assertEqual(self.job.document_page_count, 10)

    def test_completion_date_filters_and_deleted_file_exports_use_metadata(self):
        import csv
        import io
        import pymupdf
        from datetime import datetime
        from unittest.mock import patch
        self.submit('complete_job', 3)
        completed = timezone.make_aware(datetime(2026, 9, 26, 12))
        PrintJob.objects.filter(pk=self.job.pk).update(created_at=completed - timedelta(days=400), printed_at=completed)
        for params in ({'period': 'day', 'date': '2026-09-26'}, {'period': 'range', 'start_date': '2026-09-20', 'end_date': '2026-09-26'}, {'period': 'month', 'month': 9, 'year': 2026}, {'period': 'year', 'year': 2026}):
            with patch.object(self.job.document.storage, 'open', side_effect=AssertionError('Reports must not open uploads')):
                response = self.client.get(reverse('business:analytics'), params)
                self.assertEqual(response.context['report']['totals']['pages'], 30)
                csv_response = self.client.get(reverse('business:analytics_csv'), params)
                rows = list(csv.reader(io.StringIO(csv_response.content.decode('utf-8-sig'))))
                data = dict(zip(rows[0], rows[1]))
                self.assertEqual((data['Requested Copies'], data['Actual Copies'], data['Document Pages'], data['Physical Pages Printed'], data['Amount (INR)']), ('1', '3', '10', '30', '60.00'))
                self.assertEqual(data['Document'], 'notes.pdf')
                self.assertTrue(data['Completed'].startswith('2026-09-26'))
                pdf = self.client.get(reverse('business:analytics_pdf'), params)
                with pymupdf.open(stream=pdf.content, filetype='pdf') as document:
                    text = ' '.join(page.get_text() for page in document)
                normalized = ' '.join(text.split())
                for value in ('Requested copies: 1', 'Actual copies: 3', 'Physical pages printed: 30', 'notes.pdf', 'INR 60.00'):
                    self.assertIn(value, normalized)

    def test_real_file_deletion_preserves_accounting_metadata(self):
        import tempfile
        from django.core.files.base import ContentFile
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as directory, override_settings(MEDIA_ROOT=directory):
            self.job.document.save('notes.pdf', ContentFile(b'%PDF test document'), save=True)
            name, storage = self.job.document.name, self.job.document.storage
            self.submit('complete_job', 3)
            self.job.refresh_from_db()
            self.assertFalse(storage.exists(name))
            self.assertFalse(self.job.document)
            self.assertEqual((self.job.document_page_count, self.job.billable_pages, self.job.estimated_price), (10, 30, 60))
            self.submit('adjust_job', 4)
            self.job.refresh_from_db()
            self.assertEqual((self.job.billable_pages, self.job.estimated_price), (40, 80))

    def test_legacy_fallback_and_backfill_preserve_financial_metadata(self):
        from importlib import import_module
        from django.apps import apps
        from django.db import connection
        PrintJob.objects.filter(pk=self.job.pk).update(status=PrintJob.Status.COMPLETED, printed_at=timezone.now(), actual_copies=None)
        totals = self.client.get(reverse('business:analytics')).context['report']['totals']
        self.assertEqual((totals['copies'], totals['pages'], totals['earnings']), (1, 10, 20))
        migration = import_module('printing.migrations.0014_printjob_actual_copies_and_more')
        from types import SimpleNamespace
        migration.backfill_copies(apps, SimpleNamespace(connection=connection))
        self.job.refresh_from_db()
        self.assertEqual((self.job.actual_copies, self.job.copies, self.job.estimated_price), (1, 1, 20))

    def test_page_count_correction_remains_available_with_audit_and_deadline(self):
        from business.models import AuditLog
        self.submit('complete_job', 1)
        self.submit('adjust_job', 1, pages_per_copy=8, reason='Only eight pages were printed')
        self.job.refresh_from_db()
        self.assertEqual((self.job.document_page_count, self.job.billable_pages, self.job.estimated_price), (10, 8, 16))
        event = AuditLog.objects.get(action='JOB_PRINT_DETAILS_ADJUSTED', object_uuid=str(self.job.uuid))
        self.assertEqual((event.metadata['previous_physical_pages'], event.metadata['physical_pages']), (10, 8))
        self.submit('adjust_job', 3)
        self.job.refresh_from_db()
        self.assertEqual((self.job.copies, self.job.actual_copies, self.job.billable_pages, self.job.estimated_price), (1, 3, 24, 48))

    def test_failed_deletion_does_not_record_completion_or_quantities(self):
        from unittest.mock import patch
        from business.models import AuditLog
        with patch('printing.services.delete_preview_artifacts', return_value=False):
            self.submit('complete_job', 3)
        self.job.refresh_from_db()
        self.assertEqual((self.job.status, self.job.actual_copies, self.job.billable_pages), ('PENDING', None, 10))
        self.assertFalse(AuditLog.objects.filter(action='JOB_COMPLETED', object_uuid=str(self.job.uuid)).exists())

    def test_unknown_historical_values_are_visible_without_inventing_totals(self):
        PrintJob.objects.filter(pk=self.job.pk).update(status='COMPLETED', printed_at=timezone.now(),
            document_page_count=None, billable_pages=None, rate_per_page=None, estimated_price=None)
        report = self.client.get(reverse('business:analytics')).context['report']
        self.assertEqual((report['totals']['pages'], report['totals']['earnings'], report['totals']['unknown_pages'], report['totals']['unpriced']), (0, 0, 1, 1))
        self.submit('adjust_job', 2, pages_per_copy=5)
        self.job.refresh_from_db()
        self.assertEqual((self.job.actual_copies, self.job.billable_pages, self.job.estimated_price), (2, 10, 20))
