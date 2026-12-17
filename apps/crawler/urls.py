from django.urls import path

from apps.crawler import views

app_name = "crawler"

urlpatterns = [
    path(
        "sources/<int:source_id>/refresh/",
        views.manual_refresh,
        name="manual-refresh",
    ),
    path(
        "sources/<int:source_id>/status/",
        views.source_status,
        name="source-status",
    ),
    path("runs/<int:run_id>/", views.run_status, name="run-status"),
]
