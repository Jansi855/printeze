from unittest.mock import patch
from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from printing.models import PrintJob, Shop
from printing.services import ShopUnavailable, create_print_jobs
from .models import AuditLog, BusinessProfile, QRDesign
from .qr_poster import make_qr_image, public_upload_url
from .services import transition_shop

User = get_user_model()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PlatformDashboardTests(TestCase):
    password = "Correct-Horse-Battery-72!"

    def setUp(self):
        self.root = User.objects.create_superuser("platform-root", "root@example.com", self.password)
        self.owner = User.objects.create_user("owner@example.com", email="owner@example.com", password=self.password, first_name="Anita")
        BusinessProfile.objects.create(user=self.owner, phone="9876543210", terms_accepted_at=timezone.now())
        self.pending = Shop.objects.create(
            owner=self.owner, name="Pending Prints", slug="pending-prints", city="Pune",
            status=Shop.Status.PENDING_APPROVAL, is_active=False, accepting_jobs=False, submitted_at=timezone.now(),
        )
        self.active = Shop.objects.create(name="Main Library", slug="main-library", city="Delhi")
        PrintJob.objects.create(
            request_code="4821", customer_name="Ravi", shop=self.active, original_filename="assignment.pdf",
            file_type="pdf", file_size=100, status=PrintJob.Status.COMPLETED, expires_at=timezone.now(),
        )

    def platform_routes(self):
        return [
            reverse("platform:dashboard"), reverse("platform:shops"), reverse("platform:approvals"),
            reverse("platform:reports"), reverse("platform:shop_detail", args=[self.pending.uuid]),
            reverse("platform:shop_qr", args=[self.pending.uuid]), reverse("platform:site_settings"),
        ]

    def test_platform_routes_are_superuser_only(self):
        for url in self.platform_routes():
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("login"), response.url)
        self.client.force_login(self.owner)
        for url in self.platform_routes():
            self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.root)
        for url in self.platform_routes():
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_superuser_login_redirects_to_platform_not_django_admin(self):
        response = self.client.post(reverse("login"), {"username": self.root.email, "password": self.password})
        self.assertRedirects(response, reverse("platform:dashboard"))
        self.assertNotEqual(response.url, reverse("admin:index"))

    def test_platform_navigation_is_shared_and_marks_only_current_section(self):
        self.client.force_login(self.root)
        expected_links = (
            "Platform Dashboard", "Shops", "Approvals", "Reports", "Site Settings", "Visit Website", "Logout",
        )
        for url in self.platform_routes():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn('class="platform-header"', html)
                self.assertNotIn('class="dashboard-navbar"', html)
                self.assertIn(
                    f'<a class="brand brand-inverse" href="{reverse("home")}" aria-label="Go to Printeze homepage">',
                    html,
                )
                self.assertIn(
                    f'<a class="platform-website" href="{reverse("home")}">Visit Website</a>',
                    html,
                )
                self.assertIn('action="/logout/"', html)
                for label in expected_links:
                    self.assertIn(label, html)
                self.assertEqual(html.count('aria-current="page"'), 1)

    def test_platform_website_links_keep_superuser_session_and_logout_still_ends_it(self):
        self.client.force_login(self.root)
        platform_url = reverse("platform:dashboard")
        website_url = reverse("home")

        dashboard = self.client.get(platform_url)
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, f'href="{website_url}">Visit Website</a>')
        self.assertTrue(dashboard.wsgi_request.user.is_authenticated)

        homepage = self.client.get(website_url)
        self.assertEqual(homepage.status_code, 200)
        self.assertTrue(homepage.wsgi_request.user.is_authenticated)

        returned = self.client.get(platform_url)
        self.assertEqual(returned.status_code, 200)
        self.assertTrue(returned.wsgi_request.user.is_authenticated)

        logged_out = self.client.post(reverse("logout"))
        self.assertEqual(logged_out.status_code, 302)
        self.assertFalse(logged_out.wsgi_request.user.is_authenticated)
        anonymous_dashboard = self.client.get(platform_url)
        self.assertRedirects(anonymous_dashboard, f"{reverse('login')}?next={platform_url}")

    def test_shopkeeper_login_routes_to_dashboard_or_status_page(self):
        cases = [
            (Shop.Status.PENDING_APPROVAL, "Pending approval"),
            (Shop.Status.ACTIVE, "Run your print counter"),
            (Shop.Status.SUSPENDED, "Store temporarily unavailable"),
            (Shop.Status.REJECTED, "Your store requires changes"),
        ]
        for index, (status, expected) in enumerate(cases):
            email = f"status-{index}@example.com"
            user = User.objects.create_user(email, email=email, password=self.password)
            Shop.objects.create(
                owner=user, name=f"Status Shop {index}", slug=f"status-shop-{index}", status=status,
                is_active=status == Shop.Status.ACTIVE, accepting_jobs=status == Shop.Status.ACTIVE,
                rejection_reason="Please update the address." if status == Shop.Status.REJECTED else "",
            )
            client = Client()
            response = client.post(reverse("login"), {"username": user.username, "password": self.password})
            self.assertRedirects(response, reverse("business:dashboard"))
            self.assertContains(client.get(reverse("business:dashboard")), expected)

    def test_platform_overview_counts_pending_and_reports(self):
        self.client.force_login(self.root)
        response = self.client.get(reverse("platform:dashboard"))
        self.assertEqual(response.context["shop_stats"], {"total": 2, "pending": 1, "active": 1, "suspended": 0})
        self.assertEqual(response.context["job_stats"]["total"], 1)
        self.assertContains(response, self.pending.name)
        reports = self.client.get(reverse("platform:reports"))
        self.assertContains(reports, self.active.name)
        self.assertContains(reports, "Completed")
        self.assertNotContains(reports, "assignment.pdf")

    def test_platform_ui_uses_aggregate_counts_without_customer_details(self):
        PrintJob.objects.filter(shop=self.active).update(printed_at=timezone.now())
        self.client.force_login(self.root)

        dashboard = self.client.get(reverse("platform:dashboard"))
        self.assertContains(dashboard, "Platform-wide Print Activity")
        self.assertContains(dashboard, "Quick Actions")
        self.assertEqual(sum(day["count"] for day in dashboard.context["activity_days"]), 1)
        self.assertEqual(len(dashboard.context["activity_days"]), 7)
        self.assertNotContains(dashboard, "assignment.pdf")
        self.assertNotContains(dashboard, "Ravi")

        shops = self.client.get(reverse("platform:shops"))
        self.assertContains(shops, "<h1>Shops</h1>", html=True)
        self.assertEqual(next(shop.total_jobs for shop in shops.context["shops"] if shop.pk == self.active.pk), 1)
        self.assertNotContains(shops, "assignment.pdf")

        detail = self.client.get(reverse("platform:shop_detail", args=[self.active.uuid]))
        self.assertEqual(detail.context["activity"]["week"], 1)
        self.assertContains(detail, "Owner Information")
        self.assertContains(detail, "Shop Information")
        self.assertNotContains(detail, "assignment.pdf")

    def test_shop_search_status_filter_and_detail(self):
        self.client.force_login(self.root)
        searched = self.client.get(reverse("platform:shops"), {"q": "Anita"})
        self.assertContains(searched, self.pending.name)
        self.assertNotContains(searched, self.active.name)
        filtered = self.client.get(reverse("platform:shops"), {"status": Shop.Status.ACTIVE})
        self.assertContains(filtered, self.active.name)
        self.assertNotContains(filtered, self.pending.name)
        detail = self.client.get(reverse("platform:shop_detail", args=[self.pending.uuid]))
        self.assertContains(detail, self.owner.email)
        self.assertContains(detail, "9876543210")
        self.assertNotContains(detail, self.owner.password)
        self.assertNotContains(detail, reverse("platform:shop_qr", args=[self.pending.uuid]))

    def test_superuser_can_manage_qr_for_shops_in_every_status(self):
        self.client.force_login(self.root)
        shops = [self.active, self.pending]
        for status in (Shop.Status.SUSPENDED, Shop.Status.REJECTED):
            shops.append(Shop.objects.create(
                name=f"{status.title()} Prints",
                slug=f"{status.lower()}-prints",
                status=status,
                is_active=False,
                accepting_jobs=False,
            ))
        for shop in shops:
            with self.subTest(status=shop.status):
                response = self.client.get(reverse("platform:shop_qr", args=[shop.uuid]))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, shop.name)
                self.assertContains(response, 'id="qr-customization-panel" aria-label="Customize QR" hidden')
                self.assertContains(response, f"shop={shop.uuid}")

    def test_revisiting_platform_qr_keeps_the_existing_qr_identity(self):
        self.client.force_login(self.root)
        url = reverse("platform:shop_qr", args=[self.active.uuid])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.active.refresh_from_db()
        generated_at = self.active.qr_generated_at
        design_id = QRDesign.objects.get(shop=self.active).pk

        response = self.client.get(url)
        self.active.refresh_from_db()
        self.assertEqual(self.active.qr_generated_at, generated_at)
        self.assertEqual(QRDesign.objects.get(shop=self.active).pk, design_id)
        self.assertContains(response, "QR Preview")
        self.assertContains(response, "QR Actions")

    def test_platform_qr_management_denies_anonymous_and_shopkeepers(self):
        manage_url = reverse("platform:shop_qr", args=[self.active.uuid])
        anonymous = self.client.get(manage_url)
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn(reverse("login"), anonymous.url)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(manage_url).status_code, 403)

    def test_superuser_qr_save_is_shared_with_shopkeeper(self):
        self.client.force_login(self.root)
        save_url = f'{reverse("business:qr_design_save")}?shop={self.pending.uuid}'
        response = self.client.post(save_url, {
            "qr_foreground_color": "#1D4ED8",
            "poster_background_style": "gradient",
            "show_center_logo": "true",
            "corner_style": "circle",
            "show_shop_name": "true",
        })
        self.assertEqual(response.status_code, 200)
        design = QRDesign.objects.get(shop=self.pending)
        self.assertEqual(design.qr_foreground_color, "#1D4ED8")

        self.pending.status = Shop.Status.ACTIVE
        self.pending.is_active = True
        self.pending.accepting_jobs = True
        self.pending.save(update_fields=["status", "is_active", "accepting_jobs"])
        self.client.force_login(self.owner)
        page = self.client.get(reverse("business:qr"))
        self.assertEqual(page.context["design"]["qr_foreground_color"], "#1D4ED8")

    def test_superuser_can_reset_selected_pending_shop_design(self):
        QRDesign.objects.create(
            shop=self.pending,
            qr_foreground_color="#1D4ED8",
            poster_background_style=QRDesign.BackgroundStyle.GRADIENT,
            show_center_logo=False,
            corner_style=QRDesign.CornerStyle.CIRCLE,
            show_shop_name=False,
        )
        self.client.force_login(self.root)

        response = self.client.post(
            f'{reverse("business:qr_design_reset")}?shop={self.pending.uuid}'
        )

        self.assertEqual(response.status_code, 200)
        design = QRDesign.objects.get(shop=self.pending)
        self.assertEqual(design.qr_foreground_color, QRDesign.DEFAULT_QR_COLOR)
        self.assertEqual(design.poster_background_style, QRDesign.BackgroundStyle.SOFT_GREEN)
        self.assertTrue(design.show_center_logo)
        self.assertEqual(design.corner_style, QRDesign.CornerStyle.ROUNDED)
        self.assertTrue(design.show_shop_name)

    def test_superuser_can_download_and_print_selected_shop_poster(self):
        self.client.force_login(self.root)
        shop_query = {"shop": str(self.pending.uuid)}
        download = self.client.get(reverse("business:qr_poster_image"), shop_query)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "image/png")
        self.assertIn(f"printeze-{self.pending.slug}-qr-poster.png", download["Content-Disposition"])
        printed = self.client.get(reverse("business:qr_poster"), shop_query)
        self.assertEqual(printed.status_code, 200)
        self.assertContains(printed, f"shop={self.pending.uuid}")

    def test_shopkeeper_cannot_select_another_shop_for_poster_download(self):
        self.pending.status = Shop.Status.ACTIVE
        self.pending.is_active = True
        self.pending.save(update_fields=["status", "is_active"])
        self.client.force_login(self.owner)
        response = self.client.get(
            reverse("business:qr_poster_image"),
            {"shop": str(self.active.uuid)},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.pending.slug, response["Content-Disposition"])
        self.assertNotIn(self.active.slug, response["Content-Disposition"])

    def test_superuser_customization_preserves_selected_shop_qr_destination(self):
        destination = public_upload_url(self.pending)
        self.client.force_login(self.root)
        self.client.post(
            f'{reverse("business:qr_design_save")}?shop={self.pending.uuid}',
            {
                "qr_foreground_color": "#B91C1C",
                "poster_background_style": "white",
                "show_center_logo": "true",
                "corner_style": "rounded",
                "show_shop_name": "true",
            },
        )
        with patch("business.qr_poster.make_qr_image", wraps=make_qr_image) as qr_builder:
            response = self.client.get(
                reverse("business:qr_poster_preview"),
                {"shop": str(self.pending.uuid)},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(qr_builder.call_args.args[0], destination)
        self.pending.refresh_from_db()
        self.assertEqual(public_upload_url(self.pending), destination)

    def test_platform_lifecycle_actions_require_post_and_validate_transitions(self):
        self.client.force_login(self.root)
        approve = reverse("platform:approve_shop", args=[self.pending.uuid])
        self.assertEqual(self.client.get(approve).status_code, 405)
        self.client.post(approve)
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.ACTIVE)
        self.assertTrue(self.pending.is_active)

        self.client.post(reverse("platform:suspend_shop", args=[self.pending.uuid]))
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.SUSPENDED)
        self.assertFalse(self.pending.accepting_jobs)
        self.assertContains(self.client.get(reverse("printing:shop_upload", args=[self.pending.slug])), "currently unavailable")
        stable_uuid = self.pending.uuid
        self.client.post(reverse("platform:reactivate_shop", args=[self.pending.uuid]))
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.ACTIVE)
        self.assertEqual(self.pending.uuid, stable_uuid)
        self.assertEqual(self.client.get(reverse("printing:shop_upload", args=[self.pending.slug])).status_code, 200)

        invalid = self.client.post(reverse("platform:approve_shop", args=[self.pending.uuid]), follow=True)
        self.assertContains(invalid, "This store is already active.")
        self.assertEqual(self.pending.status, Shop.Status.ACTIVE)

    def test_approval_saves_metadata_audit_and_redirects(self):
        self.client.force_login(self.root)

        response = self.client.post(reverse("platform:approve_shop", args=[self.pending.uuid]))

        self.assertRedirects(
            response,
            reverse("platform:shop_detail", args=[self.pending.uuid]),
            fetch_redirect_response=False,
        )
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.ACTIVE)
        self.assertTrue(self.pending.is_active)
        self.assertTrue(self.pending.accepting_jobs)
        self.assertEqual(self.pending.reviewed_by, self.root)
        self.assertIsNotNone(self.pending.reviewed_at)
        self.assertTrue(
            AuditLog.objects.filter(
                actor=self.root,
                shop=self.pending,
                action="SHOP_APPROVED",
                object_uuid=str(self.pending.uuid),
            ).exists()
        )

    def test_shop_row_lock_does_not_join_nullable_owner(self):
        with CaptureQueriesContext(connection) as queries:
            transition_shop(
                actor=self.root,
                shop=self.pending,
                target_status=Shop.Status.ACTIVE,
            )

        shop_selects = [
            query["sql"]
            for query in queries.captured_queries
            if query["sql"].lstrip().upper().startswith("SELECT")
            and "printing_shop" in query["sql"]
        ]
        self.assertEqual(len(shop_selects), 1)
        self.assertNotIn("JOIN", shop_selects[0].upper())

    def test_optional_email_failure_does_not_break_approval(self):
        self.client.force_login(self.root)
        with patch("business.services.send_mail", side_effect=OSError("SMTP unavailable")):
            with self.assertLogs("business.services", level="ERROR") as logs:
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(
                        reverse("platform:approve_shop", args=[self.pending.uuid]),
                        follow=True,
                    )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Store approved successfully.")
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.ACTIVE)
        self.assertTrue(AuditLog.objects.filter(shop=self.pending, action="SHOP_APPROVED").exists())
        self.assertIn("Optional shop status email failed after commit", logs.output[0])

    def test_required_audit_failure_rolls_back_approval(self):
        self.client.force_login(self.root)
        with patch("business.services.audit", side_effect=RuntimeError("audit insert failed")):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse("platform:approve_shop", args=[self.pending.uuid]))

        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.PENDING_APPROVAL)
        self.assertFalse(self.pending.is_active)
        self.assertFalse(self.pending.accepting_jobs)

    def test_rejected_store_cannot_be_approved(self):
        self.pending.status = Shop.Status.REJECTED
        self.pending.rejection_reason = "The address needs correction."
        self.pending.save(update_fields=["status", "rejection_reason"])
        self.client.force_login(self.root)

        response = self.client.post(
            reverse("platform:approve_shop", args=[self.pending.uuid]),
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Rejected stores cannot be changed to Active.")
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.REJECTED)
        self.assertFalse(AuditLog.objects.filter(shop=self.pending, action="SHOP_APPROVED").exists())

    def test_rejection_requires_safe_reason(self):
        self.client.force_login(self.root)
        reject = reverse("platform:reject_shop", args=[self.pending.uuid])
        response = self.client.post(reject, follow=True)
        self.assertContains(response, "Enter a safe reason")
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.PENDING_APPROVAL)
        self.client.post(reject, {"rejection_reason": "Please confirm the complete address."})
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.REJECTED)
        self.assertEqual(self.pending.rejection_reason, "Please confirm the complete address.")
        self.assertFalse(self.pending.is_active)

    def test_non_superusers_cannot_post_platform_actions(self):
        staff = User.objects.create_user("staff", password=self.password, is_staff=True)
        for user in (self.owner, staff):
            self.client.force_login(user)
            response = self.client.post(reverse("platform:approve_shop", args=[self.pending.uuid]))
            self.assertEqual(response.status_code, 403)
            self.pending.refresh_from_db()
            self.assertEqual(self.pending.status, Shop.Status.PENDING_APPROVAL)

    def test_anonymous_user_cannot_approve(self):
        response = self.client.post(reverse("platform:approve_shop", args=[self.pending.uuid]))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.PENDING_APPROVAL)

    def test_platform_actions_preserve_csrf(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.root)
        approve = reverse("platform:approve_shop", args=[self.pending.uuid])
        self.assertEqual(csrf_client.post(approve).status_code, 403)
        page = csrf_client.get(reverse("platform:shop_detail", args=[self.pending.uuid]))
        token = page.cookies["csrftoken"].value
        self.assertEqual(csrf_client.post(approve, {"csrfmiddlewaretoken": token}, HTTP_X_CSRFTOKEN=token).status_code, 302)

    def test_role_specific_navigation(self):
        anonymous = self.client.get(reverse("home")).content.decode()
        self.assertIn("Register Your Shop", anonymous)
        self.assertNotIn("Platform Dashboard", anonymous)
        self.client.force_login(self.owner)
        pending_nav = self.client.get(reverse("home")).content.decode()
        self.assertIn("Dashboard", pending_nav)
        for label in ("Queue", "QR", "Platform Dashboard"):
            self.assertNotIn(f">{label}<", pending_nav)
        self.pending.status = Shop.Status.ACTIVE
        self.pending.is_active = True
        self.pending.save(update_fields=["status", "is_active"])
        active_nav = self.client.get(reverse("home")).content.decode()
        for label in ("Dashboard", "Queue", "QR", "Reports", "Logout"):
            self.assertIn(label, active_nav)
        self.assertNotIn("admin/", active_nav)
        self.client.force_login(self.root)
        platform_nav = self.client.get(reverse("home")).content.decode()
        for label in ("Platform Dashboard", "Shops", "Approvals", "Reports", "Logout"):
            self.assertIn(label, platform_nav)
        self.assertNotIn("Register Your Shop", platform_nav)
        self.assertNotIn("admin/", platform_nav)

    def _completed_job(self, shop, when, code):
        job = PrintJob.objects.create(
            request_code=code, customer_name="PRIVATE CUSTOMER", shop=shop,
            original_filename="sensitive-filename.pdf", document="printjobs/private/document.pdf",
            file_type="pdf", file_size=100, comment="PRIVATE COMMENT",
            request_metadata=[{"answer": "PRIVATE METADATA"}],
            estimated_price=Decimal("999.00"), status=PrintJob.Status.COMPLETED,
            expires_at=timezone.now(), printed_at=when,
        )
        PrintJob.objects.filter(pk=job.pk).update(created_at=when)
        return job

    def test_platform_reports_filter_completed_counts_by_period_and_shop(self):
        today = timezone.localdate()
        year = today.year - 1
        first = timezone.make_aware(datetime.combine(date(year, 4, 15), time.min))
        second = timezone.make_aware(datetime.combine(date(year, 4, 16), time(23, 59)))
        current = timezone.make_aware(datetime.combine(today, time(12, 0)))
        self._completed_job(self.active, first, "8301")
        self._completed_job(self.pending, second, "8302")
        self._completed_job(self.active, current, "8303")
        self._completed_job(self.pending, current, "8304")
        self.client.force_login(self.root)
        periods = (
            ({"period": "today"}, 2, 1),
            ({"period": "day", "date": f"{year}-04-15"}, 1, 1),
            ({"period": "range", "start_date": f"{year}-04-15", "end_date": f"{year}-04-16"}, 2, 1),
            ({"period": "month", "month": "4", "year": str(year)}, 2, 1),
            ({"period": "year", "year": str(year)}, 2, 1),
        )
        for params, platform_count, shop_count in periods:
            with self.subTest(params=params):
                platform = self.client.get(reverse("platform:reports"), params)
                self.assertEqual(platform.status_code, 200)
                self.assertEqual(platform.context["report"]["completed"], platform_count)
                self.assertEqual(sum(row["count"] for row in platform.context["report"]["breakdown"]), platform_count)
                scoped = self.client.get(reverse("platform:reports"), {**params, "shop": str(self.active.uuid)})
                self.assertEqual(scoped.status_code, 200)
                self.assertEqual(scoped.context["report"]["completed"], shop_count)
                self.assertEqual(scoped.context["report"]["breakdown"], [])
        empty = self.client.get(reverse("platform:reports"), {"period": "year", "year": "2010"})
        self.assertContains(empty, "No print activity found")
        self.assertEqual(self.client.get(reverse("platform:reports"), {"period": "today", "shop": "invalid"}).status_code, 400)

    def test_report_period_fields_are_contextual_before_javascript_runs(self):
        self.client.force_login(self.root)
        cases = (
            ({"period": "today"}, set()),
            ({"period": "day", "date": "2026-09-27"}, {"day"}),
            ({"period": "range", "start_date": "2026-09-20", "end_date": "2026-09-27"}, {"range"}),
            ({"period": "month", "month": "9", "year": "2026"}, {"month", "month year"}),
            ({"period": "year", "year": "2026"}, {"month year"}),
        )
        for params, visible in cases:
            with self.subTest(period=params["period"]):
                html = self.client.get(reverse("platform:reports"), params).content.decode()
                for name in ("day", "range", "month", "month year"):
                    marker = f'data-period-field="{name}"'
                    self.assertIn(marker, html)
                    self.assertIn(marker + (" hidden" if name not in visible else ">"), html)

    def test_shop_detail_contextual_status_and_delete_confirmation_link(self):
        self.client.force_login(self.root)
        response = self.client.get(reverse("platform:shop_detail", args=[self.active.uuid]))
        self.assertContains(response, f'<div class="platform-shop-heading"><h1>{self.active.name}</h1><span class="status status-active">Active</span></div>', html=True)
        self.assertContains(response, 'class="button platform-button-danger button-wide"')
        self.assertContains(response, reverse("platform:delete_shop", args=[self.active.uuid]))
        self.assertContains(response, "Suspend shop")
        self.assertNotContains(response, "Reactivate shop")

        self.active.status = Shop.Status.SUSPENDED
        self.active.save(update_fields=["status"])
        response = self.client.get(reverse("platform:shop_detail", args=[self.active.uuid]))
        self.assertContains(response, "Reactivate shop")
        self.assertNotContains(response, "Suspend shop")

    def test_site_settings_groups_fields_and_styles_validation_errors(self):
        self.client.force_login(self.root)
        url = reverse("platform:site_settings")
        page = self.client.get(url)
        self.assertContains(page, 'class="platform-panel platform-settings-card"')
        self.assertContains(page, 'data-field="youtube_url"')
        self.assertContains(page, 'data-field="about_content"')
        self.assertContains(page, 'href="#settings-section-2"')

        invalid = self.client.post(url, {"youtube_url": "not-a-url"})
        self.assertEqual(invalid.status_code, 200)
        self.assertContains(invalid, 'class="form-group platform-field has-error" data-field="youtube_url"')
        self.assertContains(invalid, "Enter a valid URL")

    def test_platform_views_exclude_customer_and_financial_fields(self):
        when = timezone.make_aware(datetime.combine(timezone.localdate(), time(12, 0)))
        job = self._completed_job(self.active, when, "8401")
        self.client.force_login(self.root)
        pages = (
            reverse("platform:dashboard"),
            reverse("platform:shop_detail", args=[self.active.uuid]),
            reverse("platform:reports"),
            f'{reverse("platform:reports")}?shop={self.active.uuid}&period=today',
        )
        for page in pages:
            with self.subTest(page=page):
                response = self.client.get(page)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                for secret in (job.customer_name, job.original_filename, job.comment, "PRIVATE METADATA", "999.00"):
                    self.assertNotIn(secret, html)
                self.assertNotIn('class="dashboard-navbar"', html)
        report = self.client.get(reverse("platform:reports"))
        self.assertEqual(set(report.context["report"]), {"period", "scope", "requests", "completed", "breakdown"})

    def test_superuser_operational_routes_are_denied_without_affecting_owner(self):
        job = self._completed_job(self.active, timezone.now(), "8501")
        self.client.force_login(self.root)
        for route, args in (
            ("staff_dashboard:jobs", []), ("staff_dashboard:jobs_fragment", []),
            ("staff_dashboard:jobs_updates", []), ("staff_dashboard:job_detail", [job.uuid]),
            ("staff_dashboard:preview", [job.uuid]), ("staff_dashboard:preview_page", [job.uuid, 1]),
            ("staff_dashboard:print_page", [job.uuid]), ("staff_dashboard:print_page_asset", [job.uuid, 1]),
            ("business:dashboard_jobs_fragment", []), ("business:analytics", []),
            ("business:analytics_csv", []), ("business:analytics_pdf", []),
            ("business:settings", []), ("business:activity", []),
        ):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(reverse(route, args=args), {"shop": str(self.active.uuid)}).status_code, 403)
        for route in ("staff_dashboard:mark_printing", "staff_dashboard:update_job_price", "staff_dashboard:complete_job", "staff_dashboard:cancel_job"):
            with self.subTest(route=route):
                self.assertEqual(self.client.post(reverse(route, args=[job.uuid]), {"shop": str(self.active.uuid)}).status_code, 403)
        self.assertEqual(self.client.get(reverse("platform:reports")).status_code, 200)
        self.client.force_login(self.owner)
        self.pending.status = Shop.Status.ACTIVE
        self.pending.is_active = True
        self.pending.save(update_fields=["status", "is_active"])
        self.assertEqual(self.client.get(reverse("staff_dashboard:jobs")).status_code, 200)

    def test_delete_shop_requires_name_and_archives_protected_records(self):
        self.client.force_login(self.root)
        protected = reverse("platform:delete_shop", args=[self.active.uuid])
        self.assertContains(self.client.get(protected), self.active.name)
        self.assertEqual(self.client.post(protected, {"confirm_name": "wrong"}).status_code, 200)
        self.assertTrue(Shop.objects.filter(pk=self.active.pk).exists())
        self.assertEqual(self.client.post(protected, {"confirm_name": self.active.name.upper()}).status_code, 200)
        self.assertEqual(self.client.post(protected, {"confirm_name": self.active.name}).status_code, 302)
        self.active.refresh_from_db()
        self.assertEqual(self.active.status, Shop.Status.ARCHIVED)
        self.assertFalse(self.active.is_active)
        self.assertFalse(self.active.accepting_jobs)
        self.assertTrue(Shop.objects.filter(pk=self.active.pk).exists())
        self.assertEqual(PrintJob.objects.filter(shop=self.active).count(), 1)
        self.assertTrue(AuditLog.objects.filter(shop=self.active, action="SHOP_ARCHIVED", actor=self.root).exists())
        empty = Shop.objects.create(name="Empty application", slug="empty-application", status=Shop.Status.PENDING_APPROVAL, is_active=False, accepting_jobs=False)
        self.assertEqual(self.client.post(reverse("platform:delete_shop", args=[empty.uuid]), {"confirm_name": "empty application"}).status_code, 200)
        self.assertTrue(Shop.objects.filter(pk=empty.pk).exists())
        response = self.client.post(reverse("platform:delete_shop", args=[empty.uuid]), {"confirm_name": empty.name})
        self.assertRedirects(response, reverse("platform:shops"))
        self.assertFalse(Shop.objects.filter(pk=empty.pk).exists())
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(protected).status_code, 403)

    def test_archived_shop_keeps_reports_and_rejects_old_qr_and_operations(self):
        when = timezone.make_aware(datetime.combine(date(timezone.localdate().year - 1, 4, 15), time(12, 0)))
        self._completed_job(self.active, when, "9301")
        self._completed_job(self.pending, when, "9302")
        report_url = reverse("platform:reports")
        filters = {"period": "year", "year": str(when.year)}
        self.client.force_login(self.root)
        before = self.client.get(report_url, filters).context["report"]
        scoped_before = self.client.get(report_url, {**filters, "shop": str(self.active.uuid)}).context["report"]
        original_uuid = self.active.uuid
        original_slug = self.active.slug
        self.client.get(reverse("platform:shop_qr", args=[self.active.uuid]))
        self.active.refresh_from_db()
        original_qr_time = self.active.qr_generated_at

        response = self.client.post(reverse("platform:delete_shop", args=[self.active.uuid]), {"confirm_name": self.active.name})
        self.assertRedirects(response, reverse("platform:shops"))
        self.active.refresh_from_db()
        self.assertEqual((self.active.uuid, self.active.slug, self.active.qr_generated_at), (original_uuid, original_slug, original_qr_time))
        self.assertTrue(QRDesign.objects.filter(shop=self.active).exists())
        self.assertEqual(PrintJob.objects.filter(shop=self.active).count(), 2)
        after = self.client.get(report_url, filters)
        self.assertEqual(after.context["report"]["completed"], before["completed"])
        self.assertContains(after, "Main Library (Deleted)")
        self.assertNotContains(after, "PRIVATE CUSTOMER")
        self.assertNotContains(after, "sensitive-filename.pdf")
        scoped = self.client.get(report_url, {**filters, "shop": str(self.active.uuid)})
        self.assertEqual(scoped.context["report"]["completed"], scoped_before["completed"])
        self.assertContains(scoped, "Main Library (Deleted)")
        self.assertNotContains(scoped, "PRIVATE CUSTOMER")
        self.assertNotContains(scoped, "sensitive-filename.pdf")
        for period_params in (
            {"period": "day", "date": when.date().isoformat()},
            {"period": "range", "start_date": when.date().isoformat(), "end_date": when.date().isoformat()},
            {"period": "month", "month": str(when.month), "year": str(when.year)},
        ):
            with self.subTest(period=period_params["period"]):
                historical = self.client.get(report_url, period_params)
                self.assertEqual(historical.context["report"]["completed"], 2)
                self.assertContains(historical, "Main Library (Deleted)")
        self.assertContains(self.client.get(reverse("platform:shops"), {"status": "ARCHIVED"}), "Main Library")
        self.assertNotContains(self.client.get(reverse("platform:shops")), "Main Library")
        detail = self.client.get(reverse("platform:shop_detail", args=[self.active.uuid]))
        self.assertContains(detail, "Historical Print Activity")
        self.assertContains(detail, "platform-detail-grid-archived")
        self.assertNotContains(detail, "platform-detail-aside")
        self.assertNotContains(detail, "Print capabilities")
        self.assertNotContains(detail, "Manage QR")
        self.assertNotContains(detail, "Reactivate shop")
        self.assertNotContains(detail, "Delete shop")
        self.assertEqual(self.client.get(reverse("platform:shop_qr", args=[self.active.uuid])).status_code, 404)
        shop_admin = admin.site._registry[Shop]
        self.assertIn("status", shop_admin.readonly_fields)
        self.assertFalse(shop_admin.has_change_permission(
            self.client.get(reverse("platform:shops")).wsgi_request, self.active,
        ))
        self.assertEqual(self.client.post(reverse("platform:reactivate_shop", args=[self.active.uuid])).status_code, 302)
        self.active.refresh_from_db()
        self.assertEqual(self.active.status, Shop.Status.ARCHIVED)
        upload_url = reverse("printing:shop_upload", args=[original_slug])
        self.assertContains(self.client.get(upload_url), "no longer available on Printeze")
        self.assertContains(self.client.post(upload_url), "no longer available on Printeze")
        self.assertEqual(PrintJob.objects.filter(shop=self.active).count(), 2)
        stale_form = SimpleNamespace(
            cleaned_data={key: None for key in (
                "customer_name", "color_mode", "copies", "paper_size", "print_side",
                "page_range", "orientation", "comment",
            )},
            request_metadata=[], documents=[],
        )
        with self.assertRaises(ShopUnavailable):
            create_print_jobs(form=stale_form, shop=self.active)

    def test_pending_shop_with_history_is_archived_instead_of_hard_deleted(self):
        PrintJob.objects.create(request_code="9303", customer_name="Test", shop=self.pending,
                                original_filename="sample.pdf", file_type="pdf", file_size=100,
                                status=PrintJob.Status.COMPLETED, expires_at=timezone.now())
        self.client.force_login(self.root)
        self.client.post(reverse("platform:delete_shop", args=[self.pending.uuid]), {"confirm_name": self.pending.name})
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.ARCHIVED)
        self.assertEqual(PrintJob.objects.filter(shop=self.pending).count(), 1)
        self.assertTrue(User.objects.filter(pk=self.owner.pk).exists())
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse("business:dashboard")), "Store no longer available")
        for route in ("business:settings", "business:qr", "business:analytics", "staff_dashboard:jobs"):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(reverse(route)).status_code, 403)

    def test_audited_pending_application_and_empty_active_shop_are_archived(self):
        AuditLog.objects.create(actor=self.root, shop=self.pending, action="APPLICATION_REVIEWED")
        empty_active = Shop.objects.create(name="Unused active shop", slug="unused-active-shop")
        self.client.force_login(self.root)
        for shop in (self.pending, empty_active):
            with self.subTest(shop=shop.name):
                self.client.post(reverse("platform:delete_shop", args=[shop.uuid]), {"confirm_name": shop.name})
                shop.refresh_from_db()
                self.assertEqual(shop.status, Shop.Status.ARCHIVED)
                self.assertFalse(shop.is_active)
                self.assertFalse(shop.accepting_jobs)
                self.assertTrue(AuditLog.objects.filter(shop=shop, action="SHOP_ARCHIVED").exists())

    def test_archive_failure_rolls_back_and_shows_safe_error(self):
        self.client.force_login(self.root)
        with patch("business.services.audit", side_effect=RuntimeError("audit unavailable")):
            with self.assertLogs("business.platform_views", level="ERROR"):
                response = self.client.post(
                    reverse("platform:delete_shop", args=[self.active.uuid]),
                    {"confirm_name": self.active.name},
                )
        self.assertContains(response, "No records were changed")
        self.assertNotContains(response, "audit unavailable")
        self.active.refresh_from_db()
        self.assertEqual(self.active.status, Shop.Status.ACTIVE)
        self.assertEqual(PrintJob.objects.filter(shop=self.active).count(), 1)

    def test_admin_cannot_bypass_private_job_routes_or_shop_delete_confirmation(self):
        self.assertNotIn(PrintJob, admin.site._registry)
        self.client.force_login(self.root)
        shop_admin = admin.site._registry[Shop]
        self.assertFalse(shop_admin.has_delete_permission(self.client.get(reverse("platform:shops")).wsgi_request, self.active))
        self.assertEqual(self.client.get(reverse("platform:reports"), {"shop": str(self.active.uuid)}).status_code, 200)
