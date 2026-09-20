import io
from datetime import timedelta

import qrcode
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import TruncDate
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from printing.models import PrintJob, Shop
from core.throttling import request_allowed
from .forms import AccountForm, OpeningHourFormSet, OwnerRegistrationForm, ShopSettingsForm, ShopSetupForm
from .models import BusinessProfile, ShopOpeningHour
from .services import audit, unique_shop_slug

User = get_user_model()


def _owner_shop(request):
    if request.user.is_superuser:
        shop_uuid = request.GET.get("shop")
        if shop_uuid:
            return get_object_or_404(Shop, uuid=shop_uuid)
    return get_object_or_404(Shop, owner=request.user)


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return render(request, "business/register.html", {"form": OwnerRegistrationForm(), "already_signed_in": True})
    if request.method == "POST" and not request_allowed(request, "owner-registration", limit=10, window_seconds=3600):
        return render(request, "business/token_error.html", {"message": "Too many registration attempts. Please wait and try again."}, status=429)
    form = OwnerRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            email = form.cleaned_data["email"]
            user = User.objects.create_user(username=email, email=email, password=form.cleaned_data["password1"],
                                            first_name=form.cleaned_data["full_name"], is_active=True)
            BusinessProfile.objects.create(
                user=user,
                phone=form.cleaned_data["phone"],
                terms_accepted_at=timezone.now(),
            )
            audit("OWNER_REGISTERED", actor=user, metadata={"email": email})
        login(request, user, backend="accounts.backends.EmailOrUsernameBackend")
        messages.success(request, "Your shopkeeper account was created. Add your store details to continue.")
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
                ShopOpeningHour.objects.create(shop=shop, day_of_week=day, is_closed=True)
            audit("SHOP_CREATED", actor=request.user, shop=shop, obj=shop)
            audit("SHOP_SUBMITTED", actor=request.user, shop=shop, obj=shop)
        send_mail("Your Printeze store was submitted", f"{shop.name} has been submitted for approval. We will email you after review.", None, [request.user.email])
        messages.success(request, "Store submitted successfully.")
        return redirect("business:dashboard")
    return render(request, "business/setup.html", {"form": form})


@login_required(login_url="login")
def dashboard(request):
    if request.user.is_superuser and not request.GET.get("shop"):
        return redirect("platform:dashboard")
    if not request.user.is_superuser and not Shop.objects.filter(owner=request.user).exists():
        return redirect("business:setup")
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        return render(request, "business/store_status.html", {"shop": shop})
    today = timezone.localdate()
    jobs = shop.print_jobs.all()
    stats = jobs.aggregate(today=Count("pk", filter=Q(created_at__date=today)), pending=Count("pk", filter=Q(status=PrintJob.Status.PENDING)),
        printing=Count("pk", filter=Q(status=PrintJob.Status.PRINTING)), completed_today=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED, printed_at__date=today)),
        expired_today=Count("pk", filter=Q(status=PrintJob.Status.EXPIRED, updated_at__date=today)))
    checklist = {"approved": shop.status == Shop.Status.ACTIVE, "configured": any((shop.supports_bw, shop.supports_color)),
                 "qr": bool(shop.qr_generated_at)}
    recent_jobs = jobs.filter(status__in=[PrintJob.Status.PENDING, PrintJob.Status.PRINTING])[:8]
    return render(request, "business/dashboard.html", {"shop": shop, "stats": stats, "checklist": checklist, "recent_jobs": recent_jobs})


@login_required(login_url="login")
@require_POST
def submit_shop(request):
    shop = _owner_shop(request)
    if shop.status not in {Shop.Status.DRAFT, Shop.Status.REJECTED}:
        messages.error(request, "This store cannot be submitted from its current status.")
    else:
        shop.status = Shop.Status.PENDING_APPROVAL
        shop.is_active = False
        shop.accepting_jobs = False
        shop.submitted_at = timezone.now()
        shop.rejection_reason = ""
        shop.save(update_fields=["status", "is_active", "accepting_jobs", "submitted_at", "rejection_reason"])
        audit("SHOP_SUBMITTED", actor=request.user, shop=shop, obj=shop)
        send_mail("Your Printeze store was submitted", f"{shop.name} has been submitted for approval. We will email you after review.", None, [request.user.email])
        messages.success(request, "Your store has been submitted to Printeze.")
    return redirect("business:dashboard")


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def settings_view(request):
    shop = _owner_shop(request)
    for day, _label in ShopOpeningHour.Day.choices:
        ShopOpeningHour.objects.get_or_create(shop=shop, day_of_week=day, defaults={"is_closed": True})
    form = ShopSettingsForm(request.POST or None, instance=shop)
    formset = OpeningHourFormSet(request.POST or None, instance=shop, prefix="hours")
    if request.method == "POST" and form.is_valid() and formset.is_valid():
        form.save()
        formset.save()
        audit("STORE_SETTINGS_UPDATED", actor=request.user, shop=shop, obj=shop)
        messages.success(request, "Store settings updated.")
        return redirect("business:settings")
    return render(request, "business/settings.html", {"shop": shop, "form": form, "formset": formset})


