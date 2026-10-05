import json
import logging
import secrets
from urllib.parse import urlencode

from botocore.exceptions import ClientError
from django import forms
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from .forms import PrintJobForm
from .models import PrintJob, ResumableUpload, Shop
from .processing import ProcessingBusy
from .resumable import (
    IncompleteUpload,
    DocumentConversionFailed,
    ResumableUploadError,
    ShopNoLongerAccepting,
    abort_upload,
    complete_upload,
    create_upload,
    owned_upload,
    resumable_uploads_enabled,
    resume_upload,
    session_key_hash,
)
from .services import ShopUnavailable, SubmissionInProgress, UploadFailed, create_print_jobs
from core.throttling import request_allowed

logger = logging.getLogger("printing")
CUSTOMER_NAME_COOKIE = "printeze_customer_name"
CUSTOMER_NAME_COOKIE_MAX_AGE = 365 * 24 * 60 * 60


def _remember_customer_name(response, request, customer_name):
    """Remember a validated display name without exposing it to client scripts."""
    response.set_cookie(
        CUSTOMER_NAME_COOKIE,
        customer_name,
        max_age=CUSTOMER_NAME_COOKIE_MAX_AGE,
        secure=request.is_secure(),
        httponly=True,
        samesite="Lax",
    )
    return response


def _active_shop(shop_slug):
    shop = get_object_or_404(Shop, slug=shop_slug)
    if not shop.is_active or shop.status != Shop.Status.ACTIVE or not shop.accepting_jobs:
        raise Http404("Shop is unavailable")
    return shop


def _json_body(request):
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise forms.ValidationError("Invalid request body.")
    if not isinstance(data, dict):
        raise forms.ValidationError("Invalid request body.")
    return data


def _validation_response(exc):
    if hasattr(exc, "message_dict"):
        errors = exc.message_dict
    else:
        errors = {"__all__": exc.messages}
    return JsonResponse({"error": "Please correct the upload details.", "fields": errors}, status=400)


def _form_validation_response(form):
    errors = {
        field: [entry["message"] for entry in entries]
        for field, entries in form.errors.get_json_data().items()
    }
    return JsonResponse({"error": "Please correct the upload details.", "fields": errors}, status=400)


def _owned_upload_or_404(request, shop, upload_uuid):
    try:
        return owned_upload(request=request, shop=shop, upload_uuid=upload_uuid)
    except ResumableUpload.DoesNotExist as exc:
        raise Http404("Upload session not found") from exc


@require_http_methods(["GET", "POST"])
def shop_upload(request, shop_slug):
    shop = get_object_or_404(Shop, slug=shop_slug)
    if shop.status in {Shop.Status.DRAFT, Shop.Status.PENDING_APPROVAL}:
        return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "This Printeze counter is not active yet."})
    if shop.status in {Shop.Status.REJECTED, Shop.Status.SUSPENDED}:
        return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "This shop is currently unavailable for print requests."})
    if shop.status == Shop.Status.ARCHIVED:
        return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "This print shop is no longer available on Printeze."})
    if not shop.is_active:
        raise Http404("Shop is unavailable")
    if not shop.accepting_jobs:
        return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "This printing counter is temporarily not accepting requests."})
    if request.method == "POST" and not request_allowed(request, f"customer-upload:{shop.pk}", limit=60, window_seconds=600):
        return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "Too many upload attempts. Please wait a few minutes and try again."}, status=429)
    if request.method == "GET":
        token = secrets.token_urlsafe(24)
        tokens = request.session.get("upload_tokens", [])[-9:]
        request.session["upload_tokens"] = [*tokens, token]
        remembered_name = " ".join(request.COOKIES.get(CUSTOMER_NAME_COOKIE, "").split())[:100]
        form = PrintJobForm(
            initial={"submission_token": token, "customer_name": remembered_name},
            shop=shop,
        )
    else:
        form = PrintJobForm(request.POST, request.FILES, shop=shop)
        if hasattr(request, "_upload_processing_error"):
            form.add_error(None, str(request._upload_processing_error))
            response = render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()}, status=503)
            response["Retry-After"] = "5"
            return response
        if hasattr(request, "_upload_validation_error"):
            form.add_error("document", request._upload_validation_error)
            return render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()})
    try:
        valid = request.method == "POST" and form.is_valid()
    except ProcessingBusy as exc:
        form.add_error(None, str(exc))
        response = render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()}, status=503)
        response["Retry-After"] = "5"
        return response
    if valid:
        token = form.cleaned_data["submission_token"]
        tokens = request.session.get("upload_tokens", [])
        if token not in tokens:
            form.add_error(None, "This form was already submitted or expired. Refresh the page and try again.")
            return render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()})
        try:
            jobs = create_print_jobs(
                form=form, shop=shop, session_key_hash=session_key_hash(request),
            )
        except ShopUnavailable:
            return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "This shop is no longer accepting print requests."})
        except SubmissionInProgress as exc:
            form.add_error(None, str(exc))
            return render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()}, status=409)
        except ProcessingBusy as exc:
            form.add_error(None, str(exc))
            response = render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()}, status=503)
            response["Retry-After"] = "5"
            return response
        except UploadFailed as exc:
            form.add_error(None, str(exc) or "We couldn't save your files. Please select them again and retry.")
            return render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()}, status=503)
        request.session["upload_tokens"] = [item for item in tokens if item != token]
        response = redirect("printing:otp", job_uuid=jobs[0].uuid)
        return _remember_customer_name(response, request, form.cleaned_data["customer_name"])
    return render(request, "customer/upload.html", {"shop": shop, "form": form, "resumable_uploads": resumable_uploads_enabled()})


