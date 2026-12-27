import io
import time
import secrets
from datetime import time, timedelta
from urllib.parse import urlencode

import qrcode
from django.contrib import messages
from django.contrib.auth import get_user_model, login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.db.models.functions import TruncDate
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from printing.models import PrintJob, Shop
from printing.services import expire_stale_print_jobs
from core.throttling import request_allowed
from .forms import (
    AccountForm,
    ChangePasswordForm,
    OpenTimingFormSet,
    SelectablePricingTierFormSet,
    OwnerRegistrationForm,
    ReportPeriodForm,
    RequestFieldFormSet,
    ShopSettingsForm,
    ShopSetupForm,
)
from .models import BusinessProfile, QRDesign, ShopOpeningHour
from .qr_poster import (
    POSTER_SIZE,
    PRESET_COLORS,
    PREVIEW_SIZE,
    PosterSettings,
    public_upload_url,
    render_poster,
    validate_settings,
)
from .report_exports import csv_response, metadata_text, pdf_response
from .services import audit, build_activity_report, completed_today_stats, resolve_report_period, unique_shop_slug

User = get_user_model()
QR_CACHE_MAX_AGE = 365 * 24 * 60 * 60


def qr_cache_version(request):
    """Return a non-sensitive cache key that lasts for this login session."""
    version = request.session.get("qr_cache_version")
    if not version:
        version = secrets.token_urlsafe(12)
        request.session["qr_cache_version"] = version
    return version


def _owner_shop(request, *, allow_archived=False):
    if request.user.is_superuser:
        raise PermissionDenied("Platform administrators cannot access shop operations.")
    shop = get_object_or_404(Shop, owner=request.user)
    if shop.status == Shop.Status.ARCHIVED and not allow_archived:
        raise PermissionDenied("This shop is no longer available for operations.")
    return shop


def _qr_shop(request):
    if request.user.is_superuser:
        shop_uuid = request.GET.get("shop")
        if not shop_uuid:
            raise Http404("Select a shop for QR administration.")
        try:
            return get_object_or_404(Shop, uuid=shop_uuid)
        except ValidationError as exc:
            raise Http404("Shop unavailable") from exc
    return _owner_shop(request)


def _qr_is_available(request, shop):
    return shop.status != Shop.Status.ARCHIVED and (request.user.is_superuser or shop.status == Shop.Status.ACTIVE)


def build_qr_page_context(request, shop, *, platform_mode=False):
    if not shop.qr_generated_at:
        shop.qr_generated_at = timezone.now()
        shop.save(update_fields=["qr_generated_at"])
        audit("QR_GENERATED", actor=request.user, shop=shop, obj=shop)
    design, _created = QRDesign.objects.get_or_create(shop=shop)
    settings_data = PosterSettings.from_model(design).as_dict()
    endpoint_suffix = f"?shop={shop.uuid}" if request.user.is_superuser else ""
    cache_version = qr_cache_version(request)
    image_params = {"v": cache_version}
    if request.user.is_superuser:
        image_params["shop"] = str(shop.uuid)
    return {
        "shop": shop,
        "upload_url": public_upload_url(shop),
        "qr_cache_version": cache_version,
        "qr_image_url": f"{reverse('business:qr_image')}?{urlencode(image_params)}",
        "design": settings_data,
        "default_design": PosterSettings().as_dict(),
        "preset_colors": PRESET_COLORS,
        "endpoint_suffix": endpoint_suffix,
        "platform_mode": platform_mode,
    }


