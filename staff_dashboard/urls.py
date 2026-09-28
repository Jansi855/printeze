from django.urls import path
from . import views

app_name = "staff_dashboard"
urlpatterns = [
    path("dashboard/", views.dashboard, name="dashboard"),
    path("jobs/", views.dashboard, name="jobs"),
    path("jobs/fragment/", views.jobs_fragment, name="jobs_fragment"),
    path("jobs/updates/", views.jobs_updates, name="jobs_updates"),
    path("job/<uuid:job_uuid>/", views.job_detail, name="job_detail"),
    path("job/<uuid:job_uuid>/edit/", views.edit_job, name="edit_job"),
    path("job/<uuid:job_uuid>/printing/", views.mark_printing, name="mark_printing"),
    path("job/<uuid:job_uuid>/price/", views.update_job_price, name="update_job_price"),
    path("job/<uuid:job_uuid>/complete/", views.complete_job, name="complete_job"),
    path("job/<uuid:job_uuid>/adjust/", views.adjust_job, name="adjust_job"),
    path("job/<uuid:job_uuid>/cancel/", views.cancel_job, name="cancel_job"),
    path("job/<uuid:job_uuid>/preview/", views.preview_file, name="preview"),
    path("job/<uuid:job_uuid>/preview/page/<int:page_number>/", views.preview_page, name="preview_page"),
    path("job/<uuid:job_uuid>/print/", views.print_page, name="print_page"),
    path("job/<uuid:job_uuid>/print/page/<int:page_number>/", views.print_page_asset, name="print_page_asset"),
    path("qr/", views.qr_page, name="qr"),
    path("qr/<uuid:shop_uuid>/", views.shop_qr, name="shop_qr"),
]
