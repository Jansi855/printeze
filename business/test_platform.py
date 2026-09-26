from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from printing.models import PrintJob, Shop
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
            "Platform Dashboard", "Shops", "Approvals", "Reports", "Site Settings", "Logout",
        )
        for url in self.platform_routes():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn('class="platform-header"', html)
                self.assertNotIn('class="dashboard-navbar"', html)
                for label in expected_links:
                    self.assertIn(label, html)
                self.assertEqual(html.count('aria-current="page"'), 1)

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
        self.assertContains(detail, reverse("platform:shop_qr", args=[self.pending.uuid]))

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
        self.client.post(reverse("platform:reactivate_shop", args=[self.pending.uuid]))
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status, Shop.Status.ACTIVE)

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