def _dashboard_active_jobs(shop):
    return (
        shop.print_jobs.filter(
            status__in=[
                PrintJob.Status.PENDING,
                PrintJob.Status.PRINTING,
            ]
        )
        .annotate(
            dashboard_priority=Case(
                When(
                    status=PrintJob.Status.PENDING,
                    then=Value(0),
                ),
                When(
                    status=PrintJob.Status.PRINTING,
                    then=Value(1),
                ),
                default=Value(2),
                output_field=IntegerField(),
            )
        )
        .order_by(
            "dashboard_priority",
            "-created_at",
        )
    )


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return render(
            request,
            "business/register.html",
            {"form": OwnerRegistrationForm(), "already_signed_in": True},
        )
    if request.method == "POST" and not request_allowed(
        request, "owner-registration", limit=10, window_seconds=3600
    ):
        return render(
            request,
            "business/token_error.html",
            {"message": "Too many registration attempts. Please wait and try again."},
            status=429,
        )
    form = OwnerRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                email = form.cleaned_data["email"]
                user = User.objects.create_user(
                    username=email,
                    email=email,
                    password=form.cleaned_data["password1"],
                    first_name=form.cleaned_data["full_name"],
                    is_active=True,
                )
                BusinessProfile.objects.create(
                    user=user,
                    phone=form.cleaned_data["phone"],
                    mobile_number=form.cleaned_data["phone"],
                    terms_accepted_at=timezone.now(),
                )
                audit("OWNER_REGISTERED", actor=user, metadata={"email": email})
        except IntegrityError:
            form.add_error("phone", "This mobile number is already associated with another account.")
        else:
            login(request, user, backend="accounts.backends.EmailOrUsernameBackend")
            messages.success(
                request,
                "Your shopkeeper account was created. Add your store details to continue.",
            )
            return redirect("business:setup")
    return render(request, "business/register.html", {"form": form})


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def setup(request):
    if request.user.is_superuser:
        raise PermissionDenied("Platform administrators cannot register a shop.")
    if Shop.objects.filter(owner=request.user).exists():
        return redirect("business:dashboard")
    form = ShopSetupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)
            if Shop.objects.filter(owner=request.user).exists():
                return redirect("business:dashboard")
            shop = form.save(commit=False)
            shop.owner = request.user
            shop.slug = unique_shop_slug(shop.name)
            shop.status = Shop.Status.PENDING_APPROVAL
            shop.is_active = False
            shop.accepting_jobs = False
            shop.submitted_at = timezone.now()
            shop.save()
            for day, _label in ShopOpeningHour.Day.choices:
                ShopOpeningHour.objects.create(
                    shop=shop, day_of_week=day, opening_time=time(9), closing_time=time(17)
                )
            audit("SHOP_CREATED", actor=request.user, shop=shop, obj=shop)
            audit("SHOP_SUBMITTED", actor=request.user, shop=shop, obj=shop)
        send_mail(
            "Your Printeze store was submitted",
            f"{shop.name} has been submitted for approval. We will email you after review.",
            None,
            [request.user.email],
        )
        messages.success(request, "Store submitted successfully.")
        return redirect("business:dashboard")
    return render(request, "business/setup.html", {"form": form})


@login_required(login_url="login")
def dashboard(request):
    if request.user.is_superuser:
        return redirect("platform:dashboard")
    if (
        not request.user.is_superuser
        and not Shop.objects.filter(owner=request.user).exists()
    ):
        return redirect("business:setup")
    shop = _owner_shop(request, allow_archived=True)
    if shop.status != Shop.Status.ACTIVE:
        return render(request, "business/store_status.html", {"shop": shop})
    today = timezone.localdate()
    jobs = shop.print_jobs.all()
    expire_stale_print_jobs(jobs, retry_deletion=False)
    stats = jobs.aggregate(
        today=Count("pk", filter=Q(created_at__date=today)),
        pending=Count("pk", filter=Q(status=PrintJob.Status.PENDING)),
        printing=Count("pk", filter=Q(status=PrintJob.Status.PRINTING)),
        expired_today=Count(
            "pk", filter=Q(status=PrintJob.Status.EXPIRED, updated_at__date=today)
        ),
    )
    stats.update(completed_today_stats(jobs))
    checklist = {
        "approved": shop.status == Shop.Status.ACTIVE,
        "configured": any((shop.supports_bw, shop.supports_color)),
        "qr": bool(shop.qr_generated_at),
    }
    recent_jobs = _dashboard_active_jobs(shop)[:8]
    return render(
        request,
        "business/dashboard.html",
        {
            "shop": shop,
            "stats": stats,
            "checklist": checklist,
            "recent_jobs": recent_jobs,
        },
    )


