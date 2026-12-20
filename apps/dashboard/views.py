"""Собственная административная панель: layout, навигация и permission guard."""

from __future__ import annotations

from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import Http404, HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from apps.accounts.permissions import permission_required
from apps.audit.reader import AuditFilters, query_events
from apps.audit.reader import NotFound as AuditNotFound
from apps.audit.recorder import AuditRecorder
from apps.catalog.editor import (
    Conflict,
    create_server,
    edit_server_relations,
    update_server,
)
from apps.catalog.editor import NotFound as CatalogNotFound
from apps.catalog.models import Server
from apps.community.moderation import overview as community_overview
from apps.crawler.metrics import crawl_summary
from apps.crawler.models import CrawlSource
from apps.dashboard.batch import ConfirmationRequired, batch_proposals
from apps.moderation.models import ChangeProposal
from apps.moderation.service import conflicted_count, pending_count
from apps.monitoring.reader import overview as monitoring_overview

# Разделы, которые появятся в панели отдельными шагами. Честные заглушки
# показывают только название раздела и отсутствие данных.
PLACEHOLDER_SECTIONS: dict[str, str] = {
    "crawler": "Веб-паук",
    "backup": "Резервные копии",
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
    items.extend(
        [
            {"key": "community", "label": "Сообщество", "url": reverse("dashboard:community")},
            {"key": "servers", "label": "Серверы", "url": reverse("dashboard:servers")},
        ]
    )
    items.append({"key": "audit", "label": "Журнал действий", "url": reverse("dashboard:audit")})
    items.append({"key": "users", "label": "Пользователи", "url": reverse("dashboard:users")})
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


def _batch_context(request: HttpRequest, **extra: object) -> dict[str, object]:
    proposals = (
        ChangeProposal.objects.filter(
            status__in=[
                ChangeProposal.Status.PENDING,
                ChangeProposal.Status.CONFLICTED,
            ]
        )
        .select_related("server")
        .order_by("-created_at", "-pk")
    )
    context: dict[str, object] = {"proposals": proposals}
    context.update(extra)
    return context


@permission_required("catalog.manage")
@require_http_methods(["GET", "POST"])
def batch(request: HttpRequest) -> HttpResponse:
    if request.method == "GET":
        return render_control(
            request,
            "dashboard/batch.html",
            active_section="moderation",
            extra=_batch_context(request),
        )
    mode = request.POST.get("mode", "")
    action = request.POST.get("action", "")
    note = request.POST.get("decision_note", "")
    raw_ids = request.POST.getlist("proposal_ids")
    try:
        ids = [int(value) for value in raw_ids]
    except (TypeError, ValueError):
        return render_control(
            request,
            "dashboard/batch.html",
            active_section="moderation",
            extra=_batch_context(request, errors=["Некорректный список предложений."]),
            status=400,
        )
    if mode == "preview":
        try:
            result = batch_proposals(
                request.user, ids, action, dry_run=True, note=note
            )
        except ValidationError as exc:
            return render_control(
                request,
                "dashboard/batch.html",
                active_section="moderation",
                extra=_batch_context(
                    request,
                    errors=exc.messages,
                    selected_ids=ids,
                    action=action,
                    decision_note=note,
                ),
                status=400,
            )
        return render_control(
            request,
            "dashboard/batch.html",
            active_section="moderation",
            extra=_batch_context(
                request,
                preview_result=result,
                selected_ids=ids,
                action=action,
                decision_note=note,
            ),
        )
    if mode == "confirm":
        if request.POST.get("confirm") != "1":
            return render_control(
                request,
                "dashboard/batch.html",
                active_section="moderation",
                extra=_batch_context(
                    request, errors=["Подтвердите выполнение массовой операции."],
                    selected_ids=ids, action=action, decision_note=note,
                ),
                status=400,
            )
        try:
            result = batch_proposals(
                request.user, ids, action, dry_run=False, confirm=True, note=note
            )
        except ConfirmationRequired as exc:
            return render_control(
                request,
                "dashboard/batch.html",
                active_section="moderation",
                extra=_batch_context(request, errors=[str(exc)]),
                status=400,
            )
        except ValidationError as exc:
            return render_control(
                request,
                "dashboard/batch.html",
                active_section="moderation",
                extra=_batch_context(
                    request,
                    errors=exc.messages,
                    selected_ids=ids,
                    action=action,
                    decision_note=note,
                ),
                status=400,
            )
        return render_control(
            request,
            "dashboard/batch.html",
            active_section="moderation",
            extra=_batch_context(request, result=result),
        )
    return render_control(
        request,
        "dashboard/batch.html",
        active_section="moderation",
        extra=_batch_context(
            request,
            errors=["Неизвестный режим операции."],
            selected_ids=ids,
            action=action,
            decision_note=note,
        ),
        status=400,
    )


def _parse_positive(value: str | None, field: str) -> tuple[int | None, str | None]:
    raw = (value or "").strip()
    if not raw:
        return None, None
    if not (raw.isascii() and raw.isdigit()) or int(raw) < 1:
        return None, f"{field}: укажите целое положительное число."
    return int(raw), None


def _parse_audit_filters(params: QueryDict) -> tuple[AuditFilters, dict[str, str], list[str]]:
    bound = {
        key: params.get(key, "").strip()
        for key in ("actor_id", "verb", "target_type", "target_id", "date_from", "date_to")
    }
    errors: list[str] = []
    actor_id, actor_error = _parse_positive(bound["actor_id"], "ID актора")
    if actor_error:
        errors.append(actor_error)
    try:
        filters = AuditFilters(
            actor_id=actor_id,
            verb=bound["verb"] or None,
            target_type=bound["target_type"] or None,
            target_id=bound["target_id"] or None,
            date_from=bound["date_from"] or None,
            date_to=bound["date_to"] or None,
        )
        # Проверяем фильтры чтением первой страницы только в view-вызове.
    except ValidationError as exc:
        errors.extend(exc.messages)
        filters = AuditFilters()
    return filters, bound, errors


def _parse_page(raw: str | None) -> tuple[int, str | None]:
    value = (raw or "").strip()
    if not value:
        return 1, None
    if not (value.isascii() and value.isdigit()) or int(value) < 1:
        return 1, "Страница: укажите целое положительное число."
    return int(value), None


def _audit_page_url(query: str, page: int) -> str:
    return f"?{query}&page={page}" if query else f"?page={page}"


@permission_required("catalog.manage")
@require_GET
def audit_list(request: HttpRequest) -> HttpResponse:
    from urllib.parse import urlencode

    filters, bound, errors = _parse_audit_filters(request.GET)
    page, page_error = _parse_page(request.GET.get("page"))
    if page_error:
        errors.append(page_error)
    try:
        result = query_events(filters, page)
    except ValidationError as exc:
        errors.extend(exc.messages)
        result = query_events(AuditFilters(), 1)
        page = 1
    query = urlencode({key: value for key, value in bound.items() if value})
    return render_control(
        request,
        "dashboard/audit_list.html",
        active_section="audit",
        extra={
            "result": result,
            "bound": bound,
            "errors": errors,
            "previous_url": _audit_page_url(query, page - 1) if result.has_previous else None,
            "next_url": _audit_page_url(query, page + 1) if result.has_next else None,
        },
    )


@permission_required("catalog.manage")
@require_GET
def audit_detail(request: HttpRequest, event_id: int) -> HttpResponse:
    from apps.audit.reader import get_event

    try:
        event = get_event(event_id)
    except AuditNotFound as exc:
        raise Http404("Событие журнала не найдено.") from exc
    return render_control(
        request,
        "dashboard/audit_detail.html",
        active_section="audit",
        extra={"event": event},
    )


@permission_required("catalog.manage")
@require_GET
def users(request: HttpRequest) -> HttpResponse:
    from django.contrib.auth import get_user_model

    user_rows = list(
        get_user_model()
        .objects.order_by("username", "pk")
        .values("id", "username", "email", "role", "is_active", "is_staff", "date_joined")
    )
    return render_control(
        request,
        "dashboard/users.html",
        active_section="users",
        extra={"users": user_rows},
    )


@permission_required("catalog.manage")
@require_GET
def community(request: HttpRequest) -> HttpResponse:
    return render_control(
        request,
        "dashboard/community.html",
        active_section="community",
        extra={"overview": community_overview()},
    )


@permission_required("catalog.manage")
@require_http_methods(["GET", "POST"])
def crawler_sources(request: HttpRequest) -> HttpResponse:
    errors: list[str] = []
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "create":
            server_id = request.POST.get("server_id", "")
            url = request.POST.get("url", "").strip()
            server = Server.objects.filter(pk=server_id).first() if server_id.isdigit() else None
            if server is None:
                errors.append("Выберите существующий сервер.")
            else:
                try:
                    source = CrawlSource(server=server, url=url, is_approved=False, enabled=True)
                    source.full_clean()
                    source.save()
                except ValidationError as exc:
                    errors = exc.messages
                else:
                    AuditRecorder.record_event(
                        request.user.pk, "crawler.source.added.v1", "crawl_source",
                        str(source.pk), f"dashboard.crawler_source.add:{source.pk}", None, None,
                        {"server_id": server.pk, "url": source.url},
                    )
                    messages.success(request, "Источник добавлен и ожидает одобрения.")
                    return redirect("dashboard:crawler")
        elif action in {"approve", "revoke", "toggle"}:
            source = CrawlSource.objects.filter(pk=request.POST.get("source_id", "")).first()
            if source is None:
                raise Http404
            if action == "approve":
                source.is_approved = True
            elif action == "revoke":
                source.is_approved = False
            else:
                source.enabled = not source.enabled
            source.full_clean()
            source.save()
            AuditRecorder.record_event(
                request.user.pk, "crawler.source.updated.v1", "crawl_source",
                str(source.pk), f"dashboard.crawler_source.{action}:{source.pk}", None, None,
                {"approved": source.is_approved, "enabled": source.enabled},
            )
            return redirect("dashboard:crawler")
    sources = list(
        CrawlSource.objects.select_related("server").order_by("server__name", "url", "pk")
    )
    servers = list(Server.objects.order_by("name", "pk").values("id", "name", "slug"))
    return render_control(
        request, "dashboard/crawler_sources.html", active_section="crawler",
        extra={"sources": sources, "servers": servers, "errors": errors},
    )


@permission_required("catalog.manage")
@require_GET
def server_list(request: HttpRequest) -> HttpResponse:
    servers = list(
        Server.objects.order_by("name", "pk").values(
            "id", "slug", "name", "edition", "minecraft_version", "visibility", "version"
        )
    )
    return render_control(
        request,
        "dashboard/server_list.html",
        active_section="servers",
        extra={"servers": servers},
    )


@permission_required("catalog.manage")
@require_http_methods(["GET", "POST"])
def server_create(request: HttpRequest) -> HttpResponse:
    values = {field: "" for field in SERVER_EDIT_FIELDS}
    values["visibility"] = Server.Visibility.HIDDEN
    errors: list[str] = []
    status = 200
    if request.method == "POST":
        values = {field: request.POST.get(field, "").strip() for field in SERVER_EDIT_FIELDS}
        try:
            created = create_server(
                request.user.pk,
                values,
                request_id=f"dashboard.server_create:{request.user.pk}",
            )
        except ValidationError as exc:
            errors = exc.messages
            status = 400
        else:
            messages.success(request, f"Сервер «{created.name}» создан.")
            return redirect("dashboard:server-edit", server_id=created.id)
    return render_control(
        request,
        "dashboard/server_create.html",
        active_section="servers",
        extra={
            "values": values,
            "errors": errors,
            "edition_choices": Server.Edition.choices,
            "visibility_choices": Server.Visibility.choices,
        },
        status=status,
    )


SERVER_EDIT_FIELDS = (
    "slug",
    "name",
    "edition",
    "minecraft_version",
    "description",
    "logo",
    "visibility",
)


def _server_form_values(server: Server) -> dict[str, str]:
    return {field: str(getattr(server, field)) for field in SERVER_EDIT_FIELDS}


def _render_server_edit(
    request: HttpRequest,
    server: Server,
    *,
    values: dict[str, str] | None = None,
    errors: list[str] | None = None,
    expected_version: int | None = None,
    status: int = 200,
) -> HttpResponse:
    return render_control(
        request,
        "dashboard/server_edit.html",
        active_section="servers",
        extra={
            "server": server,
            "values": values or _server_form_values(server),
            "errors": errors or [],
            "expected_server_version": expected_version or server.version,
            "edition_choices": Server.Edition.choices,
            "visibility_choices": Server.Visibility.choices,
            "relation_mods": server.server_mods.select_related("mod").order_by(
                "mod__canonical_name"
            ),
            "relation_wipes": server.wipe_events.all(),
            "relation_features": server.game_features.all(),
            "relation_links": server.links.all(),
            "relation_media": server.media_assets.all(),
            "relation_modpacks": server.modpacks.all(),
            "wipe_status_choices": [
                ("occurred", "Прошедший"),
                ("announced", "Объявленный"),
            ],
            "link_type_choices": [
                ("website", "Сайт"),
                ("discord", "Discord"),
                ("telegram", "Telegram"),
                ("vk", "VK"),
            ],
            "media_type_choices": [("image", "Изображение"), ("video", "Видео")],
        },
        status=status,
    )


@permission_required("catalog.manage")
@require_http_methods(["GET", "POST"])
def server_edit(request: HttpRequest, server_id: int) -> HttpResponse:
    server = get_object_or_404(Server, pk=server_id)
    if request.method == "GET":
        return _render_server_edit(request, server)
    relation_action = request.POST.get("relation_action", "").strip()
    if relation_action:
        expected_relation, relation_error = _parse_positive(
            request.POST.get("expected_server_version"), "Версия сервера"
        )
        if expected_relation is None:
            return _render_server_edit(
                request,
                server,
                errors=[relation_error or "Укажите версию сервера."],
                status=400,
            )
        try:
            relation_result = edit_server_relations(
                request.user.pk,
                server.pk,
                expected_relation,
                relation_action,
                request.POST.dict(),
                request_id=f"dashboard.server_relations:{server.pk}:{uuid4().hex}",
            )
        except ValidationError as exc:
            server.refresh_from_db()
            return _render_server_edit(
                request, server, errors=exc.messages, status=400
            )
        except Conflict as exc:
            server.refresh_from_db()
            return _render_server_edit(
                request,
                server,
                errors=["Карточка сервера уже изменилась. Обновите страницу и повторите правку."],
                expected_version=exc.current_version,
                status=409,
            )
        except CatalogNotFound as exc:
            raise Http404("Сервер не найден.") from exc
        messages.success(request, f"Связи сервера сохранены (версия {relation_result.version}).")
        return redirect("dashboard:server-edit", server_id=server.pk)
    expected, error = _parse_positive(
        request.POST.get("expected_server_version"), "Версия сервера"
    )
    values = {field: request.POST.get(field, "").strip() for field in SERVER_EDIT_FIELDS}
    if expected is None:
        return _render_server_edit(
            request,
            server,
            values=values,
            errors=[error or "Укажите версию сервера."],
            status=400,
        )
    patch = {
        field: values[field]
        for field in SERVER_EDIT_FIELDS
        if values[field] != str(getattr(server, field))
    }
    if not patch:
        return _render_server_edit(
            request,
            server,
            values=values,
            errors=["Изменений нет."],
            expected_version=server.version,
            status=400,
        )
    try:
        result = update_server(
            request.user.pk,
            server.pk,
            expected,
            patch,
            request_id=f"dashboard.server_edit:{server.pk}",
        )
    except ValidationError as exc:
        return _render_server_edit(
            request,
            server,
            values=values,
            errors=exc.messages,
            expected_version=server.version,
            status=400,
        )
    except IntegrityError:
        return _render_server_edit(
            request,
            server,
            values=values,
            errors=["Не удалось сохранить сервер: проверьте уникальность slug."],
            expected_version=server.version,
            status=400,
        )
    except Conflict as exc:
        return _render_server_edit(
            request,
            server,
            values=values,
            errors=["Карточка сервера уже изменилась. Обновите страницу и повторите правку."],
            expected_version=exc.current_version,
            status=409,
        )
    except CatalogNotFound as exc:
        raise Http404("Сервер не найден.") from exc
    server.refresh_from_db()
    messages.success(
        request,
        f"Сервер сохранён (версия {result.version}).",
    )
    return redirect("dashboard:server-edit", server_id=server.pk)
