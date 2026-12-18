from django.urls import path

from apps.community import views

app_name = "community"

urlpatterns = [
    path("reviews/", views.submit_review, name="submit-review"),
    path("reports/", views.submit_report, name="submit-report"),
]