@login_required(login_url="login")
@require_GET
def dashboard_jobs_fragment(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        raise PermissionDenied("An active shop is required.")
    expire_stale_print_jobs(shop.print_jobs.all(), retry_deletion=False)
    jobs = _dashboard_active_jobs(shop)[:8]
    response = render(
        request,
        "business/_dashboard_job_rows.html",
        {"recent_jobs": jobs, "shop": shop},
    )
    response["Cache-Control"] = "private, no-store"
    return response


@login_required(login_url="login")
@require_POST
def submit_shop(request):
    shop = _owner_shop(request)
    if shop.status not in {Shop.Status.DRAFT, Shop.Status.REJECTED}:
        messages.error(
            request, "This store cannot be submitted from its current status."
        )
    else:
        shop.status = Shop.Status.PENDING_APPROVAL
        shop.is_active = False
        shop.accepting_jobs = False
        shop.submitted_at = timezone.now()
        shop.rejection_reason = ""
        shop.save(
            update_fields=[
                "status",
                "is_active",
                "accepting_jobs",
                "submitted_at",
                "rejection_reason",
            ]
        )
        audit("SHOP_SUBMITTED", actor=request.user, shop=shop, obj=shop)
        send_mail(
            "Your Printeze store was submitted",
            f"{shop.name} has been submitted for approval. We will email you after review.",
            None,
            [request.user.email],
        )
        messages.success(request, "Your store has been submitted to Printeze.")
    return redirect("business:dashboard")


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def settings_view(request):
    shop = _owner_shop(request)
    if shop.status == Shop.Status.SUSPENDED:
        return redirect("business:dashboard")
    for day, _label in ShopOpeningHour.Day.choices:
        ShopOpeningHour.objects.get_or_create(
            shop=shop, day_of_week=day, defaults={"is_closed": False, "opening_time": time(9), "closing_time": time(17)}
        )
    form = ShopSettingsForm(request.POST or None, instance=shop)
    formset = OpenTimingFormSet(request.POST or None, instance=shop, prefix="hours")
    pricing_formset = SelectablePricingTierFormSet(
        request.POST or None,
        instance=shop,
        prefix="pricing",
    )
    request_field_formset = None
    if shop.has_institution_features:
        request_field_formset = RequestFieldFormSet(
            request.POST or None,
            instance=shop,
            prefix="request-fields",
        )
    request_fields_valid = (
        request_field_formset is None or request_field_formset.is_valid()
    )
    if (
        request.method == "POST"
        and form.is_valid()
        and formset.is_valid()
        and pricing_formset.is_valid()
        and request_fields_valid
    ):
        with transaction.atomic():
            form.save()
            formset.save()
            pricing_formset.save()
            if request_field_formset is not None:
                request_field_formset.save()
            audit("STORE_SETTINGS_UPDATED", actor=request.user, shop=shop, obj=shop)
        messages.success(request, "Store settings updated.")
        return redirect("business:settings")
    return render(
        request,
        "business/settings.html",
        {
            "shop": shop,
            "form": form,
            "formset": formset,
            "pricing_formset": pricing_formset,
            "request_field_formset": request_field_formset,
        },
    )


@login_required(login_url="login")
def qr_page(request):
    shop = _qr_shop(request)
    if request.user.is_superuser:
        return redirect("platform:shop_qr", shop_uuid=shop.uuid)
    if shop.status != Shop.Status.ACTIVE:
        messages.error(
            request, "QR publishing is available after your store is approved."
        )
        return redirect("business:dashboard")
    return render(request, "business/qr.html", build_qr_page_context(request, shop))


def _qr_response(request, shop, download=False):
    upload_url = public_upload_url(shop)
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=14, border=4)
    qr.add_data(upload_url)
    qr.make(fit=True)
    image = qr.make_image(fill_color="#102019", back_color="white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    response = HttpResponse(output.getvalue(), content_type="image/png")
    disposition = "attachment" if download else "inline"
    response["Content-Disposition"] = (
        f'{disposition}; filename="printeze-{shop.slug}-qr.png"'
    )
    supplied_version = request.GET.get("v", "")
    if supplied_version and secrets.compare_digest(
        supplied_version, qr_cache_version(request)
    ):
        response["Cache-Control"] = f"private, max-age={QR_CACHE_MAX_AGE}, immutable"
    else:
        response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required(login_url="login")
def qr_image(request):
    shop = _qr_shop(request)
    if not _qr_is_available(request, shop):
        raise Http404("QR unavailable")
    return _qr_response(request, shop, request.GET.get("download") == "1")


def _saved_poster_settings(shop):
    design, _created = QRDesign.objects.get_or_create(shop=shop)
    return PosterSettings.from_model(design)


def _request_poster_settings(request, shop):
    saved = _saved_poster_settings(shop)
    if not request.GET:
        return saved
    return validate_settings(request.GET, base=saved)


def _validation_response(exc):
    errors = getattr(exc, "message_dict", {"settings": exc.messages})
    return JsonResponse({"ok": False, "errors": errors}, status=400)


def _png_response(image, filename, *, attachment, dpi=300):
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True, dpi=(dpi, dpi))
    response = HttpResponse(output.getvalue(), content_type="image/png")
    disposition = "attachment" if attachment else "inline"
    response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    response["Cache-Control"] = "private, no-store"
    return response


