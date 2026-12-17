from django.contrib import admin
from django.urls import path

from apps.core import views as core_views

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("health/live", core_views.live, name="health-live"),
    path("health/ready", core_views.ready, name="health-ready"),
]