@require_http_methods(["POST"])
def submit_request(request, shop_slug):
    """Accept the JavaScript upload client and return its OTP destination."""
    shop = _active_shop(shop_slug)
    if not request_allowed(request, f"customer-upload:{shop.pk}", limit=60, window_seconds=600):
        return JsonResponse({"error": "Too many upload attempts. Please wait a few minutes and try again."}, status=429)
    form = PrintJobForm(request.POST, request.FILES, shop=shop)
    if hasattr(request, "_upload_processing_error"):
        return _processing_busy_response(request._upload_processing_error)
    if hasattr(request, "_upload_validation_error"):
        return JsonResponse({"fields": {"document": [request._upload_validation_error]}}, status=400)
    try:
        if not form.is_valid():
            return _form_validation_response(form)
    except ProcessingBusy as exc:
        return _processing_busy_response(exc)
    token = form.cleaned_data["submission_token"]
    tokens = request.session.get("upload_tokens", [])
    if token not in tokens:
        return JsonResponse({"error": "This request was already submitted or expired. Refresh the page and try again."}, status=409)
    try:
        jobs = create_print_jobs(
            form=form, shop=shop, session_key_hash=session_key_hash(request),
        )
    except ShopUnavailable:
        return JsonResponse({"error": "This shop is no longer accepting print requests."}, status=409)
    except SubmissionInProgress as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except ProcessingBusy as exc:
        return _processing_busy_response(exc)
    except UploadFailed as exc:
        return JsonResponse({"error": str(exc) or "We couldn't save your files. Please select them again and retry."}, status=422 if str(exc) else 503)
    request.session["upload_tokens"] = [item for item in tokens if item != token]
    response = JsonResponse({"redirect_url": reverse("printing:otp", args=[jobs[0].uuid])}, status=201)
    return _remember_customer_name(response, request, form.cleaned_data["customer_name"])


@require_http_methods(["POST"])
def resumable_start(request, shop_slug):
    if not resumable_uploads_enabled():
        return JsonResponse({"error": "Resumable uploads are not configured."}, status=404)
    shop = _active_shop(shop_slug)
    if not request_allowed(request, f"resumable-upload:{shop.pk}", limit=30, window_seconds=600):
        return JsonResponse({"error": "Too many upload attempts. Please wait a few minutes and try again."}, status=429)
    try:
        data = _json_body(request)
        payload = create_upload(shop=shop, request=request, data=data)
    except forms.ValidationError as exc:
        return _validation_response(exc)
    except IncompleteUpload as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except (ClientError, ResumableUploadError):
        logger.exception("Could not start resumable upload", extra={"shop_id": shop.pk})
        return JsonResponse({"error": "Object storage is temporarily unavailable. Please retry."}, status=503)
    response = JsonResponse(payload, status=201)
    customer_name = " ".join(str(data.get("customer_name", "")).split())[:100]
    return _remember_customer_name(response, request, customer_name)