@login_required(login_url="login")
def qr_poster_image(request):
    shop = _qr_shop(request)
    if not _qr_is_available(request, shop):
        raise Http404("QR unavailable")
    try:
        design = _request_poster_settings(request, shop)
    except ValidationError as exc:
        return _validation_response(exc)
    poster = render_poster(shop, design, POSTER_SIZE)
    return _png_response(
        poster,
        f"printeze-{shop.slug}-qr-poster.png",
        attachment=request.GET.get("inline") != "1",
    )


@login_required(login_url="login")
@require_GET
def qr_poster_preview(request):
    shop = _qr_shop(request)
    if not _qr_is_available(request, shop):
        raise Http404("QR unavailable")
    try:
        design = _request_poster_settings(request, shop)
    except ValidationError as exc:
        return _validation_response(exc)
    poster = render_poster(shop, design, PREVIEW_SIZE)
    return _png_response(poster, f"printeze-{shop.slug}-qr-preview.png", attachment=False, dpi=120)


@login_required(login_url="login")
@require_POST
def qr_design_save(request):
    shop = _qr_shop(request)
    if not _qr_is_available(request, shop):
        raise Http404("QR unavailable")
    try:
        validated = validate_settings(request.POST, base=_saved_poster_settings(shop))
    except ValidationError as exc:
        return _validation_response(exc)
    design, _created = QRDesign.objects.get_or_create(shop=shop)
    for field, value in validated.as_dict().items():
        setattr(design, field, value)
    design.save()
    audit("QR_DESIGN_UPDATED", actor=request.user, shop=shop, obj=shop)
    return JsonResponse({"ok": True, "settings": validated.as_dict(), "updated_at": design.updated_at.isoformat()})


@login_required(login_url="login")
@require_POST
def qr_design_reset(request):
    shop = _qr_shop(request)
    if not _qr_is_available(request, shop):
        raise Http404("QR unavailable")
    defaults = PosterSettings()
    design, _created = QRDesign.objects.get_or_create(shop=shop)
    for field, value in defaults.as_dict().items():
        setattr(design, field, value)
    design.save()
    audit("QR_DESIGN_RESET", actor=request.user, shop=shop, obj=shop)
    return JsonResponse({"ok": True, "settings": defaults.as_dict(), "updated_at": design.updated_at.isoformat()})


@login_required(login_url="login")
def qr_poster(request):
    shop = _qr_shop(request)
    if not _qr_is_available(request, shop):
        raise Http404("QR unavailable")
    try:
        design = _request_poster_settings(request, shop)
    except ValidationError as exc:
        return _validation_response(exc)
    params = design.as_dict()
    if request.user.is_superuser:
        params["shop"] = str(shop.uuid)
    params["inline"] = "1"
    poster_url = f"{reverse('business:qr_poster_image')}?{urlencode(params)}"
    return render(request, "business/qr_poster.html", {"shop": shop, "poster_url": poster_url})