@login_required(login_url="login")
def qr_page(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        messages.error(request, "QR publishing is available after your store is approved.")
        return redirect("business:dashboard")
    if not shop.qr_generated_at:
        shop.qr_generated_at = timezone.now()
        shop.save(update_fields=["qr_generated_at"])
        audit("QR_GENERATED", actor=request.user, shop=shop, obj=shop)
    upload_url = request.build_absolute_uri(reverse("printing:shop_upload", args=[shop.slug]))
    return render(request, "business/qr.html", {"shop": shop, "upload_url": upload_url})


def _qr_response(request, shop, download=False):
    upload_url = request.build_absolute_uri(reverse("printing:shop_upload", args=[shop.slug]))
    image = qrcode.make(upload_url)
    output = io.BytesIO()
    image.save(output, format="PNG")
    response = HttpResponse(output.getvalue(), content_type="image/png")
    disposition = "attachment" if download else "inline"
    response["Content-Disposition"] = f'{disposition}; filename="printezy-{shop.slug}-qr.png"'
    return response


@login_required(login_url="login")
def qr_image(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        raise Http404("QR unavailable")
    return _qr_response(request, shop, request.GET.get("download") == "1")


@login_required(login_url="login")
def qr_poster(request):
    shop = _owner_shop(request)
    if shop.status != Shop.Status.ACTIVE:
        raise Http404("QR unavailable")
    return render(request, "business/qr_poster.html", {"shop": shop})


@login_required(login_url="login")
def analytics(request):
    shop = _owner_shop(request)
    if not request.user.is_superuser and shop.status != Shop.Status.ACTIVE:
        return redirect("business:dashboard")
    jobs = shop.print_jobs.all()
    today = timezone.localdate()
    week_start = today - timedelta(days=today.weekday())
    stats = jobs.aggregate(today=Count("pk", filter=Q(created_at__date=today)), week=Count("pk", filter=Q(created_at__date__gte=week_start)),
        completed=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED)), expired=Count("pk", filter=Q(status=PrintJob.Status.EXPIRED)),
        cancelled=Count("pk", filter=Q(status=PrintJob.Status.CANCELLED)), bw=Count("pk", filter=Q(color_mode=PrintJob.ColorMode.BW)), color=Count("pk", filter=Q(color_mode=PrintJob.ColorMode.COLOR)))
    daily = jobs.filter(created_at__date__gte=today - timedelta(days=6)).annotate(day=TruncDate("created_at")).values("day").annotate(total=Count("pk")).order_by("day")
    return render(request, "business/analytics.html", {"shop": shop, "stats": stats, "daily": daily})


@login_required(login_url="login")
def activity(request):
    shop = _owner_shop(request)
    if not request.user.is_superuser and shop.status != Shop.Status.ACTIVE:
        return redirect("business:dashboard")
    return render(request, "business/activity.html", {"shop": shop, "events": shop.audit_logs.select_related("actor")[:100]})


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def account(request):
    profile = getattr(request.user, "business_profile", None)
    if not profile:
        raise Http404("Owner account unavailable")
    shop = _owner_shop(request)
    form = AccountForm(request.POST or None, initial={"full_name": request.user.get_full_name(), "phone": profile.phone})
    if request.method == "POST" and form.is_valid():
        request.user.first_name = form.cleaned_data["full_name"]
        request.user.save(update_fields=["first_name"])
        profile.phone = form.cleaned_data["phone"]
        profile.save(update_fields=["phone"])
        messages.success(request, "Account details updated.")
        return redirect("business:account")
    return render(request, "business/account.html", {"form": form, "profile": profile, "shop": shop})
