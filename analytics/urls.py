from django.urls import path
from . import views

app_name = 'analytics'
urlpatterns = [path('confirm/', views.confirm, name='confirm')]
