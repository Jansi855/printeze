import csv
import io
import re
from decimal import Decimal
import pymupdf
from datetime import datetime, timedelta
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from printing.models import (
    PrintJob,
    Shop,
    ShopPricingTier,
    ShopRequestField,
    StaffProfile,
)
from .models import AuditLog, BusinessProfile, ShopMembership, StaffInvitation

User = get_user_model()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class BusinessPlatformTests(TestCase):
    password = "Correct-Horse-Battery-72!"

    def register(self, email="owner@example.com"):
        return self.client.post(
            reverse("register"),
            {
                "full_name": "Anita Owner",
                "email": email,
                "phone": "9876543210",
                "password1": self.password,
                "password2": self.password,
                "accept_terms": "on",
            },
        )

    def register_owner(self):
        response = self.register()
        self.assertRedirects(response, reverse("business:setup"))
        return User.objects.get(email="owner@example.com")

    def setup_shop(self, name="ABC Print Center"):
        response = self.client.post(
            reverse("business:setup"),
            {
                "name": name,
                "address": "12 Market Road",
                "city": "Pune",
                "state": "Maharashtra",
                "pin_code": "411001",
                "phone": "9876543210",
                "alternate_contact": "",
                "shop_type": Shop.ShopType.PRINT_SHOP,
                "description": "Fast local printing",
                "supports_bw": "on",
                "supports_color": "on",
                "supports_a4": "on",
                "supports_a3": "on",
                "supports_single_sided": "on",
                "supports_double_sided": "on",
                "supports_pdf": "on",
                "supports_images": "on",
            },
        )
        self.assertRedirects(response, reverse("business:dashboard"))
        return Shop.objects.get(owner_id=self.client.session["_auth_user_id"])

    def create_owner_shop(
        self,
        email="owner@example.com",
        name="ABC Print Center",
        status=Shop.Status.ACTIVE,
    ):
        user = User.objects.create_user(
            email, email=email, password=self.password, first_name="Owner"
        )
        BusinessProfile.objects.create(
            user=user,
            phone="9876543210",
            email_verified_at=timezone.now(),
            terms_accepted_at=timezone.now(),
        )
        shop = Shop.objects.create(
            owner=user,
            name=name,
            slug=re.sub(r"[^a-z]+", "-", name.lower()).strip("-"),
            status=status,
            is_active=status == Shop.Status.ACTIVE,
            accepting_jobs=status == Shop.Status.ACTIVE,
        )
        return user, shop

    def test_registration_creates_active_account_and_store_creation_flow(self):
        user = self.register_owner()
        self.assertTrue(user.is_active)
        self.assertIsNone(user.business_profile.email_verified_at)
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(
            AuditLog.objects.filter(action="OWNER_REGISTERED", actor=user).exists()
        )
        self.assertEqual(str(self.client.session.get("_auth_user_id")), str(user.pk))
        shop = self.setup_shop()
        self.assertEqual(shop.status, Shop.Status.PENDING_APPROVAL)
        self.assertFalse(shop.is_active)
        self.assertIsNotNone(shop.submitted_at)
        self.assertEqual(shop.opening_hours.count(), 7)
        self.assertEqual(shop.owner, user)

    def test_signup_consent_error_and_policy_navigation(self):
        data = {
            "full_name": "Anita Owner",
            "email": "new@example.com",
            "phone": "9876543210",
            "password1": self.password,
            "password2": self.password,
        }
        response = self.client.post(reverse("register"), data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["form"].errors), ["accept_terms"])
        self.assertContains(
            response, "You must accept the Terms and Privacy Policy to continue."
        )
        self.assertContains(response, 'value="Anita Owner"')
        self.assertNotContains(response, f'value="{self.password}"')
        html = response.content.decode()
        consent = html[html.index('id="signup-consent"') :]
        self.assertLess(
            consent.index('class="consent-row"'), consent.index('id="consent-errors"')
        )
        for route in ("terms", "privacy"):
            self.assertContains(
                response,
                f'href="{reverse(route)}" target="_blank" rel="noopener noreferrer"',
            )
            policy = self.client.get(reverse(route))
            self.assertContains(
                policy, f'href="{reverse("register")}">← Back to Sign Up</a>'
            )
        self.assertFalse(User.objects.filter(email=data["email"]).exists())
        data["accept_terms"] = "on"
        self.assertRedirects(
            self.client.post(reverse("register"), data), reverse("business:setup")
        )

    def test_setup_has_simple_optional_location_inside_address_box(self):
        self.register_owner()
        response = self.client.get(reverse("business:setup"))
        html = response.content.decode()
        self.assertContains(response, 'class="location-address-box"')
        self.assertRegex(
            html,
            r'(?s)class="location-address-box".*?name="address".*?id="detect-location".*?</div>',
        )
        for name in ("locality", "city", "district", "state", "pin_code", "country"):
            self.assertContains(response, f'name="{name}"')
        for text in (
            "Nominatim",
            "OpenStreetMap",
            "Detected coordinates",
            'id="location-coordinates"',
        ):
            self.assertNotContains(response, text)
        self.setup_shop()

    def test_duplicate_invalid_weak_password_and_terms_are_rejected(self):
        User.objects.create_user("owner@example.com", email="owner@example.com")
        response = self.register("OWNER@example.com")
        self.assertContains(response, "already exists")
        response = self.client.post(
            reverse("register"),
            {
                "full_name": "A",
                "email": "bad",
                "phone": "12",
                "password1": "123",
                "password2": "123",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Enter a valid email")
        self.assertContains(
            response, "You must accept the Terms and Privacy Policy to continue."
        )

    def test_duplicate_shop_names_get_unique_slugs(self):
        Shop.objects.create(name="ABC Print Center", slug="abc-print-center")
        self.register_owner()
        shop = self.setup_shop()
        self.assertEqual(shop.slug, "abc-print-center-2")

    def test_public_onboarding_routes_and_registration_link_have_no_dead_end(self):
        for url in (
            reverse("register"),
            reverse("login"),
            reverse("password_reset"),
            reverse("for_print_shops"),
        ):
            self.assertEqual(self.client.get(url).status_code, 200)
        registration = self.client.get(reverse("register"))
        self.assertNotContains(
            registration, "shopkeeper account is required", html=False
        )
        self.assertContains(registration, "Create your owner account")
        for page in (reverse("home"), reverse("for_print_shops")):
            response = self.client.get(page)
            self.assertContains(response, reverse("register"))

    def test_anonymous_owner_dashboard_redirects_to_login(self):
        response = self.client.get(reverse("business:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_pending_owner_sees_restricted_status_screen(self):
        self.register_owner()
        shop = self.setup_shop()
        response = self.client.get(reverse("business:dashboard"))
        self.assertContains(response, "Store submitted successfully")
        self.assertContains(response, shop.name)
        self.assertContains(response, "Pending approval")
        self.assertNotContains(response, "View print jobs")
        self.assertNotContains(response, "Manage staff")
        self.assertNotContains(response, "View QR")
        self.assertEqual(self.client.get("/business/staff/").status_code, 404)
        self.assertEqual(
            self.client.get(reverse("staff_dashboard:dashboard")).status_code, 403
        )
        details = self.client.get(reverse("business:settings"))
        self.assertContains(details, "General")
        self.assertNotContains(details, "QR code")
        self.assertNotContains(details, "Print jobs")

    def test_approval_unlocks_owner_dashboard_and_customer_upload(self):
        owner, shop = self.create_owner_shop(status=Shop.Status.PENDING_APPROVAL)
        superuser = User.objects.create_superuser(
            "approver", "approver@example.com", self.password
        )
        self.client.force_login(superuser)
        self.client.post(
            reverse("admin:printing_shop_changelist"),
            {"action": "approve_shops", "_selected_action": [shop.pk]},
        )
        shop.refresh_from_db()
        self.assertEqual(shop.status, Shop.Status.ACTIVE)
        self.client.force_login(owner)
        dashboard = self.client.get(reverse("business:dashboard"))
        self.assertContains(dashboard, "Jobs")
        self.assertContains(dashboard, "Reports")
        self.client.logout()
        self.assertEqual(
            self.client.get(
                reverse("printing:shop_upload", args=[shop.slug])
            ).status_code,
            200,
        )

    def test_rejected_shop_cannot_receive_uploads(self):
        _owner, shop = self.create_owner_shop(status=Shop.Status.REJECTED)
        response = self.client.get(reverse("printing:shop_upload", args=[shop.slug]))
        self.assertContains(response, "currently unavailable")

    def test_owner_submits_but_cannot_self_approve(self):
        user, shop = self.create_owner_shop(status=Shop.Status.DRAFT)
        self.client.force_login(user)
        response = self.client.post(reverse("business:submit"))
        self.assertRedirects(response, reverse("business:dashboard"))
        shop.refresh_from_db()
        self.assertEqual(shop.status, Shop.Status.PENDING_APPROVAL)
        self.assertFalse(shop.is_active)
        settings_response = self.client.post(
            reverse("business:settings"), {"status": Shop.Status.ACTIVE}
        )
        shop.refresh_from_db()
        self.assertNotEqual(shop.status, Shop.Status.ACTIVE)

    def test_superadmin_can_approve_suspend_and_reactivate(self):
        _owner, shop = self.create_owner_shop(status=Shop.Status.PENDING_APPROVAL)
        superuser = User.objects.create_superuser(
            "root", "root@example.com", self.password
        )
        self.client.force_login(superuser)
        changelist = reverse("admin:printing_shop_changelist")
        self.client.post(
            changelist, {"action": "approve_shops", "_selected_action": [shop.pk]}
        )
        shop.refresh_from_db()
        self.assertEqual(shop.status, Shop.Status.ACTIVE)
        self.assertTrue(shop.accepting_jobs)
        self.client.post(
            changelist, {"action": "suspend_shops", "_selected_action": [shop.pk]}
        )
        shop.refresh_from_db()
        self.assertEqual(shop.status, Shop.Status.SUSPENDED)
        self.client.post(
            changelist, {"action": "reactivate_shops", "_selected_action": [shop.pk]}
        )
        shop.refresh_from_db()
        self.assertEqual(shop.status, Shop.Status.ACTIVE)
        self.assertTrue(
            AuditLog.objects.filter(shop=shop, action="SHOP_REACTIVATED").exists()
        )

    def test_admin_rejection_requires_reason_and_owner_sees_it(self):
        owner, shop = self.create_owner_shop(status=Shop.Status.PENDING_APPROVAL)
        superuser = User.objects.create_superuser(
            "root", "root@example.com", self.password
        )
        self.client.force_login(superuser)
        changelist = reverse("admin:printing_shop_changelist")
        self.client.post(
            changelist, {"action": "reject_shops", "_selected_action": [shop.pk]}
        )
        shop.refresh_from_db()
        self.assertEqual(shop.status, Shop.Status.PENDING_APPROVAL)
        shop.rejection_reason = "Please clarify the store address."
        shop.save(update_fields=["rejection_reason"])
        self.client.post(
            changelist, {"action": "reject_shops", "_selected_action": [shop.pk]}
        )
        shop.refresh_from_db()
        self.assertEqual(shop.status, Shop.Status.REJECTED)
        self.client.force_login(owner)
        self.assertContains(
            self.client.get(reverse("business:dashboard")), "Please clarify"
        )

    def test_customer_upload_respects_lifecycle_and_pause(self):
        _owner, shop = self.create_owner_shop()
        shop.accepting_jobs = False
        shop.save(update_fields=["accepting_jobs"])
        self.assertContains(
            self.client.get(reverse("printing:shop_upload", args=[shop.slug])),
            "temporarily not accepting",
        )
        shop.status = Shop.Status.SUSPENDED
        shop.is_active = False
        shop.save(update_fields=["status", "is_active"])
        self.assertContains(
            self.client.get(reverse("printing:shop_upload", args=[shop.slug])),
            "currently unavailable",
        )
        shop.status = Shop.Status.PENDING_APPROVAL
        shop.save(update_fields=["status"])
        self.assertContains(
            self.client.get(reverse("printing:shop_upload", args=[shop.slug])),
            "not active yet",
        )

    def test_owner_cannot_reach_platform_admin_even_with_staff_flag(self):
        owner, shop = self.create_owner_shop()
        owner.is_staff = True
        owner.save()
        self.client.force_login(owner)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.assertEqual(
            self.client.post(
                reverse("admin:printing_shop_changelist"),
                {
                    "action": "approve_shops",
                    "_selected_action": [shop.pk],
                },
            ).status_code,
            302,
        )

    def test_legacy_roles_cannot_grant_shop_or_platform_access(self):
        owner, shop = self.create_owner_shop()
        impostor = User.objects.create_user(
            "impostor", password=self.password, is_staff=True
        )
        StaffProfile.objects.create(user=impostor, shop=shop, role="SUPERADMIN")
        ShopMembership.objects.create(user=impostor, shop=shop, role="OWNER")
        self.client.force_login(impostor)
        self.assertEqual(
            self.client.get(reverse("staff_dashboard:dashboard")).status_code, 403
        )
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:shop_qr", args=[shop.uuid])
            ).status_code,
            404,
        )
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.assertEqual(self.client.get("/business/staff/").status_code, 404)

    def test_one_store_per_shopkeeper_is_enforced_by_database(self):
        from django.db import IntegrityError, transaction

        owner, shop = self.create_owner_shop()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Shop.objects.create(owner=owner, name="Second store", slug="second-store")
        self.client.force_login(owner)
        self.assertRedirects(
            self.client.get(reverse("business:setup")), reverse("business:dashboard")
        )
        self.assertEqual(Shop.objects.filter(owner=owner).count(), 1)

    def test_shopkeeper_cannot_select_other_shop_in_reports_or_settings(self):
        owner, own_shop = self.create_owner_shop()
        _, other = self.create_owner_shop("other@example.com", "Other shop")
        self.client.force_login(owner)
        response = self.client.get(
            reverse("business:settings"), {"shop": str(other.uuid)}
        )
        self.assertEqual(response.context["shop"], own_shop)
        report = self.client.get(
            reverse("business:analytics"), {"shop": str(other.uuid)}
        )
        self.assertEqual(report.context["shop"], own_shop)
        self.assertEqual(
            self.client.get(
                reverse("staff_dashboard:shop_qr", args=[other.uuid])
            ).status_code,
            404,
        )

    def test_superuser_uses_aggregate_shop_report_instead_of_owner_report(self):
        _, shop = self.create_owner_shop(status=Shop.Status.SUSPENDED)
        root = User.objects.create_superuser(
            "platform", "platform@example.com", self.password
        )
        self.client.force_login(root)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("business:analytics"), {"shop": str(shop.uuid)}).status_code,
            403,
        )
        report = self.client.get(reverse("platform:reports"), {"shop": str(shop.uuid), "period": "today"})
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.context["form"].cleaned_data["shop"], shop)

    def test_superuser_shop_navigation_preserves_selected_shop(self):
        _, shop = self.create_owner_shop()
        root = User.objects.create_superuser(
            "navigation-root", "navigation-root@example.com", self.password
        )
        self.client.force_login(root)
        detail = self.client.get(reverse("platform:shop_detail", args=[shop.uuid]))
        self.assertContains(detail, 'class="platform-header"')
        self.assertContains(detail, reverse("platform:shop_qr", args=[shop.uuid]))
        self.assertNotContains(detail, 'class="platform-shop-nav"')
        qr = self.client.get(reverse("platform:shop_qr", args=[shop.uuid]))
        self.assertContains(qr, 'class="platform-header"')
        self.assertContains(qr, f"shop={shop.uuid}")
        self.assertNotContains(qr, 'class="dashboard-navbar"')
        self.assertRedirects(
            self.client.get(reverse("business:qr"), {"shop": str(shop.uuid)}),
            reverse("platform:shop_qr", args=[shop.uuid]),
        )
        for route in ("staff_dashboard:jobs", "staff_dashboard:jobs_fragment", "staff_dashboard:jobs_updates", "business:settings", "business:analytics", "business:analytics_csv", "business:analytics_pdf"):
            with self.subTest(route=route):
                self.assertEqual(self.client.get(reverse(route), {"shop": str(shop.uuid)}).status_code, 403)

    def test_shopkeeper_navigation_is_consistent_and_marks_only_current_section(self):
        owner, shop = self.create_owner_shop()
        self.client.force_login(owner)
        pages = (
            (reverse("business:dashboard"), "Dashboard"),
            (reverse("staff_dashboard:jobs"), "Jobs"),
            (reverse("business:qr"), "QR"),
            (reverse("business:analytics"), "Reports"),
            (reverse("business:settings"), "Shop Settings"),
        )
        canonical_links = ("Dashboard", "Jobs", "QR", "Reports", "Shop Settings")
        for url, active_label in pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                self.assertIn("notification-popover", html)
                self.assertIn("profile-popover", html)
                self.assertIn('class="dashboard-logout', html)
                self.assertNotIn('class="platform-header"', html)
                self.assertNotIn('class="platform-shop-context"', html)
                start = html.index('<div class="dashboard-nav-links">')
                end = html.index("</div>", start)
                nav = html[start:end]
                for label in canonical_links:
                    self.assertIn(label, nav)
                self.assertEqual(nav.count('aria-current="page"'), 1)
                active_link = re.search(r'<a[^>]*class="active"[^>]*>(.*?)</a>', nav, re.S)
                self.assertIsNotNone(active_link)
                self.assertIn(active_label, active_link.group(1))

    def test_pending_shop_dashboard_uses_the_correct_role_navigation(self):
        owner, shop = self.create_owner_shop(status=Shop.Status.PENDING_APPROVAL)
        root = User.objects.create_superuser(
            "status-root", "status-root@example.com", self.password
        )
        self.client.force_login(root)
        response = self.client.get(reverse("business:dashboard"), {"shop": str(shop.uuid)})
        self.assertRedirects(response, reverse("platform:dashboard"))

        self.client.force_login(owner)
        response = self.client.get(reverse("business:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="dashboard-navbar"')
        self.assertNotContains(response, 'class="platform-header"')

    def test_shared_login_works_without_staff_flag(self):
        owner, shop = self.create_owner_shop()
        self.assertFalse(owner.is_staff)
        for route in ("login", "accounts:login"):
            self.client.logout()
            response = self.client.post(
                reverse(route), {"username": owner.email, "password": self.password}
            )
            self.assertRedirects(response, reverse("business:dashboard"))
        self.assertEqual(
            self.client.get(reverse("staff_dashboard:dashboard")).status_code, 200
        )

    def test_owner_migration_preserves_existing_membership_assignment(self):
        from importlib import import_module
        from django.apps import apps

        owner = User.objects.create_user("legacy-owner")
        shop = Shop.objects.create(name="Legacy store", slug="legacy-store")
        ShopMembership.objects.create(user=owner, shop=shop, role="OWNER")
        migration = import_module("printing.migrations.0006_migrate_shop_owners")
        migration.migrate_owners(apps, None)
        shop.refresh_from_db()
        self.assertEqual(shop.owner, owner)
        self.assertTrue(ShopMembership.objects.filter(user=owner, shop=shop).exists())

    def test_qr_is_active_shop_only_and_contains_no_credentials(self):
        owner, shop = self.create_owner_shop()
        self.client.force_login(owner)
        response = self.client.get(reverse("business:qr"))
        self.assertIn(f"/s/{shop.slug}/", response.context["upload_url"])
        self.assertNotContains(response, f"/s/{shop.slug}/")
        image = self.client.get(reverse("business:qr_image"))
        self.assertEqual(image["Content-Type"], "image/png")
        self.assertNotIn(
            "password", image.content.decode("latin1", errors="ignore").lower()
        )
        shop.status = Shop.Status.PENDING_APPROVAL
        shop.save(update_fields=["status"])
        self.assertEqual(self.client.get(reverse("business:qr_image")).status_code, 404)

    def test_password_reset_and_owner_analytics_work(self):
        owner, _shop = self.create_owner_shop()
        response = self.client.post(
            reverse("password_reset"), {"email": owner.email}, secure=True
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Reset your Printeze password")
        self.assertIn("https://", mail.outbox[0].body)
        self.assertNotIn(settings.SECRET_KEY, mail.outbox[0].body)

        unknown = self.client.post(
            reverse("password_reset"), {"email": "unknown@example.com"}, secure=True
        )
        self.assertRedirects(unknown, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.client.force_login(owner)
        self.assertEqual(
            self.client.get(reverse("business:analytics")).status_code, 200
        )
        self.assertEqual(self.client.get(reverse("business:activity")).status_code, 200)

    def test_daily_report_shows_details_and_downloads_pdf_and_csv(self):
        owner, shop = self.create_owner_shop()
        PrintJob.objects.create(
            request_code="4201",
            customer_name="Asha Student",
            shop=shop,
            original_filename="private-assignment.pdf",
            file_type="pdf",
            file_size=2048,
            copies=3,
            color_mode=PrintJob.ColorMode.COLOR,
            print_side=PrintJob.PrintSide.DOUBLE,
            status=PrintJob.Status.COMPLETED,
            printed_at=timezone.now(),
            expires_at=timezone.now() + timedelta(hours=1),
            request_metadata=[
                {"field_id": 1, "label": "Enrollment number", "value": "ENR-42"},
                {"field_id": 2, "label": "Department", "value": "Physics"},
            ],
            document_page_count=4,
            billable_pages=12,
            rate_per_page="2.00",
            estimated_price="24.00",
        )
        self.client.force_login(owner)
        report_date = timezone.localdate().isoformat()

        page = self.client.get(reverse("business:analytics"), {"date": report_date})
        self.assertContains(page, "4201")
        self.assertContains(page, "Asha Student")
        self.assertContains(page, "Enrollment number: ENR-42")
        self.assertContains(page, "₹24.00")
        self.assertContains(page, "Completed earnings")
        self.assertContains(page, "private-assignment.pdf")

        csv_report = self.client.get(
            reverse("business:analytics_csv"), {"date": report_date}
        )
        self.assertEqual(csv_report["Content-Type"], "text/csv; charset=utf-8")
        csv_text = csv_report.content.decode("utf-8-sig")
        self.assertIn("Enrollment number", csv_text)
        self.assertIn("ENR-42", csv_text)
        self.assertIn("Asha Student", csv_text)
        self.assertIn("Amount (INR)", csv_text)
        self.assertIn("24.00", csv_text)

        pdf_report = self.client.get(
            reverse("business:analytics_pdf"), {"date": report_date}
        )
        self.assertEqual(pdf_report["Content-Type"], "application/pdf")
        self.assertTrue(pdf_report.content.startswith(b"%PDF"))
        document = pymupdf.open(stream=pdf_report.content, filetype="pdf")
        extracted = "\n".join(page.get_text() for page in document)
        document.close()
        self.assertIn("Asha Student", extracted)
        self.assertIn("ENR-42", extracted)
        self.assertIn("4201", extracted)
        self.assertIn("INR 24.00", extracted)

    def test_all_history_report_includes_jobs_from_other_dates_and_exports(self):
        owner, shop = self.create_owner_shop()
        old_job = PrintJob.objects.create(
            request_code="3188",
            customer_name="Historic Customer",
            shop=shop,
            original_filename="historic.pdf",
            file_type="pdf",
            file_size=1024,
            copies=1,
            status=PrintJob.Status.COMPLETED,
            printed_at=timezone.now() - timedelta(days=30),
            expires_at=timezone.now() + timedelta(hours=1),
            billable_pages=5,
            rate_per_page="3.00",
            estimated_price="15.00",
        )
        PrintJob.objects.filter(pk=old_job.pk).update(
            created_at=timezone.now() - timedelta(days=30)
        )
        self.client.force_login(owner)

        daily = self.client.get(reverse("business:analytics"))
        self.assertNotContains(daily, "Historic Customer")
        history = self.client.get(reverse("business:analytics"), {"range": "all"})
        self.assertContains(history, "All printing history")
        self.assertContains(history, 'name="range"')
        self.assertContains(history, "Entire history")
        self.assertContains(history, "Historic Customer")
        self.assertContains(history, "₹15.00")

        csv_report = self.client.get(
            reverse("business:analytics_csv"), {"range": "all"}
        )
        self.assertIn("Historic Customer", csv_report.content.decode("utf-8-sig"))
        self.assertIn(
            'filename="abc-print-center-report-all-history.csv"',
            csv_report["Content-Disposition"],
        )
        pdf_report = self.client.get(
            reverse("business:analytics_pdf"), {"range": "all"}
        )
        document = pymupdf.open(stream=pdf_report.content, filetype="pdf")
        extracted = "\n".join(page.get_text() for page in document)
        document.close()
        self.assertIn("All history", extracted)
        self.assertIn("Historic Customer", extracted)

    def test_college_owner_can_manage_required_request_fields(self):
        owner, shop = self.create_owner_shop()
        shop.shop_type = Shop.ShopType.COLLEGE_UNIVERSITY
        shop.save(update_fields=["shop_type"])
        self.client.force_login(owner)
        self.client.get(reverse("business:settings"))
        data = {
            "name": shop.name,
            "address": "Campus Road",
            "locality": "",
            "city": "Pune",
            "district": "",
            "state": "Maharashtra",
            "pin_code": "411001",
            "country": "India",
            "latitude": "",
            "longitude": "",
            "phone": "9876543210",
            "alternate_contact": "",
            "description": "Campus print centre",
            "accepting_jobs": "on",
            "supports_bw": "on",
            "supports_color": "on",
            "supports_a4": "on",
            "supports_a3": "on",
            "supports_single_sided": "on",
            "supports_double_sided": "on",
            "supports_pdf": "on",
            "supports_images": "on",
            "hours-TOTAL_FORMS": "7",
            "hours-INITIAL_FORMS": "7",
            "hours-MIN_NUM_FORMS": "0",
            "hours-MAX_NUM_FORMS": "1000",
            "request-fields-TOTAL_FORMS": "3",
            "request-fields-INITIAL_FORMS": "0",
            "request-fields-MIN_NUM_FORMS": "0",
            "request-fields-MAX_NUM_FORMS": "10",
            "request-fields-0-label": "Enrollment number",
            "request-fields-0-placeholder": "2026CS1042",
            "request-fields-0-sort_order": "0",
            "request-fields-1-sort_order": "0",
            "request-fields-2-sort_order": "0",
            "pricing-TOTAL_FORMS": "3",
            "pricing-INITIAL_FORMS": "0",
            "pricing-MIN_NUM_FORMS": "0",
            "pricing-MAX_NUM_FORMS": "20",
            "pricing-0-min_pages": "1",
            "pricing-0-rate_per_page": "10.00",
            "pricing-1-min_pages": "2",
            "pricing-1-rate_per_page": "3.00",
            "pricing-2-min_pages": "11",
            "pricing-2-rate_per_page": "2.00",
        }
        for index, opening_hour in enumerate(shop.opening_hours.all()):
            data[f"hours-{index}-id"] = str(opening_hour.pk)
            data[f"hours-{index}-day_of_week"] = str(opening_hour.day_of_week)
            data[f"hours-{index}-opening_time"] = "09:00"
            data[f"hours-{index}-closing_time"] = "17:00"
        for index in range(3):
            data[f"pricing-{index}-color_modes"] = ["BW", "COLOR"]
            data[f"pricing-{index}-paper_sizes"] = ["A4", "A3"]
        saved = self.client.post(reverse("business:settings"), data)
        self.assertRedirects(saved, reverse("business:settings"), fetch_redirect_response=False)
        confirmation = self.client.get(reverse("business:settings"))
        self.assertContains(confirmation, 'data-settings-toast')
        self.assertContains(confirmation, 'Store settings updated.')
        self.assertNotContains(confirmation, 'settings-save-bar')
        data["phone"] = "invalid"
        rejected = self.client.post(reverse("business:settings"), data)
        self.assertContains(rejected, 'Your changes have not been saved.')
        self.assertNotContains(rejected, 'data-settings-toast')
        self.assertTrue(
            ShopRequestField.objects.filter(
                shop=shop, label="Enrollment number", placeholder="2026CS1042"
            ).exists()
        )
        self.assertEqual(
            list(shop.pricing_tiers.values_list("min_pages", "rate_per_page")),
            [(1, 10), (2, 3), (11, 2)],
        )
        response = self.client.get(reverse("business:settings"))
        self.assertContains(response, "Required request information")
        self.assertContains(response, "Enrollment number")

    def test_main_library_existing_defaults_remain_active(self):
        shop = Shop.objects.create(name="Main Library", slug="main-library")
        self.assertEqual(shop.status, Shop.Status.ACTIVE)
        self.assertTrue(shop.is_active)
        self.assertTrue(shop.accepting_jobs)


@override_settings(TIME_ZONE="Asia/Kolkata")
class ActivityReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user("report-owner")
        cls.shop = Shop.objects.create(owner=cls.owner, name="Report shop", slug="report-shop")
        cls.other_owner = User.objects.create_user("other-report-owner")
        cls.other_shop = Shop.objects.create(owner=cls.other_owner, name="Secret shop", slug="secret-shop")

    def setUp(self):
        self.client.force_login(self.owner)
        self.url = reverse("business:analytics")

    def job(self, when, *, shop=None, status=PrintJob.Status.COMPLETED, copies=1, color=PrintJob.ColorMode.BW, name="Local customer"):
        job = PrintJob.objects.create(
            shop=shop or self.shop, request_code="4821", customer_name=name,
            original_filename="private-document.pdf", document="private/never-open.pdf",
            file_type="pdf", file_size=100, copies=copies, color_mode=color,
            status=status, expires_at=timezone.now() + timedelta(days=1),
        )
        PrintJob.objects.filter(pk=job.pk).update(created_at=timezone.make_aware(datetime.fromisoformat(when)))
        return job

    def assert_jobs(self, params, expected):
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual({job.pk for job in response.context["report_jobs"]}, {job.pk for job in expected})
        return response

    def test_day_and_date_only_bookmarks_include_local_boundaries(self):
        self.job("2026-09-25T23:59:59.999999")
        first = self.job("2026-09-26T00:00:00")
        last = self.job("2026-09-26T23:59:59.999999")
        self.job("2026-09-27T00:00:00")
        for params in ({"period": "day", "date": "2026-09-26"}, {"date": "2026-09-26"}):
            response = self.assert_jobs(params, [first, last])
            self.assertContains(response, "Saturday, 26 September 2026")
            self.assertContains(response, "private-document.pdf")
            self.assertNotContains(response, "private/never-open.pdf")

    def test_range_totals_daily_breakdown_and_boundaries(self):
        self.job("2026-09-19T23:59:59.999999")
        first = self.job("2026-09-20T00:00:00", copies=2)
        last = self.job("2026-09-26T23:59:59.999999", copies=4, color=PrintJob.ColorMode.COLOR)
        pending = self.job("2026-09-21T12:00:00", status=PrintJob.Status.PENDING, copies=3)
        printing = self.job("2026-09-22T12:00:00", status=PrintJob.Status.PRINTING)
        expired = self.job("2026-09-22T12:00:00", status=PrintJob.Status.EXPIRED)
        cancelled = self.job("2026-09-23T12:00:00", status=PrintJob.Status.CANCELLED)
        failed = self.job("2026-09-23T12:00:00", status=PrintJob.Status.FAILED)
        self.job("2026-09-27T00:00:00")
        response = self.assert_jobs({"period": "range", "start_date": "2026-09-20", "end_date": "2026-09-26"},
                                    [first, last, pending, printing, expired, cancelled, failed])
        report = response.context["report"]
        self.assertEqual(report["totals"], {"requests": 7, "completed": 2, "in_progress": 2, "copies": 6,
                                             "expired": 1, "cancelled": 1, "failed": 1, "bw": 6, "color": 1, "earnings": Decimal("0.00"),
                                             "documents": 2, "document_pages": 0, "pages": 0, "unknown_pages": 2, "unpriced": 2})
        for key in ("requests", "completed", "copies"):
            self.assertEqual(sum(day[key] for day in report["daily"]), report["totals"][key])
        self.assertContains(response, "₹0.00")

    def test_month_lengths_and_leap_year(self):
        for year, month, last_day in [(2026, 9, 30), (2024, 2, 29), (2026, 2, 28), (2026, 7, 31)]:
            with self.subTest(year=year, month=month):
                first = self.job(f"{year}-{month:02d}-01T00:00:00")
                last = self.job(f"{year}-{month:02d}-{last_day}T23:59:59.999999")
                self.job(f"{year}-{month+1:02d}-01T00:00:00")
                self.assert_jobs({"period": "month", "month": month, "year": year}, [first, last])

    def test_year_boundaries(self):
        self.job("2025-12-31T23:59:59.999999")
        first = self.job("2026-01-01T00:00:00")
        last = self.job("2026-12-31T23:59:59.999999")
        self.job("2027-01-01T00:00:00")
        self.assert_jobs({"period": "year", "year": "2026"}, [first, last])

    def test_malformed_filters_fail_cleanly_for_web_and_exports(self):
        invalid = [
            {"period": "range", "start_date": "2026-09-26", "end_date": "2026-09-20"},
            {"period": "range", "end_date": "2026-09-20"},
            {"period": "range", "start_date": "2026-09-20"},
            {"period": "day"}, {"period": "day", "date": "bad"},
            {"period": "day", "date": "2026-02-29"},
            {"period": "day", "date": "2026-9-1"},
            {"period": "day", "date": "9999-12-31"},
            {"period": "unknown"}, {"period": ""},
            {"period": "month", "month": "13", "year": "2026"},
            {"period": "month", "month": "2"},
            {"period": "month", "year": "2026"},
            {"period": "year", "year": "2026 OR 1=1"},
            {"period": "year", "year": "99999999999999999999999"},
            {"period": "year", "year": "0"},
            {"period": ["day", "year"], "year": "2026", "date": "2026-09-26"},
            {"period": "year", "year": ["2025", "2026"]},
            {"start_date": "2026-09-20", "end_date": "2026-09-26"},
            {"month": "9", "year": "2026"},
            {"period": "range", "start_date": "2026-09-20", "end_date": ["2026-09-26", "2026-09-27"]},
        ]
        for params in invalid:
            for export in (None, "pdf", "excel"):
                with self.subTest(params=params, export=export):
                    query = dict(params)
                    if export:
                        query["export"] = export
                    response = self.client.get(self.url, query)
                    self.assertContains(response, "Please correct the report filters.", status_code=400)
                    self.assertNotIn("Content-Disposition", response)
                    self.assertIsNone(response.context["report"])
        response = self.client.get(self.url, invalid[0])
        self.assertContains(response, "The start date cannot be later than the end date.", status_code=400)
        self.assertEqual(self.client.get(self.url, {"export": "bad"}).status_code, 400)

    def test_all_export_periods_match_web_and_ignore_other_shop_parameter(self):
        import pymupdf

        self.job("2026-09-26T23:59:59.999999", copies=7, name="Included customer")
        self.job("2025-09-26T12:00:00", name="Outside customer")
        self.job("2026-09-26T12:00:00", shop=self.other_shop, copies=999, name="Secret customer")
        for params, filename in [
            ({"period": "day", "date": "2026-09-26"}, "2026-09-26"),
            ({"period": "range", "start_date": "2026-09-20", "end_date": "2026-09-26"}, "2026-09-20-to-2026-09-26"),
            ({"period": "month", "month": "9", "year": "2026"}, "september-2026"),
            ({"period": "year", "year": "2026"}, "2026"),
        ]:
            params["shop"] = str(self.other_shop.uuid)
            response = self.client.get(self.url, params)
            self.assertEqual(response.context["report"]["totals"]["requests"], 1)
            self.assertEqual(response.context["report"]["totals"]["copies"], 7)
            self.assertNotContains(response, "Secret customer")
            for export, extension in [("pdf", "pdf"), ("excel", "csv")]:
                with self.subTest(params=params, export=export):
                    exported = self.client.get(self.url, {**params, "export": export})
                    self.assertEqual(exported.status_code, 200)
                    self.assertEqual(exported["Content-Disposition"], f'attachment; filename="printeze-report-{filename}.{extension}"')
                    if export == "pdf":
                        with pymupdf.open(stream=exported.content, filetype="pdf") as document:
                            text = "\n".join(page.get_text() for page in document)
                        for label, value in response.context["report"]["summary"]:
                            self.assertIn(f"{label}\n{value}\n", text)
                    else:
                        text = exported.content.decode("utf-8-sig")
                        rows = list(csv.reader(io.StringIO(text)))
                        for label, value in response.context["report"]["summary"]:
                            self.assertIn([label, str(value)], rows)
                    self.assertIn("Included customer", text)
                    self.assertNotIn("Secret customer", text)
                    self.assertNotIn("Outside customer", text)
                    self.assertIn("private-document.pdf", text)
                    self.assertNotIn("private/never-open.pdf", text)
                    self.assertEqual(exported["Cache-Control"], "private, no-store")

    def test_empty_future_report_and_exports(self):
        params = {"period": "month", "month": "12", "year": "2099"}
        response = self.assert_jobs(params, [])
        self.assertContains(response, "No printing activity was found for this period.")
        self.assertTrue(all(value == 0 for value in response.context["report"]["totals"].values()))
        for export in ("pdf", "excel"):
            self.assertEqual(self.client.get(self.url, {**params, "export": export}).status_code, 200)

    def test_merged_exports_preserve_completed_earnings_and_metadata_for_every_period(self):
        completed = self.job("2026-09-26T12:00:00")
        PrintJob.objects.filter(pk=completed.pk).update(
            estimated_price=Decimal("24.00"),
            request_metadata=[{"label": "Enrollment number", "value": "ENR-42"}],
        )
        for status in (PrintJob.Status.PENDING, PrintJob.Status.CANCELLED, PrintJob.Status.EXPIRED):
            job = self.job("2026-09-26T12:00:00", status=status)
            PrintJob.objects.filter(pk=job.pk).update(estimated_price=Decimal("99.00"))
        other = self.job("2026-09-26T12:00:00", shop=self.other_shop, name="Private other shop")
        PrintJob.objects.filter(pk=other.pk).update(estimated_price=Decimal("1000.00"))
        for params in (
            {"period": "day", "date": "2026-09-26"},
            {"period": "range", "start_date": "2026-09-20", "end_date": "2026-09-26"},
            {"period": "month", "month": "9", "year": "2026"},
            {"period": "year", "year": "2026"},
            {"period": "all"},
        ):
            params["shop"] = str(self.other_shop.uuid)
            page = self.client.get(self.url, params)
            self.assertEqual(page.context["report"]["totals"]["earnings"], Decimal("24.00"))
            self.assertContains(page, "Enrollment number: ENR-42")
            if params["period"] != "day":
                self.assertEqual(sum(row["earnings"] for row in page.context["report"]["daily"]), Decimal("24.00"))
            for route in ("business:analytics_csv", "business:analytics_pdf"):
                with self.subTest(params=params, route=route):
                    response = self.client.get(reverse(route), params)
                    self.assertEqual(response.status_code, 200)
                    if route.endswith("pdf"):
                        with pymupdf.open(stream=response.content, filetype="pdf") as document:
                            text = "\n".join(page.get_text() for page in document)
                        self.assertIn("Completed earnings\nINR 24.00", text)
                    else:
                        text = response.content.decode("utf-8-sig")
                        self.assertIn(["Completed earnings", "INR 24.00"], list(csv.reader(io.StringIO(text))))
                    self.assertIn("ENR-42", text)
                    self.assertNotIn("Private other shop", text)
                    self.assertEqual(response["Cache-Control"], "private, no-store")
        for route in ("business:analytics_csv", "business:analytics_pdf"):
            response = self.client.get(reverse(route), {"period": "day", "date": "2026-02-30"})
            self.assertContains(response, "Please correct the report filters.", status_code=400)

    def test_available_years_are_shop_scoped_and_current_year_always_present(self):
        self.job("2021-01-01T00:00:00")
        self.job("2012-01-01T00:00:00", shop=self.other_shop)
        response = self.client.get(self.url)
        self.assertIn(2021, response.context["report_years"])
        self.assertIn(timezone.localdate().year, response.context["report_years"])
        self.assertNotIn(2012, response.context["report_years"])

    def test_exports_retain_authorization(self):
        legacy = User.objects.create_user("legacy-report-staff")
        StaffProfile.objects.create(user=legacy, shop=self.shop, role=StaffProfile.Role.STAFF)
        customer = User.objects.create_user("report-customer")
        for user in (legacy, customer):
            self.client.force_login(user)
            for export in ("pdf", "excel", ""):
                self.assertEqual(self.client.get(self.url, {"export": export, "shop": str(self.shop.uuid)}).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url, {"export": "pdf"}).status_code, 302)
        self.client.force_login(self.owner)
        self.shop.status = Shop.Status.SUSPENDED
        self.shop.save(update_fields=["status"])
        for export in ("pdf", "excel"):
            self.assertRedirects(self.client.get(self.url, {"export": export}), reverse("business:dashboard"))
        root = User.objects.create_superuser("report-root", "root@example.com", "password")
        self.client.force_login(root)
        for export in ("pdf", "excel"):
            self.assertEqual(self.client.get(self.url, {"export": export, "shop": str(self.shop.uuid)}).status_code, 403)
        self.assertEqual(self.client.get(self.url, {"export": "pdf", "shop": "invalid-uuid"}).status_code, 403)

    def test_pagination_does_not_limit_export_and_csv_neutralizes_formulas(self):
        for number in range(55):
            self.job("2026-09-26T12:00:00", name=f"Customer {number}")
        self.job("2026-09-26T12:00:00", name="=HYPERLINK(\"https://example.com\")")
        params = {"period": "day", "date": "2026-09-26"}
        response = self.client.get(self.url, params)
        self.assertEqual(len(response.context["report_jobs"]), 50)
        self.assertEqual(response.context["report"]["totals"]["requests"], 56)
        exported = self.client.get(self.url, {**params, "export": "excel"})
        rows = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
        self.assertEqual(len([row for row in rows if row and row[0] == "4821"]), 56)
        self.assertIn("'=HYPERLINK", exported.content.decode())
        import pymupdf
        exported = self.client.get(self.url, {**params, "export": "pdf"})
        with pymupdf.open(stream=exported.content, filetype="pdf") as document:
            self.assertGreater(len(document), 1)
            text = "\n".join(page.get_text() for page in document)
        self.assertEqual(text.count("4821"), 56)
        self.assertIn("Customer 54", text)

    def test_report_query_count_does_not_grow_per_job(self):
        from .forms import ReportPeriodForm
        from .services import build_activity_report, resolve_report_period

        form = ReportPeriodForm({"period": "month", "month": "9", "year": "2026"})
        self.assertTrue(form.is_valid())
        period = resolve_report_period(form.cleaned_data)
        for count in (1, 15):
            for _ in range(count):
                self.job("2026-09-26T12:00:00")
            with self.assertNumQueries(3):
                report = build_activity_report(self.shop, period)
                for job in report["jobs"]:
                    tuple(getattr(job, name) for name in ("created_at", "request_code", "customer_name", "color_mode", "copies", "status"))
