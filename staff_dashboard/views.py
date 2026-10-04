import logging
from datetime import timedelta
from decimal import Decimal

import qrcode
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_GET, require_POST

from printing.models import PrintJob, Shop
from printing.processing import ProcessingBusy
from printing.delivery import accelerated_object_response, object_delivery_origin
from printing.preview import (
    PreviewError,
    ensure_preview_page,
    get_preview_page,
    get_print_page,
    prepare_preview,
)
from printing.pricing import actual_print_snapshot, default_pages_per_copy, rate_for_pages, tiers_for_print
from printing.services import (
    adjust_print_details,
    complete_print_job,
    expire_stale_print_jobs,
    terminate_print_job,
)

from .forms import ActualCopiesForm, JobPriceForm
from .services import document_unavailable_reason, jobs_for_user, shops_for_user

logger = logging.getLogger("printing")


def _secure_response(response, *, object_origin=None):
    response["Cache-Control"] = (
        "private, no-store, no-cache, must-revalidate, max-age=0"
    )
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    response["X-Content-Type-Options"] = "nosniff"
    image_sources = "'self' data:"
    if object_origin:
        image_sources += f" {object_origin}"
    response["Content-Security-Policy"] = (
        f"default-src 'self'; img-src {image_sources}; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
    )
    return response


def _authorized_job(request, job_uuid):
    jobs = _jobs_for_request(request)
    expire_stale_print_jobs(jobs.filter(uuid=job_uuid), retry_deletion=False)
    return get_object_or_404(jobs, uuid=job_uuid)


def _locked_job(request, job_uuid):
    jobs = _jobs_for_request(request)
    job = get_object_or_404(
        jobs.select_related(None).select_for_update(), uuid=job_uuid
    )
    expire_stale_print_jobs(jobs.filter(pk=job.pk), retry_deletion=False)
    job.refresh_from_db()
    return job


def _shop_for_navigation(request, job=None):
    try:
        return request.user.owned_shop
    except Shop.DoesNotExist:
        return job.shop if job else None


def _jobs_for_request(request):
    return jobs_for_user(request.user)


def _shop_suffix(request, shop=None):
    return ""


def _job_redirect(request, route_name, job):
    suffix = _shop_suffix(request, _shop_for_navigation(request, job))
    return redirect(f"{reverse(route_name, args=[job.uuid])}{suffix}")


def _job_action_redirect(request, job, *, default="detail"):
    destination = request.POST.get("return_to", "").strip().lower()
    shop = _shop_for_navigation(request, job)
    suffix = _shop_suffix(request, shop)

    if destination == "dashboard":
        return redirect(f"{reverse('business:dashboard')}{suffix}")

    if destination == "jobs":
        return redirect(f"{reverse('staff_dashboard:jobs')}{suffix}")

    if default == "jobs":
        return redirect(f"{reverse('staff_dashboard:jobs')}{suffix}")

    return redirect(f"{reverse('staff_dashboard:job_detail', args=[job.uuid])}{suffix}")


def _unavailable_response(request, job, reason):
    response = render(
        request,
        "staff/document_unavailable.html",
        {"job": job, "reason": reason, "shop": _shop_for_navigation(request, job)},
        status=410,
    )
    return _secure_response(response)


def _processing_busy_response(exc):
    response = HttpResponse(str(exc), status=503, content_type="text/plain")
    response["Retry-After"] = "5"
    return _secure_response(response)


def _selected_job_status(request):
    raw_status = request.GET.get("status")

    if raw_status is None:
        return PrintJob.Status.PENDING

    status = raw_status.strip().upper()

    if status == "":
        return ""

    if status in PrintJob.Status.values:
        return status

    return PrintJob.Status.PENDING


def _filtered_jobs(request):
    jobs = _jobs_for_request(request)

    query = request.GET.get("q", "").strip()
    status = _selected_job_status(request)
    sort = request.GET.get("sort", "newest")

    if query:
        code_query = query.upper()

        if code_query.startswith("#"):
            code_query = code_query[1:].strip()

        jobs = jobs.filter(
            Q(request_code__icontains=code_query)
            | Q(customer_name__icontains=query)
            | Q(original_filename__icontains=query)
        )

    if status:
        jobs = jobs.filter(status=status)

    return jobs.order_by("created_at" if sort == "oldest" else "-created_at")