@require_http_methods(["POST"])
def resumable_parts(request, shop_slug, upload_uuid):
    if not resumable_uploads_enabled():
        raise Http404("Resumable uploads are not configured")
    shop = _active_shop(shop_slug)
    upload = _owned_upload_or_404(request, shop, upload_uuid)
    try:
        payload = resume_upload(upload)
    except IncompleteUpload as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except (ClientError, ResumableUploadError):
        logger.exception("Could not resume multipart upload", extra={"upload_uuid": str(upload.uuid)})
        return JsonResponse({"error": "The upload could not be resumed. Start a new upload."}, status=410)
    return JsonResponse(payload)


@require_http_methods(["POST"])
def resumable_complete(request, shop_slug, upload_uuid):
    if not resumable_uploads_enabled():
        raise Http404("Resumable uploads are not configured")
    shop = _active_shop(shop_slug)
    upload = _owned_upload_or_404(request, shop, upload_uuid)
    try:
        job = complete_upload(upload)
    except ProcessingBusy as exc:
        return _processing_busy_response(exc)
    except IncompleteUpload as exc:
        return JsonResponse({"error": str(exc), "incomplete": True}, status=409)
    except ShopNoLongerAccepting as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except DocumentConversionFailed as exc:
        return JsonResponse({"error": str(exc)}, status=422)
    except (ClientError, ResumableUploadError, forms.ValidationError):
        logger.exception("Could not complete multipart upload", extra={"upload_uuid": str(upload.uuid)})
        return JsonResponse({"error": "The upload could not be verified. Please retry."}, status=503)
    tokens = request.session.get("upload_tokens", [])
    request.session["upload_tokens"] = [item for item in tokens if item != upload.submission_token]
    return JsonResponse({"redirect_url": reverse("printing:otp", args=[job.uuid])})


def _processing_busy_response(exc):
    response = JsonResponse({"error": str(exc), "retryable": True}, status=503)
    response["Retry-After"] = "5"
    return response


@require_http_methods(["POST"])
def resumable_abort(request, shop_slug, upload_uuid):
    if not resumable_uploads_enabled():
        raise Http404("Resumable uploads are not configured")
    shop = _active_shop(shop_slug)
    upload = _owned_upload_or_404(request, shop, upload_uuid)
    try:
        abort_upload(upload)
    except IncompleteUpload as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except ClientError:
        logger.exception("Could not abort multipart upload", extra={"upload_uuid": str(upload.uuid)})
        return JsonResponse({"error": "The upload could not be cancelled."}, status=503)
    return HttpResponse(status=204)


def request_otp(request, job_uuid):
    job = get_object_or_404(PrintJob, uuid=job_uuid)
    jobs = list(PrintJob.objects.filter(upload_batch=job.upload_batch, shop=job.shop).order_by("created_at", "pk")) if job.upload_batch else [job]
    upi_url = None
    upi_amount = None
    if job.shop.upi_id and all(
        item.status in {PrintJob.Status.PENDING, PrintJob.Status.PRINTING}
        and not item.is_expired for item in jobs
    ):
        params = {
            "pa": job.shop.upi_id, "pn": job.shop.name, "cu": "INR",
            "tn": "Printeze print request", "tr": secrets.token_hex(16),
        }
        if job.shop.upi_merchant_code:
            params["mc"] = job.shop.upi_merchant_code
        if all(item.estimated_price is not None for item in jobs):
            upi_amount = sum(item.estimated_price for item in jobs)
            params["am"] = str(upi_amount)
        upi_url = "upi://pay?" + urlencode(params)
    response = render(request, "customer/otp.html", {"job": job, "jobs": jobs, "upi_url": upi_url, "upi_amount": upi_amount})
    response["Cache-Control"] = "private, no-store"
    return response
