from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from accounts.views import AccountLoginView, StaffLogoutView, ThrottledPasswordResetView
from business.views import register
from business.location_views import reverse_location
from core import views as core_views

handler403 = "core.views.permission_denied"
handler404 = "core.views.page_not_found"
handler500 = "core.views.server_error"
handler400 = "core.views.bad_request"

urlpatterns = [
    path("analytics/", include("analytics.urls")),
    path("api/location/reverse/", reverse_location, name="reverse_location"),
    path("admin/", admin.site.urls),
    path("health/", core_views.health, name="health"),
    path("", core_views.home, name="home"),
    path("about/", core_views.about, name="about"),
    path("privacy/", core_views.privacy, name="privacy"),
    path("terms/", core_views.terms, name="terms"),
    path("for-print-shops/", core_views.for_print_shops, name="for_print_shops"),
    path("contact/", core_views.contact, name="contact"),
    path("robots.txt", core_views.robots_txt, name="robots_txt"),
    path("sitemap.xml", core_views.sitemap, name="sitemap"),
    path("login/", AccountLoginView.as_view(), name="login"),
    path("logout/", StaffLogoutView.as_view(), name="logout"),
    path("forgot-password/", ThrottledPasswordResetView.as_view(template_name="registration/password_reset_form.html", email_template_name="registration/password_reset_email.txt", subject_template_name="registration/password_reset_subject.txt"), name="password_reset"),
    path("forgot-password/done/", auth_views.PasswordResetDoneView.as_view(template_name="registration/password_reset_done.html"), name="password_reset_done"),
    path("password-reset/", ThrottledPasswordResetView.as_view(template_name="registration/password_reset_form.html", email_template_name="registration/password_reset_email.txt", subject_template_name="registration/password_reset_subject.txt"), name="password_reset_legacy"),
    path("reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(template_name="registration/password_reset_confirm.html"), name="password_reset_confirm"),
    path("reset/done/", auth_views.PasswordResetCompleteView.as_view(template_name="registration/password_reset_complete.html"), name="password_reset_complete"),
    path("register/", register, name="register"),
    path("platform/", include("business.platform_urls")),
    path("business/", include("business.urls")),
    path("", include("printing.urls")),
    path("staff/", include("accounts.urls")),
    path("staff/", include("staff_dashboard.urls")),
]
