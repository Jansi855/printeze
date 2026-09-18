import secrets

from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from .forms import PrintJobForm
from .models import PrintJob, Shop
from .services import create_print_job


@require_http_methods(["GET", "POST"])
def shop_upload(request, shop_slug):
    shop = get_object_or_404(Shop, slug=shop_slug)
    if not shop.is_active:
        raise Http404("Shop is unavailable")
    if request.method == "GET":
        token = secrets.token_urlsafe(24)
        tokens = request.session.get("upload_tokens", [])[-9:]
        request.session["upload_tokens"] = [*tokens, token]
        form = PrintJobForm(initial={"submission_token": token})
    else:
        form = PrintJobForm(request.POST, request.FILES)
    if request.method == "POST" and form.is_valid():
        token = form.cleaned_data["submission_token"]
        tokens = request.session.get("upload_tokens", [])
        if token not in tokens:
            form.add_error(None, "This form was already submitted or expired. Refresh the page and try again.")
            return render(request, "customer/upload.html", {"shop": shop, "form": form})
        job = create_print_job(form=form, shop=shop)
        request.session["upload_tokens"] = [item for item in tokens if item != token]
        return redirect("printing:success", job_uuid=job.uuid)
    return render(request, "customer/upload.html", {"shop": shop, "form": form})


def request_success(request, job_uuid):
    job = get_object_or_404(PrintJob, uuid=job_uuid)
    return render(request, "customer/success.html", {"job": job})
