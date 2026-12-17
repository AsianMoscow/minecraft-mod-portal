"""Публичные HTML-страницы каталога."""

from __future__ import annotations

from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.catalog.monitoring import get_monitoring_info
from apps.catalog.reader import (
    DEFAULT_PAGE_SIZE,
    NotFound,
    ServerFilters,
    ServerReader,
)

_FILTER_FIELDS = (
    ("edition", "Издание"),
    ("minecraft_version", "Версия Minecraft"),
    ("loader", "Загрузчик"),
    ("mod", "Мод"),
)


def _parse_filters(params: QueryDict) -> tuple[ServerFilters, dict[str, str], list[str]]:
    """Разобрать GET-фильтры, сохранив введённые значения и показав ошибки."""
    valid: dict[str, str | None] = {}
    bound: dict[str, str] = {}
    errors: list[str] = []

    for field, label in _FILTER_FIELDS:
        raw = params.get(field, "")
        if not isinstance(raw, str):
            raw = ""
        bound[field] = raw.strip()
        try:
            candidate = ServerFilters(**{field: raw})
        except ValidationError as exc:
            errors.append(f"{label}: {' '.join(exc.messages)}")
            valid[field] = None
        else:
            valid[field] = getattr(candidate, field)

    return ServerFilters(**valid), bound, errors


def _parse_page(raw: str) -> tuple[int, str | None]:
    value = raw.strip() if isinstance(raw, str) else ""
    if not value:
        return 1, None
    if not (value.isascii() and value.isdigit()):
        return 1, "Страница: укажите целое положительное число."
    page = int(value)
    if page < 1:
        return 1, "Страница: номер должен быть положительным."
    return page, None


def _page_url(query: str, page: int) -> str:
    return f"?{query}&page={page}" if query else f"?page={page}"


@require_GET
def server_list(request: HttpRequest) -> HttpResponse:
    filters, bound, errors = _parse_filters(request.GET)
    page, page_error = _parse_page(request.GET.get("page", ""))
    if page_error is not None:
        errors.append(page_error)

    result = ServerReader.list_servers(filters, page, page_size=DEFAULT_PAGE_SIZE)
    query = urlencode(
        {
            key: value
            for key, value in (
                ("edition", filters.edition),
                ("minecraft_version", filters.minecraft_version),
                ("loader", filters.loader),
                ("mod", filters.mod),
            )
            if value is not None
        }
    )

    previous_url = None
    if result.total_pages and result.page > result.total_pages:
        previous_url = _page_url(query, result.total_pages)
    elif result.has_previous:
        previous_url = _page_url(query, result.page - 1)
    next_url = _page_url(query, result.page + 1) if result.has_next else None
    first_url = _page_url(query, 1) if result.total_pages and result.page > 1 else None

    context = {
        "result": result,
        "filters": filters,
        "bound": bound,
        "errors": errors,
        "query_string": query,
        "previous_url": previous_url,
        "next_url": next_url,
        "first_url": first_url,
    }
    template_name = (
        "catalog/_server_results.html"
        if request.headers.get("HX-Request") == "true"
        else "catalog/server_list.html"
    )
    response = render(request, template_name, context)
    response["Vary"] = "HX-Request"
    return response


@require_GET
def server_detail(request: HttpRequest, slug: str) -> HttpResponse:
    try:
        server = ServerReader.get_server_detail(slug, monitoring_reader=get_monitoring_info)
    except NotFound as exc:
        raise Http404("Сервер не найден.") from exc
    return render(request, "catalog/server_detail.html", {"server": server})