@login_required(login_url="login")
def analytics(request, *, export_format=None):
    try:
        shop = _owner_shop(request)
    except ValidationError:
        raise Http404("Shop unavailable")
    if shop.status != Shop.Status.ACTIVE:
        return redirect("business:dashboard")
    jobs = shop.print_jobs.all()
    today = timezone.localdate()
    week_start = today - timedelta(days=today.weekday())
    stats = jobs.aggregate(
        today=Count("pk", filter=Q(created_at__date=today)),
        week=Count("pk", filter=Q(created_at__date__gte=week_start)),
        completed=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED)),
        expired=Count("pk", filter=Q(status=PrintJob.Status.EXPIRED)),
        cancelled=Count("pk", filter=Q(status=PrintJob.Status.CANCELLED)),
        bw=Count("pk", filter=Q(color_mode=PrintJob.ColorMode.BW)),
        color=Count("pk", filter=Q(color_mode=PrintJob.ColorMode.COLOR)),
    )
    daily = list(
        jobs.filter(created_at__date__gte=today - timedelta(days=13))
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(total=Count("pk"))
        .order_by("day")
    )
    params = request.GET.copy()
    # Keep production all-history and date-only bookmarks working.
    if "period" not in params and params.get("range") == "all":
        params["period"] = "all"
    if "period" not in params and not any(key in params for key in ("start_date", "end_date", "month", "year")):
        params["period"] = "day"
        if "date" not in params:
            params["date"] = today.isoformat()
    form = ReportPeriodForm(params)
    valid = form.is_valid()
    export = export_format or request.GET.get("export")
    if export is not None and export not in {"pdf", "excel"}:
        form.add_error(None, "Choose a PDF or Excel export.")
        valid = False
    report, report_jobs, export_query = None, None, ""
    years = {value.year for value in jobs.dates("created_at", "year")}
    years.update(value.year for value in jobs.dates("printed_at", "year"))
    years.add(today.year)
    if valid:
        period = resolve_report_period(form.cleaned_data)
        report = build_activity_report(shop, period)
        if period["start"] is not None:
            years.add(period["start"].year)
        if export:
            response = pdf_response(shop, report) if export == "pdf" else csv_response(shop, report)
            # Existing download routes retain their established daily/history filenames.
            if export_format and "period" not in request.GET:
                suffix = period["start"].date().isoformat() if period["kind"] == "day" else "all-history"
                extension = "pdf" if export == "pdf" else "csv"
                response["Content-Disposition"] = f'attachment; filename="{shop.slug}-report-{suffix}.{extension}"'
            response["Cache-Control"] = "private, no-store"
            response["X-Content-Type-Options"] = "nosniff"
            return response
        filter_params = period["params"].copy()
        export_query = urlencode(filter_params)
        report_jobs = Paginator(report["jobs"], 50).get_page(request.GET.get("page"))
    if report_jobs is not None:
        for job in report_jobs:
            job.report_metadata = metadata_text(job)
    response = render(
        request,
        "business/analytics.html",
        {"shop": shop, "stats": stats, "daily": daily, "report_form": form,
         "report": report, "report_jobs": report_jobs, "export_query": export_query,
         "report_years": sorted(years, reverse=True), "today": today},
        status=200 if valid else 400,
    )
    response["Cache-Control"] = "private, no-store"
    return response


@login_required(login_url="login")
@require_GET
def analytics_csv(request):
    return analytics(request, export_format="excel")


@login_required(login_url="login")
@require_GET
def analytics_pdf(request):
    return analytics(request, export_format="pdf")


@login_required(login_url="login")
def activity(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        return redirect("business:dashboard")
    return render(
        request,
        "business/activity.html",
        {"shop": shop, "events": shop.audit_logs.select_related("actor")[:100]},
    )


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def account(request):
    profile = getattr(request.user, "business_profile", None)
    if not profile:
        raise Http404("Owner account unavailable")
    shop = _owner_shop(request)
    action = request.POST.get("action") if request.method == "POST" else None
    form = AccountForm(
        request.POST if action == "profile" else None,
        profile=profile,
        initial={
            "full_name": request.user.get_full_name(),
            "mobile_number": profile.mobile_number or "",
            "upi_id": shop.upi_id,
            "upi_merchant_code": shop.upi_merchant_code,
        },
    )
    password_form = ChangePasswordForm(
        request.user,
        request.POST if action == "password" else None,
    )
    if action == "profile" and form.is_valid():
        try:
            with transaction.atomic():
                locked_profile = BusinessProfile.objects.select_for_update().get(pk=profile.pk)
                mobile = form.cleaned_data["mobile_number"]
                request.user.first_name = form.cleaned_data["full_name"]
                request.user.save(update_fields=["first_name"])
                if mobile:
                    locked_profile.phone = mobile
                locked_profile.mobile_number = mobile
                locked_profile.save(update_fields=["phone", "mobile_number"])
                shop.upi_id = form.cleaned_data["upi_id"]
                shop.upi_merchant_code = form.cleaned_data["upi_merchant_code"]
                shop.save(update_fields=["upi_id", "upi_merchant_code"])
        except IntegrityError:
            form.add_error("mobile_number", "This mobile number is already associated with another account.")
        else:
            messages.success(request, "Account details updated.")
            return redirect("business:account")
    elif action == "password" and password_form.is_valid():
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            user.set_password(password_form.cleaned_data["new_password1"])
            user.save(update_fields=["password"])
            audit("ACCOUNT_PASSWORD_CHANGED", actor=user, shop=shop, obj=user)
        update_session_auth_hash(request, user)
        messages.success(request, "Your password was changed successfully.")
        return redirect("business:account")
    return render(
        request,
        "business/account.html",
        {"form": form, "password_form": password_form, "profile": profile, "shop": shop},
    )