@login_required
def dashboard(request):
    shop = _shop_for_navigation(request)
    base = _jobs_for_request(request)
    expire_stale_print_jobs(base, retry_deletion=False)
    stats = base.aggregate(
        pending=Count("pk", filter=Q(status=PrintJob.Status.PENDING)),
        printing=Count("pk", filter=Q(status=PrintJob.Status.PRINTING)),
        expired=Count("pk", filter=Q(status=PrintJob.Status.EXPIRED)),
    )
    selected_status = _selected_job_status(request)
    from business.services import completed_today_stats
    stats.update(completed_today_stats(base))
    jobs = _filtered_jobs(request)[:100]
    return render(
        request,
        "staff/dashboard.html",
        {
            "jobs": jobs,
            "stats": stats,
            "status_choices": PrintJob.Status.choices,
            "selected_status": selected_status,
            "shop": shop,
        },
    )


@login_required
@require_GET
def jobs_fragment(request):
    expire_stale_print_jobs(_jobs_for_request(request), retry_deletion=False)
    jobs = _filtered_jobs(request)[:100]
    latest = jobs.first()
    response = render(
        request,
        "staff/_job_rows.html",
        {"jobs": jobs, "shop": _shop_for_navigation(request)},
    )
    response["X-Printeze-Latest"] = str(latest.uuid) if latest else ""
    return response


