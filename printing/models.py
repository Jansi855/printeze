import uuid as uuidlib
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounts.identifiers import validate_contact_number

User = get_user_model()


class Shop(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PENDING_APPROVAL = "PENDING_APPROVAL", "Pending approval"
        ACTIVE = "ACTIVE", "Active"
        SUSPENDED = "SUSPENDED", "Suspended"
        REJECTED = "REJECTED", "Rejected"
        ARCHIVED = "ARCHIVED", "Deleted"

    class ShopType(models.TextChoices):
        PRINT_SHOP = "PRINT_SHOP", "Print shop"
        PHOTOCOPY_CENTER = "PHOTOCOPY_CENTER", "Photocopy center"
        CYBER_CAFE = "CYBER_CAFE", "Cyber cafe"
        LIBRARY = "LIBRARY", "Library"
        COLLEGE_PRINT_CENTER = "COLLEGE_PRINT_CENTER", "College print center"
        COLLEGE_UNIVERSITY = "COLLEGE_UNIVERSITY", "College / university"
        OTHER = "OTHER", "Other"

    uuid = models.UUIDField(default=uuidlib.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=120)
    owner = models.OneToOneField(User, on_delete=models.PROTECT, null=True, blank=True, related_name="owned_shop")
    slug = models.SlugField(max_length=120, unique=True)
    address = models.TextField(blank=True)
    locality = models.CharField(max_length=120, blank=True)
    district = models.CharField(max_length=120, blank=True)
    country = models.CharField(max_length=80, blank=True, default="India")
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True, validators=[MinValueValidator(-180), MaxValueValidator(180)])
    is_active = models.BooleanField(default=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    city = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=80, blank=True)
    pin_code = models.CharField(max_length=10, blank=True)
    phone = models.CharField(max_length=20, blank=True, validators=[validate_contact_number])
    upi_id = models.CharField(max_length=255, blank=True)
    upi_merchant_code = models.CharField(
        max_length=4, blank=True,
        validators=[RegexValidator(r"\A[0-9]{4}\Z", "Enter the four-digit merchant code issued by your UPI provider.")],
    )
    alternate_contact = models.CharField(max_length=20, blank=True, validators=[validate_contact_number])
    shop_type = models.CharField(max_length=24, choices=ShopType.choices, default=ShopType.OTHER)
    description = models.TextField(blank=True, max_length=1000)
    accepting_jobs = models.BooleanField(default=True)
    supports_bw = models.BooleanField(default=True)
    supports_color = models.BooleanField(default=True)
    supports_a4 = models.BooleanField(default=True)
    supports_a3 = models.BooleanField(default=True)
    supports_single_sided = models.BooleanField(default=True)
    supports_double_sided = models.BooleanField(default=True)
    supports_pdf = models.BooleanField(default=True)
    supports_images = models.BooleanField(default=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_shops")
    rejection_reason = models.TextField(blank=True, max_length=1000)
    qr_generated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.alternate_contact and self.alternate_contact == self.phone:
            raise ValidationError({"alternate_contact": "Alternate contact must differ from the primary contact."})

    @property
    def has_institution_features(self):
        return self.shop_type in {
            self.ShopType.COLLEGE_PRINT_CENTER,
            self.ShopType.COLLEGE_UNIVERSITY,
        }


class ShopRequestField(models.Model):
    """Extra information an institution asks customers to provide."""

    shop = models.ForeignKey(
        Shop,
        on_delete=models.CASCADE,
        related_name="request_fields",
    )
    label = models.CharField(max_length=80)
    placeholder = models.CharField(max_length=120, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "pk"]

    def __str__(self):
        return f"{self.shop.name} · {self.label}"


class ShopPricingTier(models.Model):
    """Per-page rate that applies from a chargeable-page threshold onward."""

    shop = models.ForeignKey(
        Shop,
        on_delete=models.CASCADE,
        related_name="pricing_tiers",
    )
    color_mode = models.CharField(max_length=5, blank=True, default="", choices=[("BW", "Black & White"), ("COLOR", "Colour")])
    paper_size = models.CharField(max_length=2, blank=True, default="", choices=[("A4", "A4"), ("A3", "A3")])
    min_pages = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        verbose_name="From page count",
    )
    rate_per_page = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(0.01)],
        verbose_name="Rate per page (₹)",
    )

    class Meta:
        ordering = ["min_pages", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "color_mode", "paper_size", "min_pages"],
                name="unique_shop_print_pricing_threshold",
            ),
            models.CheckConstraint(
                condition=(models.Q(color_mode="", paper_size="") | models.Q(color_mode__in=["BW", "COLOR"], paper_size__in=["A4", "A3"])),
                name="valid_shop_pricing_combination",
            ),
        ]

    def __str__(self):
        mode = f"{self.get_color_mode_display()} {self.paper_size}" if self.color_mode else "All prints"
        return f"{self.shop.name} · {mode} · {self.min_pages}+ pages @ ₹{self.rate_per_page}"


