from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.sitemaps.views import sitemap
from django.urls import include, path

from apps.catalog import views as catalog_views
from apps.catalog.sitemaps import ServerSitemap
from apps.core import views as core_views
from apps.knowledge.sitemaps import ArticleSitemap

sitemaps = {"articles": ArticleSitemap, "servers": ServerSitemap}

urlpatterns = [
    path("", core_views.home, name="home"),
    path("catalog/", include("apps.catalog.urls")),
    path("control/moderation/", include("apps.moderation.urls")),
    path("control/backup/", include("apps.backup.urls")),
    path("control/", include("apps.dashboard.urls")),
    path("manage/crawler/", include("apps.crawler.urls")),
    path("knowledge/", include("apps.knowledge.urls")),
    path("sitemap.xml", sitemap, {"sitemaps": sitemaps}, name="sitemap"),
    path("servers/<slug:slug>/", catalog_views.server_detail, name="server-detail"),
    path("servers/<slug:slug>/", include("apps.community.urls")),
    path(
        "login/",
        auth_views.LoginView.as_view(redirect_authenticated_user=True),
        name="login",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("django-admin/", admin.site.urls),
    path("health/live", core_views.live, name="health-live"),
    path("health/ready", core_views.ready, name="health-ready"),
]
