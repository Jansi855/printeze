import secrets

from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .forms import PrintJobForm
from .models import PrintJob, Shop
from .services import UploadFailed, create_print_jobs
from core.throttling import request_allowed


@require_http_methods(["GET", "POST"])
def shop_upload(request, shop_slug):
    shop = get_object_or_404(Shop, slug=shop_slug)
    if shop.status in {Shop.Status.DRAFT, Shop.Status.PENDING_APPROVAL}:
        return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "This Printeze counter is not active yet."})
    if shop.status in {Shop.Status.REJECTED, Shop.Status.SUSPENDED}:
        return render(request, "customer/shop_unavailable.html", {"shop": shop, "message": "This Printeze counter is currently unavailable."})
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
        form = PrintJobForm(initial={"submission_token": token}, shop=shop)
    else:
        form = PrintJobForm(request.POST, request.FILES, shop=shop)
    if request.method == "POST" and form.is_valid():
        token = form.cleaned_data["submission_token"]
        tokens = request.session.get("upload_tokens", [])
        if token not in tokens:
            form.add_error(None, "This form was already submitted or expired. Refresh the page and try again.")
            return render(request, "customer/upload.html", {"shop": shop, "form": form})
        try:
            jobs = create_print_jobs(form=form, shop=shop)
        except UploadFailed:
            form.add_error(None, "We couldn't save your files. Please select them again and retry.")
            return render(request, "customer/upload.html", {"shop": shop, "form": form}, status=503)
        request.session["upload_tokens"] = [item for item in tokens if item != token]
        return redirect("printing:success", job_uuid=jobs[0].uuid)
    return render(request, "customer/upload.html", {"shop": shop, "form": form})


def request_success(request, job_uuid):
    job = get_object_or_404(PrintJob, uuid=job_uuid)
    jobs = list(PrintJob.objects.filter(upload_batch=job.upload_batch, shop=job.shop).order_by("created_at", "pk")) if job.upload_batch else [job]
    return render(request, "customer/success.html", {"job": job, "jobs": jobs})