@login_required
@require_GET
def jobs_updates(request):
    """Return a minimal, shop-scoped payload for the dashboard notification poller."""
    # Capture the upper bound before querying so jobs created during this request
    # are picked up by the next poll instead of falling between two cursors.
    cursor = timezone.now()
    jobs = _jobs_for_request(request)
    expire_stale_print_jobs(jobs, retry_deletion=False)
    pending_jobs = jobs.filter(status=PrintJob.Status.PENDING)
    pending_count = pending_jobs.count()
    latest = jobs.order_by("-created_at").values_list("created_at", flat=True).first()
    since = parse_datetime(request.GET.get("since", ""))
    if since and timezone.is_naive(since):
        since = timezone.make_aware(since, timezone.get_current_timezone())

    def notification_data(job):
        return {
            "id": str(job.uuid),
            "request_code": job.request_code,
            "filename": job.original_filename,
            "summary": (
                f"{job.get_paper_size_display()} • {job.get_color_mode_display()} • "
                f"{job.copies} cop{'y' if job.copies == 1 else 'ies'}"
            ),
            "source": "QR",
            "created_at": job.created_at.isoformat(),
            "url": (
                f"{reverse('staff_dashboard:job_detail', kwargs={'job_uuid': job.uuid})}"
                f"{_shop_suffix(request, job.shop)}"
            ),
        }

    current_pending_jobs = list(pending_jobs.order_by("-created_at"))
    new_jobs = []
    # Windows clocks can return the same microsecond for this poll and the
    # first job created immediately after it. Keep an empty baseline exclusive.
    next_cursor = cursor - timedelta(microseconds=1) if latest is None and not since else cursor
    if since:
        candidates = list(
            pending_jobs.filter(created_at__gt=since, created_at__lte=cursor)
            .order_by("created_at")[:11]
        )
        if len(candidates) > 10:
            candidates = candidates[:10]
            next_cursor = candidates[-1].created_at
        new_jobs = [notification_data(job) for job in candidates]
    response = JsonResponse(
        {
            "pending_count": pending_count,
            "latest_created_at": latest.isoformat() if latest else None,
            "cursor": next_cursor.isoformat(),
            "pending_jobs": [notification_data(job) for job in current_pending_jobs],
            "new_jobs": new_jobs,
        }
    )
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def job_detail(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    return _render_job_detail(request, job)


def _render_job_detail(request, job, *, copies_form=None, quote=None, adjusting=False, editing=False, status=200):
    unavailable_reason = document_unavailable_reason(job)
    per_copy = default_pages_per_copy(job)
    pricing_tiers = [
        {"min_pages": tier.min_pages, "rate_per_page": str(tier.rate_per_page)}
        for tier in tiers_for_print(job.shop.pricing_tiers.all(), job.color_mode, job.paper_size)
    ]
    return render(
        request,
        "staff/job_detail.html",
        {
            "job": job,
            "unavailable_reason": unavailable_reason,
            "copies_form": copies_form or ActualCopiesForm(initial={
                "actual_copies": job.effective_copies,
                "pages_per_copy": per_copy,
            }),
            "quote": quote,
            "adjusting": adjusting,
            "editing": editing,
            "pages_per_copy": per_copy,
            "pricing_tiers": pricing_tiers,
            "shop": _shop_for_navigation(request, job),
        },
        status=status,
    )


@login_required
@require_POST
@transaction.atomic
def update_job_price(request, job_uuid):
    job = _locked_job(request, job_uuid)
    if job.status in {
        PrintJob.Status.CANCELLED,
        PrintJob.Status.EXPIRED,
        PrintJob.Status.FAILED,
        PrintJob.Status.COMPLETED,
    }:
        messages.error(request, "Pricing cannot be changed for this request.")
        return _job_redirect(request, "staff_dashboard:job_detail", job)
    form = JobPriceForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid chargeable page count.")
        return _job_redirect(request, "staff_dashboard:job_detail", job)
    billable_pages = form.cleaned_data["billable_pages"]
    if billable_pages % job.effective_copies:
        messages.error(request, "Chargeable pages must be a multiple of the copies printed.")
        return _job_redirect(request, "staff_dashboard:job_detail", job)
    rate = rate_for_pages(job.shop.pricing_tiers.all(), billable_pages, job.color_mode, job.paper_size)
    if rate is None:
        messages.error(request, "Configure per-page pricing in Store settings first.")
        return _job_redirect(request, "staff_dashboard:job_detail", job)
    job.billable_pages = billable_pages
    job.rate_per_page = rate
    job.estimated_price = (Decimal(billable_pages) * rate).quantize(Decimal("0.01"))
    job.save(
        update_fields=["billable_pages", "rate_per_page", "estimated_price", "updated_at"]
    )
    from business.services import audit

    audit(
        "JOB_PRICE_UPDATED",
        actor=request.user,
        shop=job.shop,
        obj=job,
        metadata={
            "request_code": job.request_code,
            "billable_pages": billable_pages,
            "rate_per_page": str(rate),
            "estimated_price": str(job.estimated_price),
        },
    )
    messages.success(request, f"Price updated to ₹{job.estimated_price:.2f}.")
    return _job_redirect(request, "staff_dashboard:job_detail", job)


@login_required
@require_POST
@transaction.atomic
def mark_printing(request, job_uuid):
    job = _locked_job(request, job_uuid)
    if job.status == PrintJob.Status.PENDING:
        job.status = PrintJob.Status.PRINTING
        job.save(update_fields=["status", "updated_at"])
        from business.services import audit

        audit(
            "JOB_MARKED_PRINTING",
            actor=request.user,
            shop=job.shop,
            obj=job,
            metadata={"request_code": job.request_code},
        )
        logger.info(
            "Print job marked printing",
            extra={"job_uuid": str(job.uuid), "user_id": request.user.pk},
        )
    return _job_redirect(request, "staff_dashboard:job_detail", job)


def _review_print_details(request, job, *, adjusting=False):
    form = ActualCopiesForm(request.POST)
    if not form.is_valid():
        return form, None, _render_job_detail(request, job, copies_form=form, adjusting=adjusting, status=400)
    corrected_pages = form.cleaned_data["pages_per_copy"]
    if corrected_pages == default_pages_per_copy(job):
        corrected_pages = None
    form.cleaned_data["pages_per_copy"] = corrected_pages
    try:
        quote = actual_print_snapshot(
            job,
            form.cleaned_data["actual_copies"],
            pages_per_copy=corrected_pages,
        )
    except ValidationError as exc:
        form.add_error(None, exc)
        return form, None, _render_job_detail(request, job, copies_form=form, adjusting=adjusting, status=400)
    quote["pages_per_copy"] = (
        quote["billable_pages"] // quote["actual_copies"]
        if quote["billable_pages"] is not None else None
    )
    state = {"job": str(job.uuid), "updated": job.updated_at.isoformat(), "adjusting": adjusting,
             "quote": {key: str(value) for key, value in quote.items()}}
    try:
        confirmed = signing.loads(request.POST.get("confirmation", ""), salt="print-details", max_age=900)
    except signing.BadSignature:
        confirmed = None
    if request.POST.get("stage") == "confirm" and confirmed == state:
        return form, quote, None
    quote["confirmation"] = signing.dumps(state, salt="print-details")
    return form, quote, _render_job_detail(request, job, copies_form=form, quote=quote, adjusting=adjusting)


@login_required
@transaction.atomic
def edit_job(request, job_uuid):
    job = _locked_job(request, job_uuid)
    if job.status not in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING}:
        messages.error(request, "Print details can only be edited for active requests.")
        return _job_redirect(request, "staff_dashboard:job_detail", job)

    if request.method == "POST":
        form = ActualCopiesForm(request.POST)
        if form.is_valid():
            corrected_pages = form.cleaned_data["pages_per_copy"]
            if corrected_pages == default_pages_per_copy(job):
                corrected_pages = None
            try:
                quote = actual_print_snapshot(job, form.cleaned_data["actual_copies"], pages_per_copy=corrected_pages)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                previous = {
                    "actual_copies": job.actual_copies,
                    "billable_pages": job.billable_pages,
                    "estimated_price": str(job.estimated_price) if job.estimated_price is not None else None,
                }
                job.actual_copies = quote["actual_copies"]
                job.billable_pages = quote["billable_pages"]
                job.rate_per_page = quote["rate_per_page"]
                job.estimated_price = quote["estimated_price"]
                job.save(update_fields=["actual_copies", "billable_pages", "rate_per_page", "estimated_price", "updated_at"])
                from business.services import audit

                audit("JOB_PRINT_DETAILS_EDITED", actor=request.user, shop=job.shop, obj=job, metadata={
                    "request_code": job.request_code,
                    "requested_copies": job.copies,
                    "previous": previous,
                    "actual_copies": job.actual_copies,
                    "billable_pages": job.billable_pages,
                    "estimated_price": str(job.estimated_price) if job.estimated_price is not None else None,
                })
                messages.success(request, "Print details saved. Review them before completing the job.")
                return _job_redirect(request, "staff_dashboard:job_detail", job)
        return _render_job_detail(request, job, copies_form=form, editing=True, status=400)

    return _render_job_detail(request, job, editing=True)


