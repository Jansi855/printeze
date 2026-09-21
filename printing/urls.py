from django.urls import path
from . import views

app_name = "printing"
urlpatterns = [
    path("s/<slug:shop_slug>/", views.shop_upload, name="shop_upload"),
    path("s/<slug:shop_slug>/uploads/resumable/", views.resumable_start, name="resumable_start"),
    path("s/<slug:shop_slug>/uploads/resumable/<uuid:upload_uuid>/parts/", views.resumable_parts, name="resumable_parts"),
    path("s/<slug:shop_slug>/uploads/resumable/<uuid:upload_uuid>/complete/", views.resumable_complete, name="resumable_complete"),
    path("s/<slug:shop_slug>/uploads/resumable/<uuid:upload_uuid>/abort/", views.resumable_abort, name="resumable_abort"),
    path("request/success/<uuid:job_uuid>/", views.request_success, name="success"),
]
