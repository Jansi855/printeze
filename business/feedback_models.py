from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class PrintShopFeedback(models.Model):
    class Feature(models.TextChoices):
        QR_SCANNING = "qr_scanning", "QR Scanning"
        PRINT_REQUESTS = "print_requests", "Print Requests"
        DASHBOARD = "dashboard", "Dashboard"
        OTHER = "other", "Other"

    RATING_CHOICES = [(1, "Poor"), (2, "Fair"), (3, "Okay"), (4, "Good"), (5, "Excellent")]

    shop = models.ForeignKey("printing.Shop", on_delete=models.PROTECT, related_name="feedback")
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="print_shop_feedback")
    rating = models.PositiveSmallIntegerField(choices=RATING_CHOICES, validators=[MinValueValidator(1), MaxValueValidator(5)])
    features_used = models.JSONField(default=list, blank=True)
    worked_well = models.TextField(blank=True)
    improvements = models.TextField(blank=True)
    had_issue = models.BooleanField()
    issue_description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self):
        super().clean()
        errors = {}
        if not isinstance(self.features_used, list) or any(
            feature not in self.Feature.values for feature in self.features_used
        ):
            errors["features_used"] = "Select only the available features."
        if self.had_issue and not self.issue_description.strip():
            errors["issue_description"] = "Describe the issue you faced."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.shop} · {self.rating}/5"
