import io
import secrets
from datetime import timedelta

import qrcode
from PIL import Image, ImageDraw, ImageFont
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.db.models.functions import TruncDate
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from printing.models import PrintJob, Shop
from core.throttling import request_allowed
from .forms import (
    AccountForm,
    OpeningHourFormSet,
    OwnerRegistrationForm,
    ShopSettingsForm,
    ShopSetupForm,
)
from .models import BusinessProfile, ShopOpeningHour
from .services import audit, unique_shop_slug

User = get_user_model()
QR_CACHE_MAX_AGE = 365 * 24 * 60 * 60


def qr_cache_version(request):
    """Return a non-sensitive cache key that lasts for this login session."""
    version = request.session.get("qr_cache_version")
    if not version:
        version = secrets.token_urlsafe(12)
        request.session["qr_cache_version"] = version
    return version


def _owner_shop(request):
    if request.user.is_superuser:
        shop_uuid = request.GET.get("shop")
        if shop_uuid:
            return get_object_or_404(Shop, uuid=shop_uuid)
    return get_object_or_404(Shop, owner=request.user)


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
                terms_accepted_at=timezone.now(),
            )
            audit("OWNER_REGISTERED", actor=user, metadata={"email": email})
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
                    shop=shop, day_of_week=day, is_closed=True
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
    if request.user.is_superuser and not request.GET.get("shop"):
        return redirect("platform:dashboard")
    if (
        not request.user.is_superuser
        and not Shop.objects.filter(owner=request.user).exists()
    ):
        return redirect("business:setup")
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        return render(request, "business/store_status.html", {"shop": shop})
    today = timezone.localdate()
    jobs = shop.print_jobs.all()
    stats = jobs.aggregate(
        today=Count("pk", filter=Q(created_at__date=today)),
        pending=Count("pk", filter=Q(status=PrintJob.Status.PENDING)),
        printing=Count("pk", filter=Q(status=PrintJob.Status.PRINTING)),
        completed_today=Count(
            "pk", filter=Q(status=PrintJob.Status.COMPLETED, printed_at__date=today)
        ),
        expired_today=Count(
            "pk", filter=Q(status=PrintJob.Status.EXPIRED, updated_at__date=today)
        ),
    )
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
    jobs = _dashboard_active_jobs(shop)[:8]
    response = render(
        request, "business/_dashboard_job_rows.html", {"recent_jobs": jobs}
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
    for day, _label in ShopOpeningHour.Day.choices:
        ShopOpeningHour.objects.get_or_create(
            shop=shop, day_of_week=day, defaults={"is_closed": True}
        )
    form = ShopSettingsForm(request.POST or None, instance=shop)
    formset = OpeningHourFormSet(request.POST or None, instance=shop, prefix="hours")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        form.save()
        formset.save()
        audit("STORE_SETTINGS_UPDATED", actor=request.user, shop=shop, obj=shop)
        messages.success(request, "Store settings updated.")
        return redirect("business:settings")
    return render(
        request,
        "business/settings.html",
        {"shop": shop, "form": form, "formset": formset},
    )


@login_required(login_url="login")
def qr_page(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        messages.error(
            request, "QR publishing is available after your store is approved."
        )
        return redirect("business:dashboard")
    if not shop.qr_generated_at:
        shop.qr_generated_at = timezone.now()
        shop.save(update_fields=["qr_generated_at"])
        audit("QR_GENERATED", actor=request.user, shop=shop, obj=shop)
    upload_url = request.build_absolute_uri(
        reverse("printing:shop_upload", args=[shop.slug])
    )
    return render(
        request,
        "business/qr.html",
        {
            "shop": shop,
            "upload_url": upload_url,
            "qr_cache_version": qr_cache_version(request),
        },
    )


def _qr_response(request, shop, download=False):
    upload_url = request.build_absolute_uri(
        reverse("printing:shop_upload", args=[shop.slug])
    )
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=14, border=4
    )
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
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        raise Http404("QR unavailable")
    return _qr_response(request, shop, request.GET.get("download") == "1")


def _poster_font(size, bold=False):
    filenames = (
        ("DejaVuSans-Bold.ttf", "Arial Bold.ttf")
        if bold
        else ("DejaVuSans.ttf", "Arial.ttf")
    )
    for filename in filenames:
        try:
            return ImageFont.truetype(filename, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _centered_text(draw, xy_y, text, font, fill, canvas_width=1400):
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(
        ((canvas_width - (box[2] - box[0])) / 2, xy_y), text, font=font, fill=fill
    )


@login_required(login_url="login")
def qr_poster_image(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        raise Http404("QR unavailable")
    upload_url = request.build_absolute_uri(
        reverse("printing:shop_upload", args=[shop.slug])
    )
    qr = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_Q, box_size=18, border=4
    )
    qr.add_data(upload_url)
    qr.make(fit=True)
    qr_image = qr.make_image(fill_color="#102019", back_color="white").convert("RGB")
    qr_image = qr_image.resize((760, 760), Image.Resampling.NEAREST)

    poster = Image.new("RGB", (1400, 1800), "#F8FAF5")
    draw = ImageDraw.Draw(poster)
    draw.rounded_rectangle(
        (70, 70, 1330, 1730), radius=38, fill="white", outline="#DCE7D7", width=4
    )
    draw.rounded_rectangle((120, 120, 210, 210), radius=20, fill="#102019")
    logo_font = _poster_font(54, bold=True)
    draw.text((147, 132), "P", font=logo_font, fill="#C9F45C")
    draw.text((240, 135), "Printeze", font=_poster_font(54, bold=True), fill="#17251F")
    _centered_text(draw, 300, shop.name.upper(), _poster_font(64, bold=True), "#17251F")
    _centered_text(
        draw, 390, "CUSTOMER UPLOAD QR", _poster_font(28, bold=True), "#5F7067"
    )
    poster.paste(qr_image, (320, 500))
    _centered_text(
        draw,
        1315,
        "Scan to upload your document",
        _poster_font(42, bold=True),
        "#17251F",
    )
    _centered_text(draw, 1385, upload_url, _poster_font(24), "#657069")
    draw.line((200, 1490, 1200, 1490), fill="#DCE7D7", width=3)
    _centered_text(
        draw,
        1540,
        "Scan. Upload. Print. Deleted.",
        _poster_font(31, bold=True),
        "#2F6B4F",
    )
    _centered_text(
        draw,
        1610,
        "A simple, private way to send files for printing.",
        _poster_font(24),
        "#657069",
    )
    output = io.BytesIO()
    poster.save(output, format="PNG", optimize=True)
    response = HttpResponse(output.getvalue(), content_type="image/png")
    response["Content-Disposition"] = (
        f'attachment; filename="printeze-{shop.slug}-qr-poster.png"'
    )
    return response


@login_required(login_url="login")
def qr_poster(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        raise Http404("QR unavailable")
    return render(
        request,
        "business/qr_poster.html",
        {
            "shop": shop,
            "qr_cache_version": qr_cache_version(request),
        },
    )


@login_required(login_url="login")
def analytics(request):
    shop = _owner_shop(request)
    if not request.user.is_superuser and shop.status != Shop.Status.ACTIVE:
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
    daily = (
        jobs.filter(created_at__date__gte=today - timedelta(days=6))
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(total=Count("pk"))
        .order_by("day")
    )
    return render(
        request,
        "business/analytics.html",
        {"shop": shop, "stats": stats, "daily": daily},
    )


@login_required(login_url="login")
def activity(request):
    shop = _owner_shop(request)
    if not request.user.is_superuser and shop.status != Shop.Status.ACTIVE:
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
    form = AccountForm(
        request.POST or None,
        initial={"full_name": request.user.get_full_name(), "phone": profile.phone},
    )
    if request.method == "POST" and form.is_valid():
        request.user.first_name = form.cleaned_data["full_name"]
        request.user.save(update_fields=["first_name"])
        profile.phone = form.cleaned_data["phone"]
        profile.save(update_fields=["phone"])
        messages.success(request, "Account details updated.")
        return redirect("business:account")
    return render(
        request,
        "business/account.html",
        {"form": form, "profile": profile, "shop": shop},
    )
