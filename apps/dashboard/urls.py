from django.urls import path

from apps.dashboard import views

app_name = "dashboard"

urlpatterns = [
    path("", views.home, name="home"),
    path("batch/", views.batch, name="batch"),
    path("servers/", views.server_list, name="servers"),
    path("servers/new/", views.server_create, name="server-create"),
    path("servers/<int:server_id>/edit/", views.server_edit, name="server-edit"),
    path("community/", views.community, name="community"),
    path(
        "crawler/",
        views.section,
        {"section_key": "crawler"},
        name="crawler",
    ),
    path("audit/", views.audit_list, name="audit"),
    path("audit/<int:event_id>/", views.audit_detail, name="audit-detail"),
    path(
        "backup/",
        views.section,
        {"section_key": "backup"},
        name="backup",
    ),
    path("users/", views.users, name="users"),
]
