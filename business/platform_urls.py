from django.urls import path

from . import platform_views as views
from analytics.views import dashboard as analytics_dashboard

app_name = "platform"

urlpatterns = [
    path("analytics/", analytics_dashboard, name="analytics"),
    path("site-settings/", views.site_settings, name="site_settings"),
    path("", views.dashboard, name="dashboard"),
    path("shops/", views.shops, name="shops"),
    path("approvals/", views.approvals, name="approvals"),
    path("reports/", views.reports, name="reports"),
    path("shops/<uuid:shop_uuid>/", views.shop_detail, name="shop_detail"),
    path("shops/<uuid:shop_uuid>/qr/", views.shop_qr, name="shop_qr"),
    path("shops/<uuid:shop_uuid>/approve/", views.approve_shop, name="approve_shop"),
    path("shops/<uuid:shop_uuid>/reject/", views.reject_shop, name="reject_shop"),
    path("shops/<uuid:shop_uuid>/suspend/", views.suspend_shop, name="suspend_shop"),
    path("shops/<uuid:shop_uuid>/reactivate/", views.reactivate_shop, name="reactivate_shop"),
    path("shops/<uuid:shop_uuid>/delete/", views.delete_shop, name="delete_shop"),
]
