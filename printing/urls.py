from django.urls import path
from . import views
from analytics.views import upload_timing

app_name = "printing"
urlpatterns = [
    path("s/<slug:shop_slug>/uploads/timing/", upload_timing, name="upload_timing"),
    path("s/<slug:shop_slug>/", views.shop_upload, name="shop_upload"),
    path("s/<slug:shop_slug>/requests/", views.submit_request, name="submit_request"),
    path("s/<slug:shop_slug>/uploads/resumable/", views.resumable_start, name="resumable_start"),
    path("s/<slug:shop_slug>/uploads/resumable/<uuid:upload_uuid>/parts/", views.resumable_parts, name="resumable_parts"),
    path("s/<slug:shop_slug>/uploads/resumable/<uuid:upload_uuid>/complete/", views.resumable_complete, name="resumable_complete"),
    path("s/<slug:shop_slug>/uploads/resumable/<uuid:upload_uuid>/abort/", views.resumable_abort, name="resumable_abort"),
    path("request/otp/<uuid:job_uuid>/", views.request_otp, name="otp"),
]
