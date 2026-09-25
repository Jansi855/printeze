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
            "✓ Done",
        )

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
