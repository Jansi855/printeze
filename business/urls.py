from django.urls import path
from . import views
from . import feedback_views

app_name = "business"
urlpatterns = [
    path("feedback/", feedback_views.feedback, name="feedback"),
    path("feedback/success/", feedback_views.feedback_success, name="feedback_success"),
    path("register/", views.register, name="register"),
    path("setup/", views.setup, name="setup"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("dashboard/jobs/", views.dashboard_jobs_fragment, name="dashboard_jobs_fragment"),
    path("submit/", views.submit_shop, name="submit"),
    path("settings/", views.settings_view, name="settings"),
    path("qr/", views.qr_page, name="qr"),
    path("qr/image/", views.qr_image, name="qr_image"),
    path("qr/poster.png", views.qr_poster_image, name="qr_poster_image"),
    path("qr/preview.png", views.qr_poster_preview, name="qr_poster_preview"),
    path("qr/poster/", views.qr_poster, name="qr_poster"),
    path("qr/design/save/", views.qr_design_save, name="qr_design_save"),
    path("qr/design/reset/", views.qr_design_reset, name="qr_design_reset"),
    path("analytics/", views.analytics, name="analytics"),
    path("analytics/report.csv", views.analytics_csv, name="analytics_csv"),
    path("analytics/report.pdf", views.analytics_pdf, name="analytics_pdf"),
    path("activity/", views.activity, name="activity"),
    path("account/", views.account, name="account"),
]
