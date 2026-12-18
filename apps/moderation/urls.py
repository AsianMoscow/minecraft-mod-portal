from django.urls import path

from apps.moderation import views

app_name = "moderation"

urlpatterns = [
    path("", views.proposal_list, name="proposal-list"),
    path(
        "proposals/<int:proposal_id>/",
        views.proposal_detail,
        name="proposal-detail",
    ),
    path(
        "proposals/<int:proposal_id>/decide/",
        views.proposal_decide,
        name="proposal-decide",
    ),
]
