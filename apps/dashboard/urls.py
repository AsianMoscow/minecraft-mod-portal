from django.urls import path

from apps.dashboard import views

app_name = "dashboard"

urlpatterns = [
    path("", views.home, name="home"),
    path("batch/", views.batch, name="batch"),
    path(
        "servers/",
        views.section,
        {"section_key": "servers"},
        name="servers",
    ),
    path(
        "crawler/",
        views.section,
        {"section_key": "crawler"},
        name="crawler",
    ),
    path(
        "audit/",
        views.section,
        {"section_key": "audit"},
        name="audit",
    ),
    path(
        "backup/",
        views.section,
        {"section_key": "backup"},
        name="backup",
    ),
    path(
        "users/",
        views.section,
        {"section_key": "users"},
        name="users",
    ),
]
