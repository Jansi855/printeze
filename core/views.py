import re
from urllib.parse import urlencode
import time

from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.urls import reverse
from django.shortcuts import render


def health(request):
    return JsonResponse({"status": "ok"})


def home(request):
    return render(request, "home.html")


def about(request):
    time.sleep(4)
    return render(request, "about.html")


def privacy(request):
    return render(request, "privacy.html")


def terms(request):
    return render(request, "terms.html")


def for_print_shops(request):
    return render(request, "for_print_shops.html")


def contact(request):
    return render(request, "contact.html")


def robots_txt(request):
    lines = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin/",
        "Disallow: /platform/",
        "Disallow: /staff/",
        "Disallow: /business/",
        "Disallow: /forgot-password/",
        "Disallow: /password-reset/",
        "Disallow: /reset/",
        "Disallow: /s/",
        f"Sitemap: https://printeze.in{reverse('sitemap')}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


def sitemap(request):
    route_names = ("home", "about", "for_print_shops", "privacy", "terms", "contact")
    urls = [f"https://printeze.in{reverse(name)}" for name in route_names]
    return render(request, "sitemap.xml", {"urls": urls}, content_type="application/xml")


def page_not_found(request, exception):
    return render(request, "errors/404.html", status=404)


def bad_request(request, exception):
    return render(request, "errors/400.html", status=400)


def permission_denied(request, exception):
    return render(request, "errors/403.html", status=403)


def csrf_failure(request, reason=""):
    """Turn stale customer-upload POST replays into a safe, fresh GET."""
    if request.method == "POST" and re.fullmatch(r"/s/[-a-zA-Z0-9_]+/", request.path):
        response = HttpResponseRedirect(f"{request.path}?{urlencode({'upload_error': 'expired'})}")
        response.status_code = 303
        response["Cache-Control"] = "no-store"
        return response
    return render(request, "errors/403.html", {"csrf_failed": True}, status=403)


def server_error(request):
    return render(request, "errors/500.html", status=500)
