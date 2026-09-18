from django.urls import path
from . import views

app_name = "printing"
urlpatterns = [
    path("s/<slug:shop_slug>/", views.shop_upload, name="shop_upload"),
    path("request/success/<uuid:job_uuid>/", views.request_success, name="success"),
]
