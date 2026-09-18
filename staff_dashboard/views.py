import io
import logging

import qrcode
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from printing.models import PrintJob, Shop
from printing.preview import PreviewError, get_page_count, get_preview_page, get_print_page
from printing.services import complete_print_job, terminate_print_job

from .services import document_unavailable_reason, jobs_for_user

logger = logging.getLogger("printing")


def _secure_response(response):
    response["Cache-Control"] = "private, no-store, no-cache, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
    return response


def _authorized_job(request, job_uuid):
    return get_object_or_404(jobs_for_user(request.user), uuid=job_uuid)


def _unavailable_response(request, job, reason):
    response = render(request, "staff/document_unavailable.html", {"job": job, "reason": reason}, status=410)
    return _secure_response(response)


def _filtered_jobs(request):
    jobs = jobs_for_user(request.user)
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").upper()
    sort = request.GET.get("sort", "newest")
    if query:
        jobs = jobs.filter(Q(request_code__icontains=query) | Q(customer_name__icontains=query) | Q(original_filename__icontains=query))
    if status in PrintJob.Status.values:
        jobs = jobs.filter(status=status)
    return jobs.order_by("created_at" if sort == "oldest" else "-created_at")


@login_required
def dashboard(request):
    base = jobs_for_user(request.user)
    today = timezone.localdate()
    stats = base.aggregate(
        pending=Count("pk", filter=Q(status=PrintJob.Status.PENDING)),
        printing=Count("pk", filter=Q(status=PrintJob.Status.PRINTING)),
        completed_today=Count("pk", filter=Q(status=PrintJob.Status.COMPLETED, printed_at__date=today)),
        expired=Count("pk", filter=Q(status=PrintJob.Status.EXPIRED)),
    )
    jobs = _filtered_jobs(request)[:100]
    return render(request, "staff/dashboard.html", {"jobs": jobs, "stats": stats, "status_choices": PrintJob.Status.choices})


@login_required
@require_GET
def jobs_fragment(request):
    jobs = _filtered_jobs(request)[:100]
    latest = jobs.first()
    response = render(request, "staff/_job_rows.html", {"jobs": jobs})
    response["X-Printezy-Latest"] = str(latest.uuid) if latest else ""
    return response


@login_required
def job_detail(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    unavailable_reason = document_unavailable_reason(job)
    return render(request, "staff/job_detail.html", {"job": job, "unavailable_reason": unavailable_reason})


@login_required
@require_POST
def mark_printing(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    if job.status == PrintJob.Status.PENDING:
        job.status = PrintJob.Status.PRINTING
        job.save(update_fields=["status", "updated_at"])
        logger.info("Print job marked printing", extra={"job_uuid": str(job.uuid), "user_id": request.user.pk})
    return redirect("staff_dashboard:job_detail", job_uuid=job.uuid)


@login_required
@require_POST
def complete_job(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    if job.status not in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING}:
        messages.error(request, "Only active requests can be completed.")
    elif complete_print_job(job, request.user):
        messages.success(request, f"Request {job.request_code} completed and its file was deleted.")
    else:
        messages.error(request, "The file could not be deleted, so the request was not marked complete.")
    return redirect("staff_dashboard:job_detail", job_uuid=job.uuid)


@login_required
@require_POST
def cancel_job(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    if job.status in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING, PrintJob.Status.FAILED}:
        if terminate_print_job(job, PrintJob.Status.CANCELLED):
            messages.success(request, f"Request {job.request_code} cancelled and its file was deleted.")
        else:
            messages.error(request, "The file could not be deleted. The request remains active.")
    return redirect("staff_dashboard:dashboard")


@login_required
@require_GET
def preview_file(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        return _unavailable_response(request, job, reason)
    if not job.is_previewable:
        return _unavailable_response(request, job, "This format cannot be previewed safely. Ask the customer to upload a PDF for the best printing experience.")
    try:
        page_count = get_page_count(job)
    except PreviewError as exc:
        return _unavailable_response(request, job, str(exc))
    page_urls = [reverse("staff_dashboard:preview_page", kwargs={"job_uuid": job.uuid, "page_number": page}) for page in range(1, page_count + 1)]
    logger.info("Protected preview accessed", extra={"job_uuid": str(job.uuid), "user_id": request.user.pk})
    response = render(request, "staff/preview.html", {"job": job, "page_count": page_count, "page_urls": page_urls})
    return _secure_response(response)


@login_required
@require_GET
def preview_page(request, job_uuid, page_number):
    job = _authorized_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        raise Http404("Preview expired or unavailable")
    try:
        data = get_preview_page(job, page_number)
    except PreviewError:
        raise Http404("Preview page unavailable")
    return _secure_response(HttpResponse(data, content_type="image/png"))


@login_required
def print_page(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        return _unavailable_response(request, job, reason)
    if not job.is_previewable:
        return _unavailable_response(request, job, "This format cannot be printed through the secure browser workflow. Ask the customer to upload a PDF.")
    try:
        page_count = get_page_count(job)
    except PreviewError as exc:
        return _unavailable_response(request, job, str(exc))
    page_urls = [reverse("staff_dashboard:print_page_asset", kwargs={"job_uuid": job.uuid, "page_number": page}) for page in range(1, page_count + 1)]
    logger.info("Secure print initiated", extra={"job_uuid": str(job.uuid), "user_id": request.user.pk})
    response = render(request, "staff/print_page.html", {"job": job, "page_count": page_count, "page_urls": page_urls})
    return _secure_response(response)


@login_required
@require_GET
def print_page_asset(request, job_uuid, page_number):
    job = _authorized_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        raise Http404("Print content expired or unavailable")
    try:
        data = get_print_page(job, page_number)
    except PreviewError:
        raise Http404("Print page unavailable")
    return _secure_response(HttpResponse(data, content_type="image/png"))


@login_required
def qr_page(request):
    if request.user.is_superuser:
        shops = Shop.objects.filter(is_active=True)
    else:
        profile = getattr(request.user, "staff_profile", None)
        shops = Shop.objects.filter(pk=profile.shop_id, is_active=True) if profile and profile.shop_id else Shop.objects.none()
    return render(request, "staff/qr.html", {"shops": shops})


@login_required
def shop_qr(request, shop_uuid):
    if request.user.is_superuser:
        shop = get_object_or_404(Shop, uuid=shop_uuid, is_active=True)
    else:
        profile = getattr(request.user, "staff_profile", None)
        if not profile or not profile.is_active:
            raise Http404("Shop unavailable")
        if profile.role == "SUPERADMIN":
            shop = get_object_or_404(Shop, uuid=shop_uuid, is_active=True)
        else:
            shop = get_object_or_404(Shop, uuid=shop_uuid, is_active=True, pk=profile.shop_id)
    url = request.build_absolute_uri(reverse("printing:shop_upload", kwargs={"shop_slug": shop.slug}))
    image = qrcode.make(url)
    output = io.BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    response = HttpResponse(output.getvalue(), content_type="image/png")
    response["Content-Disposition"] = f'inline; filename="printezy-{shop.slug}-qr.png"'
    return response
