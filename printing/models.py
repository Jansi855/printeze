import uuid
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone

User = get_user_model()


class Shop(models.Model):
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120, unique=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class StaffProfile(models.Model):
    class Role(models.TextChoices):
        SUPERADMIN = "SUPERADMIN", "Superadmin"
        SHOP_ADMIN = "SHOP_ADMIN", "Shop admin"
        STAFF = "STAFF", "Staff"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="staff_profile")
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT, null=True, blank=True, related_name="staff_profiles")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.user.get_username()} · {self.get_role_display()}"


def print_job_upload_path(instance, filename):
    suffix = Path(filename).suffix.lower()
    return f"printjobs/{instance.uuid}/document{suffix}"


class PrintJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PRINTING = "PRINTING", "Printing"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        EXPIRED = "EXPIRED", "Expired"
        FAILED = "FAILED", "Failed"

    class ColorMode(models.TextChoices):
        BW = "BW", "Black & white"
        COLOR = "COLOR", "Colour"

    class PaperSize(models.TextChoices):
        A4 = "A4", "A4"
        A3 = "A3", "A3"

    class PrintSide(models.TextChoices):
        SINGLE = "SINGLE", "Single-sided"
        DOUBLE = "DOUBLE", "Double-sided"

    class Orientation(models.TextChoices):
        AUTO = "AUTO", "Auto"
        PORTRAIT = "PORTRAIT", "Portrait"
        LANDSCAPE = "LANDSCAPE", "Landscape"

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    request_code = models.CharField(max_length=4, db_index=True)
    customer_name = models.CharField(max_length=100)
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT, related_name="print_jobs", db_index=True)
    original_filename = models.CharField(max_length=255)
    document = models.FileField(upload_to=print_job_upload_path, max_length=500, blank=True)
    file_type = models.CharField(max_length=20)
    file_size = models.PositiveBigIntegerField()
    copies = models.PositiveSmallIntegerField(default=1)
    paper_size = models.CharField(max_length=8, choices=PaperSize.choices, default=PaperSize.A4)
    color_mode = models.CharField(max_length=10, choices=ColorMode.choices, default=ColorMode.BW)
    print_side = models.CharField(max_length=10, choices=PrintSide.choices, default=PrintSide.SINGLE)
    page_range = models.CharField(max_length=100, blank=True)
    orientation = models.CharField(max_length=12, choices=Orientation.choices, default=Orientation.AUTO)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    printed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    completed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="completed_print_jobs")

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["shop", "status", "-created_at"])]

    def __str__(self):
        return f"PZ-{self.request_code} · {self.original_filename}"

    @property
    def pages_display(self):
        return self.page_range or "All pages"

    @property
    def file_size_display(self):
        value = self.file_size
        if value >= 1024 * 1024:
            return f"{value / (1024 * 1024):.1f} MB"
        return f"{value / 1024:.0f} KB"

    @property
    def is_previewable(self):
        return self.file_type in {"pdf", "jpg", "jpeg", "png"}

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()
