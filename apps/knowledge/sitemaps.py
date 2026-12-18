"""Карта сайта базы знаний: только опубликованные статьи."""

from __future__ import annotations

from django.contrib.sitemaps import Sitemap
from django.urls import reverse

from apps.knowledge.models import Article


class ArticleSitemap(Sitemap):
    changefreq = "weekly"
    priority = 0.6

    def items(self):
        return Article.objects.published().order_by("-published_at", "-pk")

    def location(self, obj: Article) -> str:
        return reverse("knowledge:article", args=[obj.slug])

    def lastmod(self, obj: Article):
        return obj.updated_at or obj.published_at