@login_required
@require_POST
@transaction.atomic
def complete_job(request, job_uuid):
    job = _locked_job(request, job_uuid)
    if job.status not in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING}:
        messages.error(request, "Only active requests can be completed.")
        return _job_action_redirect(request, job)
    # Older clients may omit the field; the requested quantity remains their default.
    copies = job.effective_copies
    pages_per_copy = None
    if "actual_copies" in request.POST:
        form, quote, review = _review_print_details(request, job)
        if review is not None:
            return review
        copies = form.cleaned_data["actual_copies"]
        pages_per_copy = form.cleaned_data["pages_per_copy"]
    try:
        completed = complete_print_job(job, request.user, copies, pages_per_copy=pages_per_copy)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return _job_action_redirect(request, job)
    if completed:
        messages.success(request, f"Request {job.request_code} completed and its file was deleted.")
    else:
        messages.error(request, "The file could not be deleted, so the request was not marked complete.")
    return _job_action_redirect(request, job)


@login_required
@require_POST
@transaction.atomic
def adjust_job(request, job_uuid):
    job = _locked_job(request, job_uuid)
    if not job.can_adjust_print_details:
        messages.error(request, "Print details can only be adjusted within 24 hours of completion.")
        return _job_redirect(request, "staff_dashboard:job_detail", job)
    form, quote, review = _review_print_details(request, job, adjusting=True)
    if review is not None:
        return review
    try:
        adjust_print_details(job, request.user, form.cleaned_data["actual_copies"],
                             form.cleaned_data["reason"], expected_updated_at=job.updated_at.isoformat(),
                             pages_per_copy=form.cleaned_data["pages_per_copy"])
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, "Print details adjusted. Reports now include the corrected quantity.")
    return _job_redirect(request, "staff_dashboard:job_detail", job)


