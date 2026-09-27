from django.contrib import admin, messages
from django.urls import reverse
from django.utils.html import format_html
from django.core.exceptions import ValidationError

from .models import Shop, ShopRequestField


class ShopRequestFieldInline(admin.TabularInline):
    model = ShopRequestField
    extra = 0


@admin.register(Shop)
class ShopAdmin(admin.ModelAdmin):
    list_display = ("name", "owner_display", "city", "status", "created_at", "submitted_at", "reports")
    list_select_related = ("owner",)
    list_filter = ("status", "is_active", "city")
    search_fields = ("name", "slug", "city", "owner__email")
    readonly_fields = ("uuid", "slug", "status", "created_at", "submitted_at", "reviewed_at", "reviewed_by")
    actions = ("approve_shops", "reject_shops", "suspend_shops", "reactivate_shops")
    inlines = (ShopRequestFieldInline,)

    def has_delete_permission(self, request, obj=None):
        # Use the typed-name Platform confirmation and archival policy.
        return False

    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.status == Shop.Status.ARCHIVED:
            return False
        return super().has_change_permission(request, obj)

    @admin.display(description="Reports")
    def reports(self, obj):
        return format_html('<a href="{}?shop={}">View activity</a>', reverse("platform:reports"), obj.uuid)

    @admin.display(description="Owner")
    def owner_display(self, obj):
        return obj.owner.email if obj.owner else "Unassigned"

    def _transition(self, request, queryset, status, action):
        from business.services import transition_shop
        changed = 0
        for shop in queryset:
            try:
                transition_shop(actor=request.user, shop=shop, target_status=status, rejection_reason=shop.rejection_reason,
                                upload_url=request.build_absolute_uri(f"/s/{shop.slug}/"))
            except ValidationError as exc:
                messages.warning(request, f"{shop.name} was not updated: {' '.join(exc.messages)}")
            else:
                changed += 1
        messages.success(request, f"{changed} store(s) updated.")

    @admin.action(description="Approve selected pending stores")
    def approve_shops(self, request, queryset): self._transition(request, queryset, Shop.Status.ACTIVE, "SHOP_APPROVED")
    @admin.action(description="Reject selected pending stores")
    def reject_shops(self, request, queryset): self._transition(request, queryset, Shop.Status.REJECTED, "SHOP_REJECTED")
    @admin.action(description="Suspend selected active stores")
    def suspend_shops(self, request, queryset): self._transition(request, queryset, Shop.Status.SUSPENDED, "SHOP_SUSPENDED")
    @admin.action(description="Reactivate selected suspended stores")
    def reactivate_shops(self, request, queryset): self._transition(request, queryset, Shop.Status.ACTIVE, "SHOP_REACTIVATED")
