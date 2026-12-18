"""Sitemap опубликованных карточек серверов каталога."""

from __future__ import annotations

from django.contrib.sitemaps import Sitemap
from django.urls import reverse

from apps.catalog.models import Server


class ServerSitemap(Sitemap):
    changefreq = "weekly"
    priority = 0.7

    def items(self):
        return Server.objects.filter(
            visibility=Server.Visibility.PUBLISHED
        ).order_by("name", "pk")

    def location(self, obj):
        return reverse("server-detail", args=[obj.slug])

    def lastmod(self, obj):
        return obj.updated_at or obj.created_at
