from django.contrib import admin, messages
from django.core.mail import send_mail
from django.utils import timezone

from printing.models import Shop
from .models import AuditLog, BusinessProfile, ShopOpeningHour
from .services import audit


@admin.register(BusinessProfile)
class BusinessProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "phone", "mobile_number", "created_at")
    search_fields = ("user__email", "user__first_name", "phone", "mobile_number")
    readonly_fields = ("terms_accepted_at", "created_at")


@admin.register(ShopOpeningHour)
class ShopOpeningHourAdmin(admin.ModelAdmin):
    list_display = ("shop", "day_of_week", "is_closed", "opening_time", "closing_time")
    list_filter = ("shop", "is_closed")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "shop", "actor", "object_type", "created_at")
    list_filter = ("action", "shop")
    search_fields = ("action", "object_uuid", "actor__email")
    readonly_fields = ("uuid", "actor", "shop", "action", "object_type", "object_uuid", "metadata", "created_at")

    def get_queryset(self, request):
        return super().get_queryset(request).exclude(object_type="PrintJob")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


from .feedback_models import PrintShopFeedback


@admin.register(PrintShopFeedback)
class PrintShopFeedbackAdmin(admin.ModelAdmin):
    list_display = ("shop", "rating", "had_issue", "submitted_by", "created_at")
    list_filter = ("rating", "had_issue", "created_at")
    readonly_fields = ("created_at", "updated_at")