@login_required
@require_POST
def cancel_job(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    if job.status in {
        PrintJob.Status.PENDING,
        PrintJob.Status.PRINTING,
        PrintJob.Status.FAILED,
    }:
        if terminate_print_job(job, PrintJob.Status.CANCELLED):
            from business.services import audit

            audit(
                "JOB_CANCELLED",
                actor=request.user,
                shop=job.shop,
                obj=job,
                metadata={"request_code": job.request_code},
            )
            messages.success(
                request,
                f"Request {job.request_code} cancelled and its file was deleted.",
            )
        else:
            messages.error(
                request, "The file could not be deleted. The request remains active."
            )
    return _job_action_redirect(request, job, default="jobs")


@login_required
@require_GET
def preview_file(request, job_uuid):
    job = _authorized_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        return _unavailable_response(request, job, reason)
    if not job.is_previewable:
        return _unavailable_response(
            request,
            job,
            "This format cannot be previewed safely. Ask the customer to upload a PDF for the best printing experience.",
        )
    try:
        page_count = prepare_preview(job)
    except ProcessingBusy as exc:
        return _processing_busy_response(exc)
    except PreviewError as exc:
        return _unavailable_response(request, job, str(exc))
    page_urls = [
        reverse(
            "staff_dashboard:preview_page",
            kwargs={"job_uuid": job.uuid, "page_number": page},
        )
        for page in range(1, page_count + 1)
    ]
    logger.info(
        "Protected preview accessed",
        extra={"job_uuid": str(job.uuid), "user_id": request.user.pk},
    )
    from business.services import audit

    audit(
        "JOB_PREVIEWED",
        actor=request.user,
        shop=job.shop,
        obj=job,
        metadata={"request_code": job.request_code},
    )
    response = render(
        request,
        "staff/preview.html",
        {
            "job": job,
            "page_count": page_count,
            "page_urls": page_urls,
            "shop": _shop_for_navigation(request, job),
        },
    )
    origin = object_delivery_origin(job.document.storage, job.document.name)
    return _secure_response(response, object_origin=origin)


@login_required
@require_GET
@transaction.atomic
def preview_page(request, job_uuid, page_number):
    job = _locked_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        raise Http404("Preview expired or unavailable")
    try:
        artifact = ensure_preview_page(job, page_number)
    except ProcessingBusy as exc:
        return _processing_busy_response(exc)
    except PreviewError:
        raise Http404("Preview page unavailable")
    accelerated = accelerated_object_response(
        job.document.storage,
        artifact,
        content_type="image/png",
        expires_at=job.expires_at,
    )
    if accelerated:
        return _secure_response(accelerated)
    try:
        data = get_preview_page(job, page_number)
    except ProcessingBusy as exc:
        return _processing_busy_response(exc)
    except PreviewError:
        raise Http404("Preview page unavailable")
    return _secure_response(HttpResponse(data, content_type="image/png"))


@login_required
@transaction.atomic
def print_page(request, job_uuid):
    job = _locked_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        return _unavailable_response(request, job, reason)
    if not job.is_previewable:
        return _unavailable_response(
            request,
            job,
            "This format cannot be printed through the secure browser workflow. Ask the customer to upload a PDF.",
        )
    logger.info(
        "Secure print initiated",
        extra={"job_uuid": str(job.uuid), "user_id": request.user.pk},
    )
    from business.services import audit

    audit(
        "PRINT_INITIATED",
        actor=request.user,
        shop=job.shop,
        obj=job,
        metadata={"request_code": job.request_code},
    )
    if job.file_type == "pdf":
        filename = f"request-{job.request_code}.pdf"
        accelerated = accelerated_object_response(
            job.document.storage,
            job.document.name,
            content_type="application/pdf",
            filename=filename,
            expires_at=job.expires_at,
        )
        if accelerated:
            return _secure_response(accelerated)
        try:
            source = job.document.storage.open(job.document.name, "rb")
        except Exception:
            logger.exception(
                "Authorized PDF could not be opened", extra={"job_uuid": str(job.uuid)}
            )
            return _unavailable_response(
                request, job, "The PDF is temporarily unavailable."
            )
        response = FileResponse(source, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return _secure_response(response)
    page_count = 1
    page_urls = [
        reverse(
            "staff_dashboard:print_page_asset",
            kwargs={"job_uuid": job.uuid, "page_number": 1},
        )
    ]
    response = render(
        request,
        "staff/print_page.html",
        {
            "job": job,
            "page_count": page_count,
            "page_urls": page_urls,
            "shop": _shop_for_navigation(request, job),
        },
    )
    return _secure_response(response)


@login_required
@require_GET
def print_page_asset(request, job_uuid, page_number):
    job = _authorized_job(request, job_uuid)
    reason = document_unavailable_reason(job)
    if reason:
        raise Http404("Print content expired or unavailable")
    if job.file_type == "pdf":
        raise Http404("PDFs are served only by the authorized print response")
    try:
        data = get_print_page(job, page_number)
    except ProcessingBusy as exc:
        return _processing_busy_response(exc)
    except PreviewError:
        raise Http404("Print page unavailable")
    return _secure_response(HttpResponse(data, content_type="image/png"))


@login_required
def qr_page(request):
    shops = shops_for_user(request.user).filter(
        status=Shop.Status.ACTIVE, is_active=True
    )
    from business.views import qr_cache_version

    return render(
        request,
        "staff/qr.html",
        {
            "shops": shops,
            "qr_cache_version": qr_cache_version(request),
            "shop": _shop_for_navigation(request),
        },
    )


@login_required
def shop_qr(request, shop_uuid):
    shop = get_object_or_404(
        shops_for_user(request.user),
        uuid=shop_uuid,
        status=Shop.Status.ACTIVE,
        is_active=True,
    )
    from business.views import _qr_response

    return _qr_response(request, shop)
