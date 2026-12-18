"""Публичные HTML-страницы базы знаний."""

from __future__ import annotations

from urllib.parse import urlencode

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from apps.knowledge.reader import (
    DEFAULT_PAGE_SIZE,
    NotFound,
    get_category,
    get_published,
    list_categories,
    search_published,
)


def _parse_page(raw: object) -> tuple[int, str | None]:
    value = raw.strip() if isinstance(raw, str) else ""
    if not value:
        return 1, None
    if not (value.isascii() and value.isdigit()):
        return 1, "Страница: укажите целое положительное число."
    page = int(value)
    if page < 1:
        return 1, "Страница: номер должен быть положительным."
    return page, None


def _page_url(
    base_path: str, query: str, page: int, category_slug: str | None = None
) -> str:
    params = {"page": page}
    if query:
        params["q"] = query
    if category_slug:
        params["category"] = category_slug
    return f"{base_path}?{urlencode(params)}"


@require_GET
def article_list(request: HttpRequest) -> HttpResponse:
    query = request.GET.get("q", "")
    if not isinstance(query, str):
        query = ""
    query = query.strip()
    category_slug = request.GET.get("category", "")
    if not isinstance(category_slug, str):
        category_slug = ""
    category_slug = category_slug.strip().lower() or None
    page, page_error = _parse_page(request.GET.get("page", ""))
    errors: list[str] = []
    if page_error is not None:
        errors.append(page_error)

    try:
        result = search_published(
            query,
            page,
            category_slug=category_slug,
            page_size=DEFAULT_PAGE_SIZE,
        )
    except NotFound as exc:
        raise Http404("Категория не найдена.") from exc

    canonical_url = request.build_absolute_uri(request.path)
    context = {
        "result": result,
        "categories": list_categories(),
        "query": query,
        "selected_category": category_slug,
        "errors": errors,
        "page_title": "База знаний",
        "canonical_url": canonical_url,
        "previous_url": (
            _page_url(request.path, query, result.page - 1, category_slug)
            if result.has_previous
            else None
        ),
        "next_url": (
            _page_url(request.path, query, result.page + 1, category_slug)
            if result.has_next
            else None
        ),
    }
    return render(request, "knowledge/article_list.html", context)


@require_GET
def category_detail(request: HttpRequest, slug: str) -> HttpResponse:
    try:
        category = get_category(slug)
        page, page_error = _parse_page(request.GET.get("page", ""))
        errors = [page_error] if page_error is not None else []
        result = search_published(
            "",
            page,
            category_slug=category.slug,
            page_size=DEFAULT_PAGE_SIZE,
        )
    except NotFound as exc:
        raise Http404("Категория не найдена.") from exc

    context = {
        "category": category,
        "result": result,
        "errors": errors,
        "canonical_url": request.build_absolute_uri(request.path),
        "previous_url": (
            _page_url(request.path, "", result.page - 1) if result.has_previous else None
        ),
        "next_url": (
            _page_url(request.path, "", result.page + 1) if result.has_next else None
        ),
    }
    return render(request, "knowledge/category_detail.html", context)


@require_GET
def article_detail(request: HttpRequest, slug: str) -> HttpResponse:
    try:
        article = get_published(slug)
    except NotFound as exc:
        raise Http404("Статья не найдена.") from exc

    context = {
        "article": article,
        "canonical_url": request.build_absolute_uri(
            reverse("knowledge:article", args=[article.slug])
        ),
    }
    return render(request, "knowledge/article_detail.html", context)
