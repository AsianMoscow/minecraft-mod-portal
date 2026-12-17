from django.urls import path

from apps.backup import views

app_name = "backup"

urlpatterns = [
    path("export/", views.request_export_view, name="export"),
]
