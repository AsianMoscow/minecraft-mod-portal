from django.urls import path

from apps.backup import views

app_name = "backup"

urlpatterns = [
    path("", views.status_view, name="status"),
    path("export/", views.request_export_view, name="export"),
    path("jobs/<int:job_id>/download/", views.download_view, name="download"),
]
