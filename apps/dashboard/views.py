"""Собственная административная панель: layout, навигация и permission guard."""

from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from apps.accounts.permissions import permission_required
from apps.crawler.metrics import crawl_summary
from apps.moderation.service import conflicted_count, pending_count
from apps.monitoring.reader import overview as monitoring_overview

# Разделы, которые появятся в панели отдельными шагами. Честные заглушки
# показывают только название раздела и отсутствие данных.
PLACEHOLDER_SECTIONS: dict[str, str] = {
    "servers": "Серверы",
    "crawler": "Веб-паук",
    "audit": "Журнал действий",
    "backup": "Резервные копии",
    "users": "Пользователи",
}


def _nav_items() -> list[dict[str, str]]:
    items = [{"key": "home", "label": "Обзор", "url": reverse("dashboard:home")}]
    items.append(
        {
            "key": "moderation",
            "label": "Модерация",
            "url": reverse("moderation:proposal-list"),
        }
    )
    for key, label in PLACEHOLDER_SECTIONS.items():
        items.append(
            {
                "key": key,
                "label": label,
                "url": reverse(f"dashboard:{key}"),
            }
        )
    return items


def render_control(
    request: HttpRequest,
    template_name: str,
    *,
    active_section: str,
    extra: dict[str, object] | None = None,
    status: int = 200,
) -> HttpResponse:
    context: dict[str, object] = {
        "nav_items": _nav_items(),
        "active_section": active_section,
    }
    if extra:
        context.update(extra)
    return render(request, template_name, context, status=status)


def _render_control(
    request: HttpRequest,
    template_name: str,
    *,
    active_section: str,
    extra: dict[str, object] | None = None,
) -> HttpResponse:
    return render_control(
        request,
        template_name,
        active_section=active_section,
        extra=extra,
    )


@permission_required("catalog.manage")
@require_GET
def home(request: HttpRequest) -> HttpResponse:
    return render_control(
        request,
        "dashboard/home.html",
        active_section="home",
        extra={
            "monitoring_overview": monitoring_overview(),
            "crawl_summary": crawl_summary(),
            "pending_proposals": pending_count(),
            "conflicted_proposals": conflicted_count(),
        },
    )


@permission_required("catalog.manage")
@require_GET
def section(request: HttpRequest, section_key: str) -> HttpResponse:
    title = PLACEHOLDER_SECTIONS.get(section_key)
    if title is None:
        raise Http404("Раздел администрирования не найден")
    return _render_control(
        request,
        "dashboard/section_placeholder.html",
        active_section=section_key,
        extra={"section_key": section_key, "section_title": title},
    )
