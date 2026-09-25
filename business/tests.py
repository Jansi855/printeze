import re
from datetime import timedelta
import pymupdf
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
                "phone": "+919876543210",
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
                "phone": "+919876543210",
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
            "phone": "+919876543210",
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
        self.assertContains(details, "Store details")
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

    def test_superuser_can_access_each_shop_report(self):
        _, shop = self.create_owner_shop(status=Shop.Status.SUSPENDED)
        root = User.objects.create_superuser(
            "platform", "platform@example.com", self.password
        )
        self.client.force_login(root)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        report = self.client.get(
            reverse("business:analytics"), {"shop": str(shop.uuid)}
        )
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.context["shop"], shop)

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
        self.assertNotContains(page, "private-assignment.pdf")

        csv_report = self.client.get(
            reverse("business:analytics_csv"), {"date": report_date}
        )
        self.assertEqual(csv_report["Content-Type"], "text/csv; charset=utf-8")
        csv_text = csv_report.content.decode("utf-8-sig")
        self.assertIn("Enrollment number", csv_text)
        self.assertIn("ENR-42", csv_text)
        self.assertIn("Asha Student", csv_text)
        self.assertIn("Estimated price (INR)", csv_text)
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
            data[f"hours-{index}-is_closed"] = "on"
        saved = self.client.post(reverse("business:settings"), data)
        self.assertRedirects(saved, reverse("business:settings"))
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
