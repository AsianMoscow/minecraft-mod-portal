from django.urls import path

from apps.knowledge import views

app_name = "knowledge"

urlpatterns = [
    path("", views.article_list, name="article-list"),
    path("category/<slug:slug>/", views.category_detail, name="category"),
    path("<slug:slug>/", views.article_detail, name="article"),
]
