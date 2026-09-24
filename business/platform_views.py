from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.conf import settings
from core.forms import SiteSettingsForm
from core.models import SiteSettings

from printing.models import PrintJob, Shop
from .services import transition_shop
from .views import build_qr_page_context


def platform_superuser_required(view):
    @wraps(view)
    @login_required(login_url="login")
    def wrapped(request, *args, **kwargs):
        if not request.user.is_active or not request.user.is_superuser:
            raise PermissionDenied("Platform access requires a Printeze superuser.")
        return view(request, *args, **kwargs)
    return wrapped


def _shop_queryset():
    return Shop.objects.select_related("owner", "owner__business_profile")


@platform_superuser_required
@require_http_methods(["GET", "POST"])
def site_settings(request):
    current, _ = SiteSettings.objects.get_or_create(pk=1, defaults={
        "contact_email": settings.SUPPORT_EMAIL, "terms_governing_law": settings.GOVERNING_LAW,
    })
    form = SiteSettingsForm(request.POST if request.method == "POST" else None, instance=current)
    if request.method == "POST":
        if form.is_valid():
            form.save()
            messages.success(request, "Site settings saved successfully.")
            return redirect("platform:site_settings")
        messages.error(request, "Please correct the errors below.")
    return render(request, "platform/site_settings.html", {"form": form})


@platform_superuser_required
@require_GET
def dashboard(request):
    shop_stats = Shop.objects.aggregate(
        total=Count("pk"),
        pending=Count("pk", filter=Q(status=Shop.Status.PENDING_APPROVAL)),
        active=Count("pk", filter=Q(status=Shop.Status.ACTIVE)),
        suspended=Count("pk", filter=Q(status=Shop.Status.SUSPENDED)),
    )
    job_stats = PrintJob.objects.aggregate(
        total=Count("pk"),
        completed=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED)),
    )
    pending_shops = _shop_queryset().filter(status=Shop.Status.PENDING_APPROVAL).order_by("submitted_at", "created_at")[:8]
    recent_shops = _shop_queryset().order_by("-created_at")[:6]
    return render(request, "platform/dashboard.html", {
        "shop_stats": shop_stats, "job_stats": job_stats, "pending_shops": pending_shops, "recent_shops": recent_shops,
    })


@platform_superuser_required
@require_GET
def shops(request):
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").upper()
    queryset = _shop_queryset().order_by("-created_at")
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query) | Q(city__icontains=query) | Q(owner__email__icontains=query)
            | Q(owner__first_name__icontains=query) | Q(owner__last_name__icontains=query)
        )
    if status in Shop.Status.values:
        queryset = queryset.filter(status=status)
    return render(request, "platform/shops.html", {
        "shops": queryset[:200], "status_choices": Shop.Status.choices, "selected_status": status, "query": query,
    })


@platform_superuser_required
@require_GET
def approvals(request):
    pending_shops = _shop_queryset().filter(status=Shop.Status.PENDING_APPROVAL).order_by("submitted_at", "created_at")
    return render(request, "platform/approvals.html", {"pending_shops": pending_shops})


@platform_superuser_required
@require_GET
def shop_detail(request, shop_uuid):
    shop = get_object_or_404(_shop_queryset(), uuid=shop_uuid)
    job_stats = shop.print_jobs.aggregate(
        total=Count("pk"),
        pending=Count("pk", filter=Q(status=PrintJob.Status.PENDING)),
        completed=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED)),
        cancelled=Count("pk", filter=Q(status=PrintJob.Status.CANCELLED)),
        expired=Count("pk", filter=Q(status=PrintJob.Status.EXPIRED)),
    )
    return render(request, "platform/shop_detail.html", {"shop": shop, "job_stats": job_stats})


@platform_superuser_required
@require_GET
def shop_qr(request, shop_uuid):
    shop = get_object_or_404(_shop_queryset(), uuid=shop_uuid)
    return render(
        request,
        "platform/shop_qr.html",
        build_qr_page_context(request, shop, platform_mode=True),
    )


def _change_status(request, shop_uuid, target_status, success_message):
    shop = get_object_or_404(Shop, uuid=shop_uuid)
    try:
        transition_shop(
            actor=request.user,
            shop=shop,
            target_status=target_status,
            rejection_reason=request.POST.get("rejection_reason", ""),
            upload_url=request.build_absolute_uri(reverse("printing:shop_upload", args=[shop.slug])),
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, success_message.format(shop=shop.name))
    return redirect("platform:shop_detail", shop_uuid=shop.uuid)


@platform_superuser_required
@require_POST
def approve_shop(request, shop_uuid):
    return _change_status(request, shop_uuid, Shop.Status.ACTIVE, "Store approved successfully.")


@platform_superuser_required
@require_POST
def reject_shop(request, shop_uuid):
    return _change_status(request, shop_uuid, Shop.Status.REJECTED, "{shop} was rejected.")


@platform_superuser_required
@require_POST
def suspend_shop(request, shop_uuid):
    return _change_status(request, shop_uuid, Shop.Status.SUSPENDED, "{shop} was suspended.")


@platform_superuser_required
@require_POST
def reactivate_shop(request, shop_uuid):
    return _change_status(request, shop_uuid, Shop.Status.ACTIVE, "{shop} was reactivated.")


@platform_superuser_required
@require_GET
def reports(request):
    totals = PrintJob.objects.aggregate(
        total=Count("pk"),
        pending=Count("pk", filter=Q(status=PrintJob.Status.PENDING)),
        printing=Count("pk", filter=Q(status=PrintJob.Status.PRINTING)),
        completed=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED)),
        cancelled=Count("pk", filter=Q(status=PrintJob.Status.CANCELLED)),
        expired=Count("pk", filter=Q(status=PrintJob.Status.EXPIRED)),
    )
    by_shop = Shop.objects.annotate(
        total_requests=Count("print_jobs"),
        completed_requests=Count("print_jobs", filter=Q(print_jobs__status=PrintJob.Status.COMPLETED)),
        pending_requests=Count("print_jobs", filter=Q(print_jobs__status__in=[PrintJob.Status.PENDING, PrintJob.Status.PRINTING])),
    ).order_by("-total_requests", "name")[:100]
    shop_counts = Shop.objects.aggregate(
        total=Count("pk"), active=Count("pk", filter=Q(status=Shop.Status.ACTIVE)),
        pending=Count("pk", filter=Q(status=Shop.Status.PENDING_APPROVAL)),
    )
    return render(request, "platform/reports.html", {"totals": totals, "by_shop": by_shop, "shop_counts": shop_counts})
