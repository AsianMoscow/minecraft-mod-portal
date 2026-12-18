"""Публичный читающий контракт базы знаний ``knowledge.ArticleReader.v1``.

Наружу отдаются только опубликованные статьи с датой публикации. Черновики
и архивные записи неотличимы от отсутствующих и дают ``NotFound``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.knowledge.models import Article, Category

CONTRACT_VERSION = "v1"
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


class NotFound(LookupError):
    """Публичная запись базы знаний не найдена или недоступна читателю."""


@dataclass(frozen=True, slots=True)
class ArticleSummary:
    id: int
    slug: str
    title: str
    summary: str
    category_slug: str | None
    category_name: str | None
    published_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class CategoryInfo:
    id: int
    slug: str
    name: str
    parent_slug: str | None


@dataclass(frozen=True, slots=True)
class Paged[T]:
    items: tuple[T, ...]
    page: int
    page_size: int
    total: int
    total_pages: int
    has_previous: bool
    has_next: bool


def _validate_positive_int(value: object, field: str, *, maximum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValidationError({field: "Ожидается положительное целое число."})
    if maximum is not None and value > maximum:
        raise ValidationError({field: f"Значение не должно превышать {maximum}."})
    return value


def _summary_for(article: Article) -> ArticleSummary:
    category = article.category
    return ArticleSummary(
        id=article.pk,
        slug=article.slug,
        title=article.title,
        summary=article.summary.strip(),
        category_slug=category.slug if category is not None else None,
        category_name=category.name if category is not None else None,
        published_at=article.published_at,
        updated_at=article.updated_at,
    )


def get_published(slug: str) -> Article:
    """Вернуть опубликованную статью по slug или поднять ``NotFound``."""
    if not isinstance(slug, str) or not slug.strip():
        raise ValidationError({"slug": "Ожидается непустой slug."})
    article = (
        Article.objects.published()
        .select_related("category", "author")
        .filter(slug=slug.strip().lower())
        .first()
    )
    if article is None:
        raise NotFound("Статья не найдена.")
    return article


def get_category(slug: str) -> CategoryInfo:
    """Вернуть публичную категорию по slug или поднять ``NotFound``."""
    if not isinstance(slug, str) or not slug.strip():
        raise ValidationError({"slug": "Ожидается непустой slug."})
    category = (
        Category.objects.select_related("parent")
        .filter(slug=slug.strip().lower())
        .first()
    )
    if category is None:
        raise NotFound("Категория не найдена.")
    return CategoryInfo(
        id=category.pk,
        slug=category.slug,
        name=category.name,
        parent_slug=category.parent.slug if category.parent is not None else None,
    )


def list_categories() -> tuple[CategoryInfo, ...]:
    """Список всех категорий для публичного фильтра статей."""
    categories = Category.objects.select_related("parent").order_by("name", "pk")
    return tuple(
        CategoryInfo(
            id=category.pk,
            slug=category.slug,
            name=category.name,
            parent_slug=category.parent.slug if category.parent is not None else None,
        )
        for category in categories
    )


def search_published(
    query: str = "",
    page: int = 1,
    *,
    category_slug: str | None = None,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> Paged[ArticleSummary]:
    """Найти опубликованные статьи с фильтром по категории и пагинацией."""
    if query is None:
        query = ""
    if not isinstance(query, str):
        raise ValidationError({"q": "Поисковый запрос должен быть строкой."})
    query = query.strip()
    if len(query) > 200:
        raise ValidationError({"q": "Поисковый запрос длиннее 200 символов."})

    if category_slug is not None:
        if not isinstance(category_slug, str) or not category_slug.strip():
            raise ValidationError({"category": "Ожидается slug категории."})
        category_slug = category_slug.strip().lower()
        if not Category.objects.filter(slug=category_slug).exists():
            raise NotFound("Категория не найдена.")

    page = _validate_positive_int(page, "page")
    page_size = _validate_positive_int(page_size, "page_size", maximum=MAX_PAGE_SIZE)

    queryset = Article.objects.published().select_related("category")
    if category_slug is not None:
        queryset = queryset.filter(category__slug=category_slug)
    if query:
        queryset = queryset.filter(
            Q(title__icontains=query)
            | Q(summary__icontains=query)
            | Q(body__icontains=query)
        )

    total = queryset.count()
    total_pages = (total + page_size - 1) // page_size if total else 0
    offset = (page - 1) * page_size
    articles = queryset.order_by("-published_at", "-pk")[offset : offset + page_size]
    items = tuple(_summary_for(article) for article in articles)
    return Paged(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        has_previous=page > 1 and total_pages > 0,
        has_next=page < total_pages,
    )


class ArticleReader:
    """Пространство имён контракта ``knowledge.ArticleReader.v1``."""

    version = CONTRACT_VERSION
    get_published = staticmethod(get_published)
    get_category = staticmethod(get_category)
    list_categories = staticmethod(list_categories)
    search_published = staticmethod(search_published)