class StaffProfile(models.Model):
    """Historical profile records; these roles do not grant application access."""
    class Role(models.TextChoices):
        SUPERADMIN = "SUPERADMIN", "Superadmin"
        SHOP_ADMIN = "SHOP_ADMIN", "Shop admin"
        STAFF = "STAFF", "Staff"

    uuid = models.UUIDField(default=uuidlib.uuid4, unique=True, editable=False)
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

    uuid = models.UUIDField(default=uuidlib.uuid4, unique=True, editable=False)
    request_code = models.CharField(max_length=4, db_index=True)
    upload_batch = models.UUIDField(null=True, blank=True, editable=False, db_index=True)
    customer_name = models.CharField(max_length=100)
    comment = models.CharField(max_length=1000, blank=True, default="")
    shop = models.ForeignKey(Shop, on_delete=models.PROTECT, related_name="print_jobs", db_index=True)
    original_filename = models.CharField(max_length=255)
    document = models.FileField(upload_to=print_job_upload_path, max_length=500, blank=True)
    file_type = models.CharField(max_length=20)
    file_size = models.PositiveBigIntegerField()
    copies = models.PositiveSmallIntegerField(default=1)
    actual_copies = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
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
    request_metadata = models.JSONField(default=list, blank=True)
    document_page_count = models.PositiveIntegerField(null=True, blank=True)
    billable_pages = models.PositiveIntegerField(null=True, blank=True)
    rate_per_page = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    estimated_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["shop", "status", "-created_at"]),
                   models.Index(fields=["shop", "status", "printed_at"], name="printjob_shop_completion_idx")]
        constraints = [models.CheckConstraint(condition=models.Q(actual_copies__isnull=True) | models.Q(actual_copies__gte=1), name="actual_copies_positive")]

    @property
    def effective_copies(self):
        return self.actual_copies if self.actual_copies is not None else self.copies

    @property
    def physical_pages(self):
        if self.billable_pages is not None:
            return self.billable_pages
        if self.document_page_count is not None and not self.page_range:
            return self.document_page_count * self.effective_copies
        return None

    @property
    def can_adjust_print_details(self):
        from datetime import timedelta
        return (self.status == self.Status.COMPLETED and self.printed_at is not None
                and self.printed_at <= timezone.now() < self.printed_at + timedelta(hours=24))

    def __str__(self):
        return f"{self.request_code} · {self.original_filename}"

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


class PrintSubmission(models.Model):
    class Status(models.TextChoices):
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="print_submissions")
    session_key_hash = models.CharField(max_length=64)
    submission_token = models.CharField(max_length=64)
    upload_batch = models.UUIDField(default=uuidlib.uuid4, editable=False, db_index=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PROCESSING, db_index=True)
    first_job = models.ForeignKey(PrintJob, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["shop", "session_key_hash", "submission_token"],
            name="unique_print_submission_token",
        )]


class ResumableUpload(models.Model):
    class Status(models.TextChoices):
        UPLOADING = "UPLOADING", "Uploading"
        COMPLETING = "COMPLETING", "Completing"
        COMPLETED = "COMPLETED", "Completed"
        ABORTED = "ABORTED", "Aborted"
        FAILED = "FAILED", "Failed"

    uuid = models.UUIDField(default=uuidlib.uuid4, unique=True, editable=False)
    shop = models.ForeignKey(Shop, on_delete=models.CASCADE, related_name="resumable_uploads")
    session_key_hash = models.CharField(max_length=64, db_index=True)
    submission_token = models.CharField(max_length=64)
    upload_batch = models.UUIDField(default=uuidlib.uuid4, editable=False, db_index=True)
    preferences = models.JSONField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.UPLOADING, db_index=True)
    first_job = models.ForeignKey(PrintJob, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    error_message = models.CharField(max_length=255, blank=True)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["shop", "session_key_hash", "status"])]


class ResumableUploadFile(models.Model):
    class Status(models.TextChoices):
        UPLOADING = "UPLOADING", "Uploading"
        COMPLETED = "COMPLETED", "Completed"
        ABORTED = "ABORTED", "Aborted"

    uuid = models.UUIDField(default=uuidlib.uuid4, unique=True, editable=False)
    upload = models.ForeignKey(ResumableUpload, on_delete=models.CASCADE, related_name="files")
    job_uuid = models.UUIDField(default=uuidlib.uuid4, unique=True, editable=False)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=150)
    file_size = models.PositiveBigIntegerField()
    object_key = models.CharField(max_length=500, unique=True)
    multipart_upload_id = models.TextField()
    part_size = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.UPLOADING, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "pk"]
