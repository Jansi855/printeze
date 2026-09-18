from django.contrib import admin
from django.urls import include, path

from core import views as core_views

handler403 = "core.views.permission_denied"
handler404 = "core.views.page_not_found"
handler500 = "core.views.server_error"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", core_views.home, name="home"),
    path("privacy/", core_views.privacy, name="privacy"),
    path("terms/", core_views.terms, name="terms"),
    path("", include("printing.urls")),
    path("staff/", include("accounts.urls")),
    path("staff/", include("staff_dashboard.urls")),
]
