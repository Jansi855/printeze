import logging
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods
from django.conf import settings
from core.forms import SiteSettingsForm
from core.models import SiteSettings

from printing.models import PrintJob, Shop
from .forms import PlatformReportForm
from .platform_reporting import build_platform_report, completed_count, platform_period
from .services import remove_shop, transition_shop
from .views import build_qr_page_context


logger = logging.getLogger(__name__)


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
        total=Count("pk", filter=~Q(status=Shop.Status.ARCHIVED)),
        pending=Count("pk", filter=Q(status=Shop.Status.PENDING_APPROVAL)),
        active=Count("pk", filter=Q(status=Shop.Status.ACTIVE)),
        suspended=Count("pk", filter=Q(status=Shop.Status.SUSPENDED)),
    )
    job_stats = PrintJob.objects.aggregate(
        total=Count("pk"),
        completed=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED)),
    )
    pending_shops = _shop_queryset().filter(status=Shop.Status.PENDING_APPROVAL).order_by("submitted_at", "created_at")[:8]
    recent_shops = _shop_queryset().exclude(status=Shop.Status.ARCHIVED).order_by("-created_at")[:6]
    today = timezone.localdate()
    activity = {
        "today": completed_count(None, platform_period({"period": "today"})),
        "month": completed_count(None, platform_period({"period": "month", "month": today.month, "year": today.year})),
        "year": completed_count(None, platform_period({"period": "year", "year": today.year})),
    }
    week_start = today - timedelta(days=6)
    week_period = platform_period({"period": "range", "start_date": week_start, "end_date": today})
    daily_counts = dict(
        PrintJob.objects.filter(
            status=PrintJob.Status.COMPLETED,
            printed_at__gte=week_period["start"],
            printed_at__lt=week_period["end"],
        ).order_by().annotate(day=TruncDate("printed_at"))
        .values("day").annotate(count=Count("pk")).values_list("day", "count")
    )
    peak = max(daily_counts.values(), default=0)
    activity_days = [
        {"label": (week_start + timedelta(days=offset)).strftime("%a"),
         "date": week_start + timedelta(days=offset),
         "count": daily_counts.get(week_start + timedelta(days=offset), 0),
         "height": round(100 * daily_counts.get(week_start + timedelta(days=offset), 0) / peak) if peak else 0}
        for offset in range(7)
    ]
    return render(request, "platform/dashboard.html", {
        "shop_stats": shop_stats, "job_stats": job_stats, "pending_shops": pending_shops,
        "recent_shops": recent_shops, "activity": activity, "activity_days": activity_days,
    })


@platform_superuser_required
@require_GET
def shops(request):
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").upper()
    queryset = _shop_queryset().annotate(total_jobs=Count("print_jobs")).order_by("-created_at")
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query) | Q(city__icontains=query) | Q(owner__email__icontains=query)
            | Q(owner__first_name__icontains=query) | Q(owner__last_name__icontains=query)
        )
    if status in Shop.Status.values:
        queryset = queryset.filter(status=status)
    elif status != "ALL":
        queryset = queryset.exclude(status=Shop.Status.ARCHIVED)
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
    today = timezone.localdate()
    activity = {
        "today": completed_count(shop, platform_period({"period": "today"})),
        "week": completed_count(shop, platform_period({
            "period": "range", "start_date": today - timedelta(days=today.weekday()),
            "end_date": today,
        })),
        "month": completed_count(shop, platform_period({"period": "month", "month": today.month, "year": today.year})),
        "year": completed_count(shop, platform_period({"period": "year", "year": today.year})),
    }
    if shop.status == Shop.Status.ARCHIVED:
        activity["total"] = shop.print_jobs.filter(status=PrintJob.Status.COMPLETED).count()
    return render(request, "platform/shop_detail.html", {"shop": shop, "activity": activity})


@platform_superuser_required
@require_GET
def shop_qr(request, shop_uuid):
    shop = get_object_or_404(_shop_queryset().exclude(status=Shop.Status.ARCHIVED), uuid=shop_uuid)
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
@require_http_methods(["GET", "POST"])
def delete_shop(request, shop_uuid):
    shop = get_object_or_404(_shop_queryset(), uuid=shop_uuid)
    if shop.status == Shop.Status.ARCHIVED:
        messages.error(request, "This shop has already been deleted from operations.")
        return redirect("platform:shop_detail", shop_uuid=shop.uuid)
    if request.method == "POST":
        try:
            result = remove_shop(actor=request.user, shop=shop,
                                 confirm_name=request.POST.get("confirm_name", ""))
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        except DatabaseError:
            logger.exception("Shop removal failed for shop %s", shop.uuid)
            messages.error(request, "The shop could not be removed. No records were changed. Please try again.")
        except Exception:
            logger.exception("Shop removal failed for shop %s", shop.uuid)
            messages.error(request, "The shop could not be removed. No records were changed. Please try again.")
        else:
            messages.success(request, "Application deleted." if result == "deleted" else
                             "Shop deleted from active operations. Historical records remain available.")
            return redirect("platform:shops")
    return render(request, "platform/shop_delete.html", {"shop": shop})


@platform_superuser_required
@require_GET
def reports(request):
    params = request.GET.copy()
    if not params.get("period"):
        params["period"] = "today"
    form = PlatformReportForm(params)
    report = None
    if form.is_valid():
        report = build_platform_report(form.cleaned_data["shop"], platform_period(form.cleaned_data))
    response = render(request, "platform/reports.html", {
        "form": form, "report": report,
        "selected_period": params["period"],
        "is_platform_scope": report is not None and form.cleaned_data["shop"] is None,
    }, status=200 if report else 400)
    response["Cache-Control"] = "private, no-store"
    return response
