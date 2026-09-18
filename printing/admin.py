from django.contrib import admin

from .models import PrintJob, Shop, StaffProfile


@admin.register(Shop)
class ShopAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    list_filter = ("is_active",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(StaffProfile)
class StaffProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "shop", "role", "is_active")
    list_filter = ("role", "shop", "is_active")


@admin.register(PrintJob)
class PrintJobAdmin(admin.ModelAdmin):
    list_display = ("request_code", "customer_name", "shop", "status", "copies", "created_at", "expires_at")
    list_filter = ("status", "shop", "color_mode", "paper_size")
    search_fields = ("request_code", "customer_name", "original_filename", "uuid")
    readonly_fields = ("uuid", "created_at", "updated_at", "printed_at")
