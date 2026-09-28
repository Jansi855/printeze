import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from printing.models import Shop


class BusinessProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="business_profile")
    phone = models.CharField(max_length=20)
    mobile_number = models.CharField(max_length=16, unique=True, null=True, blank=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    terms_accepted_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def email_verified(self):
        return self.email_verified_at is not None


class QRDesign(models.Model):
    """Saved poster preferences for one shop."""

    class BackgroundStyle(models.TextChoices):
        WHITE = "white", "White"
        SOFT_GREEN = "soft_green", "Soft Green"
        GRADIENT = "gradient", "Gradient"

    class CornerStyle(models.TextChoices):
        SQUARE = "square", "Square"
        ROUNDED = "rounded", "Rounded"
        CIRCLE = "circle", "Circle"

    DEFAULT_QR_COLOR = "#166534"
    DEFAULT_INSTRUCTION = "Scan to upload your documents"
    DEFAULT_TAGLINE = "Scan. Upload. Print. Deleted."

    shop = models.OneToOneField(Shop, on_delete=models.CASCADE, related_name="qr_design")
    qr_foreground_color = models.CharField(max_length=7, default=DEFAULT_QR_COLOR)
    poster_background_style = models.CharField(
        max_length=16,
        choices=BackgroundStyle.choices,
        default=BackgroundStyle.SOFT_GREEN,
    )
    show_center_logo = models.BooleanField(default=True)
    corner_style = models.CharField(
        max_length=12,
        choices=CornerStyle.choices,
        default=CornerStyle.ROUNDED,
    )
    show_shop_name = models.BooleanField(default=True)
    instruction_text = models.CharField(max_length=60, default=DEFAULT_INSTRUCTION)
    bottom_tagline = models.CharField(max_length=60, default=DEFAULT_TAGLINE)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"QR design · {self.shop.name}"


class ShopMembership(models.Model):
    """Historical records only. Permissions and ownership use Shop.owner."""
    class Role(models.TextChoices):
        OWNER = "OWNER", "Owner"
        STAFF = "STAFF", "Staff"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="shop_memberships")
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT, related_name="memberships")
    role = models.CharField(max_length=12, choices=Role.choices)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "shop"], name="unique_user_shop_membership")]


class ShopOpeningHour(models.Model):
    class Day(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="opening_hours")
    day_of_week = models.PositiveSmallIntegerField(choices=Day.choices)
    is_closed = models.BooleanField(default=False)
    opening_time = models.TimeField(null=True, blank=True)
    closing_time = models.TimeField(null=True, blank=True)

    class Meta:
        ordering = ["day_of_week"]
        constraints = [models.UniqueConstraint(fields=["shop", "day_of_week"], name="unique_shop_opening_day")]


class StaffInvitation(models.Model):
    """Historical invitations retained for audit; no acceptance endpoint exists."""
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT, related_name="staff_invitations")
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sent_staff_invitations")
    name = models.CharField(max_length=120)
    email = models.EmailField()
    token_hash = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def is_usable(self):
        return self.accepted_at is None and self.expires_at > timezone.now()


class AuditLog(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="printezy_actions")
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT, null=True, blank=True, related_name="audit_logs")
    action = models.CharField(max_length=64, db_index=True)
    object_type = models.CharField(max_length=64, blank=True)
    object_uuid = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]


from .feedback_models import PrintShopFeedback  # Register the isolated feedback model with Django.
