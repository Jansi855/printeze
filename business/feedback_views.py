from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from printing.models import Shop
from .feedback_forms import PrintShopFeedbackForm


@login_required(login_url="login")
@require_http_methods(["GET", "POST"])
def feedback(request):
    if request.user.is_superuser:
        raise PermissionDenied("Platform administrators cannot submit shopkeeper feedback.")
    shop = get_object_or_404(Shop, owner=request.user)
    rating = request.GET.get("rating", "")
    initial = {"rating": rating} if rating in {"1", "2", "3", "4", "5"} else {}
    form = PrintShopFeedbackForm(request.POST if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        response = form.save(commit=False)
        response.shop = shop
        response.submitted_by = request.user
        response.save()
        request.session["printeze_feedback_submitted"] = shop.pk
        return redirect("business:feedback_success")
    return render(request, "business/feedback/form.html", {"shop": shop, "form": form})


@login_required(login_url="login")
@require_GET
def feedback_success(request):
    if request.user.is_superuser:
        raise PermissionDenied("Platform administrators cannot access shopkeeper feedback.")
    shop = get_object_or_404(Shop, owner=request.user)
    if request.session.get("printeze_feedback_submitted") != shop.pk:
        return redirect("business:feedback")
    return render(request, "business/feedback/success.html", {"shop": shop})
