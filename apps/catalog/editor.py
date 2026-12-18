"""Сервис редактирования каталога ``catalog.ServerEditor.v1``.

Создание и изменение сервера доступны только активному пользователю с ролью
``admin``. Запись сервера и событие аудита выполняются в одной транзакции:
ошибка аудита откатывает изменение.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.accounts.permissions import require_permission
from apps.audit.recorder import AuditRecorder
from apps.catalog.models import (
    GameFeature,
    Mod,
    Modpack,
    Server,
    ServerLink,
    ServerMod,
    WipeEvent,
    normalize_feature_key,
    normalize_mod_name,
)
from apps.catalog.reader import NotFound, ServerSummary

CONTRACT_VERSION = "v1"


@dataclass(frozen=True, slots=True)
class UpdatedServer:
    """Результат обновления сервера с новой версией для optimistic locking."""

    server: ServerSummary
    version: int


@dataclass(frozen=True, slots=True)
class ApprovedPatchContext:
    """Внутренний контекст одобренного модерацией изменения полей сервера."""

    proposal_id: int
    reviewer_id: int
    accepted_paths: frozenset[str]
    decision_id: int | None = None


class Conflict(Exception):
    """Версия сервера уже изменена другим запросом."""

    def __init__(self, expected_version: int, current_version: int) -> None:
        self.expected_version = expected_version
        self.current_version = current_version
        super().__init__(
            f"Конфликт версий сервера: ожидалась {expected_version}, "
            f"текущая {current_version}."
        )

_CREATE_FIELDS = frozenset(
    {
        "slug",
        "name",
        "edition",
        "minecraft_version",
        "description",
        "logo",
        "visibility",
    }
)

# Пути поля, которые трактуются как список модов (ServerMod + Mod), а не
# скалярное поле сервера.
_MOD_LIST_PATHS = frozenset({"mods.list", "mods"})
_MOD_CHANGE_TYPES = frozenset({"add", "remove", "replace"})

# Пути, которые трактуются как событие вайпа (WipeEvent), а не скалярное поле.
_WIPE_PATHS = frozenset({"wipe.last", "wipe.next"})
_WIPE_CHANGE_TYPES = frozenset({"add", "remove", "replace"})

# Префикс путей игровых особенностей (GameFeature) и допустимые типы изменений.
_GAMEPLAY_PREFIX = "gameplay."
_GAMEPLAY_CHANGE_TYPES = frozenset({"add", "remove", "replace"})


def _require_admin(actor_admin_id: object) -> int:
    is_positive_int = (
        isinstance(actor_admin_id, int)
        and not isinstance(actor_admin_id, bool)
        and actor_admin_id > 0
    )
    if not is_positive_int:
        raise PermissionDenied("Недостаточно прав: catalog.manage")
    user = get_user_model().objects.filter(pk=actor_admin_id).first()
    if user is None:
        raise PermissionDenied("Недостаточно прав: catalog.manage")
    require_permission(user, "catalog.manage")
    return actor_admin_id


def _clean_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValidationError({"payload": "Ожидается объект с полями сервера."})
    unknown = set(payload) - _CREATE_FIELDS
    if unknown:
        raise ValidationError({"payload": "Содержит недопустимые поля."})
    data: dict[str, Any] = {}
    for field in _CREATE_FIELDS:
        if field in payload:
            value = payload[field]
            if not isinstance(value, str):
                raise ValidationError({field: "Ожидается строка."})
            data[field] = value.strip()
    return data


def _clean_mod_version(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError({"mods.list": "Версия мода должна быть строкой или None."})
    normalized = value.strip()
    return normalized or None


def _clean_mods_patch(value: object) -> list[dict[str, Any]]:
    """Нормализовать список операций над модами в ``[{change_type, name, version}]``."""
    if not isinstance(value, (list, tuple)):
        raise ValidationError({"mods.list": "Ожидается список изменений модов."})
    if not value:
        raise ValidationError({"mods.list": "Список изменений модов пуст."})
    ops: list[dict[str, Any]] = []
    for op in value:
        if not isinstance(op, Mapping):
            raise ValidationError({"mods.list": "Каждое изменение мода — объект."})
        change = op.get("change_type")
        if change not in _MOD_CHANGE_TYPES:
            raise ValidationError({"mods.list": "Недопустимый тип изменения мода."})
        if change == "add":
            after = op.get("after")
            if not isinstance(after, Mapping) or "name" not in after:
                raise ValidationError({"mods.list": "add требует after с name."})
            ops.append(
                {
                    "change_type": "add",
                    "name": normalize_mod_name(after["name"]),
                    "version": _clean_mod_version(after.get("version")),
                }
            )
        elif change == "remove":
            before = op.get("before")
            if not isinstance(before, Mapping) or "name" not in before:
                raise ValidationError({"mods.list": "remove требует before с name."})
            ops.append(
                {
                    "change_type": "remove",
                    "name": normalize_mod_name(before["name"]),
                }
            )
        else:  # replace
            before = op.get("before")
            after = op.get("after")
            if (
                not isinstance(before, Mapping)
                or not isinstance(after, Mapping)
                or "name" not in after
            ):
                raise ValidationError({"mods.list": "replace требует before и after с name."})
            ops.append(
                {
                    "change_type": "replace",
                    "name": normalize_mod_name(after["name"]),
                    "version": _clean_mod_version(after.get("version")),
                }
            )
    return ops


def _apply_mods(server: Server, ops: list[dict[str, Any]]) -> None:
    """Применить операции над модами сервера (add/remove/replace) в БД."""
    for op in ops:
        change = op["change_type"]
        name = op["name"]
        if change == "remove":
            ServerMod.objects.filter(server=server, mod__canonical_name=name).delete()
            continue
        mod, _ = Mod.objects.get_or_create(canonical_name=name)
        ServerMod.objects.update_or_create(
            server=server,
            mod=mod,
            defaults={"mod_version": op.get("version")},
        )


def _wipe_datetime(value: object, field: str) -> datetime:
    """Преобразовать значение даты вайпа в timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, datetime.min.time())
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise ValidationError({field: "Дата вайпа не может быть пустой."})
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValidationError({field: "Некорректная дата вайпа."}) from exc
    else:
        raise ValidationError({field: "Некорректная дата вайпа."})
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _clean_wipe_patch(value: object) -> dict[str, Any]:
    """Нормализовать одно изменение вайпа в ``{change_type, value?}``."""
    if not isinstance(value, Mapping):
        raise ValidationError({"wipe": "Изменение вайпа должно быть объектом."})
    change = value.get("change_type")
    if change not in _WIPE_CHANGE_TYPES:
        raise ValidationError({"wipe": "Недопустимый тип изменения вайпа."})
    if change == "remove":
        return {"change_type": change}
    after = value.get("after")
    if change == "add" and after is None:
        raise ValidationError({"wipe": "add требует after (дата)."})
    if change == "replace" and (after is None or value.get("before") is None):
        raise ValidationError({"wipe": "replace требует before и after."})
    return {"change_type": change, "value": _wipe_datetime(after, "wipe")}


def _apply_wipes(server: Server, wipe_ops: Mapping[str, dict[str, Any]]) -> None:
    """Применить операции над событиями вайпов (add/replace/remove) в БД."""
    for path, op in wipe_ops.items():
        change = op["change_type"]
        if path == "wipe.last":
            status = WipeEvent.Status.OCCURRED
            date_field = "occurred_at"
            target_qs = WipeEvent.objects.filter(
                server=server,
                status=WipeEvent.Status.OCCURRED,
            ).order_by("-occurred_at", "-pk")
        else:  # wipe.next
            status = WipeEvent.Status.ANNOUNCED
            date_field = "announced_for"
            target_qs = WipeEvent.objects.filter(
                server=server,
                status=WipeEvent.Status.ANNOUNCED,
            ).order_by("announced_for", "pk")
        if change == "remove":
            target = target_qs.first()
            if target is None:
                raise ValidationError({path: "Нет события вайпа для удаления."})
            target.delete()
            continue
        new_date = op["value"]
        if change == "add":
            WipeEvent.objects.create(
                server=server,
                status=status,
                **{date_field: new_date},
            )
        else:  # replace
            target = target_qs.first()
            if target is None:
                raise ValidationError({path: "Нет события вайпа для замены."})
            setattr(target, date_field, new_date)
            target.save()


def _clean_gameplay_patch(key: str, value: object) -> dict[str, Any]:
    """Нормализовать одно изменение игровой особенности в ``{change_type, key, value?}``."""
    feature_key = key[len(_GAMEPLAY_PREFIX):]
    try:
        normalized_key = normalize_feature_key(feature_key)
    except ValidationError as exc:
        raise ValidationError({key: "Некорректный ключ особенности."}) from exc
    if not isinstance(value, Mapping):
        raise ValidationError({key: "Изменение особенности должно быть объектом."})
    change = value.get("change_type")
    if change not in _GAMEPLAY_CHANGE_TYPES:
        raise ValidationError({key: "Недопустимый тип изменения особенности."})
    if change == "remove":
        return {"change_type": change, "key": normalized_key}
    after = value.get("after")
    if change == "add" and after is None:
        raise ValidationError({key: "add требует after (значение)."})
    if change == "replace" and (after is None or value.get("before") is None):
        raise ValidationError({key: "replace требует before и after."})
    if not isinstance(after, str) or not after.strip():
        raise ValidationError({key: "Значение особенности должно быть непустой строкой."})
    return {"change_type": change, "key": normalized_key, "value": after.strip()}


def _apply_gameplay(server: Server, gameplay_ops: Mapping[str, dict[str, Any]]) -> None:
    """Применить операции над игровыми особенностями (add/replace/remove) в БД."""
    for op in gameplay_ops.values():
        change = op["change_type"]
        key = op["key"]
        if change == "remove":
            GameFeature.objects.filter(server=server, key=key).delete()
            continue
        GameFeature.objects.update_or_create(
            server=server,
            key=key,
            defaults={"value": op["value"]},
        )


def _summary_for(server: Server) -> ServerSummary:
    loaders = list(
        Modpack.objects.filter(server_id=server.pk)
        .values_list("loader", flat=True)
        .distinct()
        .order_by("loader")[:2]
    )
    last_wipe = (
        WipeEvent.objects.filter(
            server_id=server.pk,
            status=WipeEvent.Status.OCCURRED,
        )
        .order_by("-occurred_at", "-pk")
        .values_list("occurred_at", flat=True)
        .first()
    )
    website_url = (
        ServerLink.objects.filter(
            server_id=server.pk,
            link_type=ServerLink.LinkType.WEBSITE,
            is_official=True,
        )
        .order_by("pk")
        .values_list("url", flat=True)
        .first()
    )
    return ServerSummary(
        id=server.pk,
        slug=server.slug,
        name=server.name,
        edition=server.edition,
        minecraft_version=server.minecraft_version.strip() or None,
        loader=loaders[0] if len(loaders) == 1 else None,
        status_display_fields=None,
        last_wipe=last_wipe,
        website_url=website_url,
    )


def _require_positive_int(value: object, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValidationError({field: "Ожидается положительное целое число."})
    return value


def create_server(
    actor_admin_id: int,
    payload: Mapping[str, Any],
    *,
    request_id: str | None = None,
) -> ServerSummary:
    """Создать сервер от имени активного admin и записать событие аудита."""
    actor_id = _require_admin(actor_admin_id)
    data = _clean_payload(payload)
    audit_request_id = request_id or f"catalog.create_server:{uuid4().hex}"

    with transaction.atomic():
        server = Server(**data)
        server.full_clean()
        try:
            server.save()
        except IntegrityError as exc:
            raise ValidationError({"slug": "Сервер с таким slug уже существует."}) from exc

        AuditRecorder.record_event(
            actor_id,
            "server.created.v1",
            "server",
            str(server.pk),
            audit_request_id,
            None,
            None,
            {
                "slug": server.slug,
                "name": server.name,
                "edition": server.edition,
                "visibility": server.visibility,
            },
        )

    return _summary_for(server)


def update_server(
    actor_admin_id: int,
    server_id: int,
    expected_version: int,
    patch: Mapping[str, Any],
    *,
    request_id: str | None = None,
) -> UpdatedServer:
    """Обновить сервер с optimistic lock и записать событие аудита."""
    actor_id = _require_admin(actor_admin_id)
    server_pk = _require_positive_int(server_id, "server_id")
    expected = _require_positive_int(expected_version, "expected_version")
    data = _clean_payload(patch)
    if not data:
        raise ValidationError({"patch": "Нужно изменить хотя бы одно поле."})
    audit_request_id = request_id or f"catalog.update_server:{uuid4().hex}"

    with transaction.atomic():
        server = Server.objects.filter(pk=server_pk).first()
        if server is None:
            raise NotFound("Сервер не найден.")
        if server.version != expected:
            raise Conflict(expected_version=expected, current_version=server.version)

        for field, value in data.items():
            setattr(server, field, value)
        server.full_clean()
        try:
            updated_rows = Server.objects.filter(
                pk=server.pk,
                version=expected,
            ).update(
                **data,
                version=F("version") + 1,
                updated_at=timezone.now(),
            )
        except IntegrityError as exc:
            raise ValidationError({"slug": "Сервер с таким slug уже существует."}) from exc
        if updated_rows != 1:
            current_version = (
                Server.objects.filter(pk=server.pk)
                .values_list("version", flat=True)
                .first()
            )
            if current_version is None:
                raise NotFound("Сервер не найден.")
            raise Conflict(expected_version=expected, current_version=current_version)

        server.version = expected + 1
        AuditRecorder.record_event(
            actor_id,
            "server.updated.v1",
            "server",
            str(server.pk),
            audit_request_id,
            None,
            None,
            {
                "changed_fields": sorted(data),
                "slug": server.slug,
                "name": server.name,
                "edition": server.edition,
                "visibility": server.visibility,
                "version": server.version,
            },
        )

    return UpdatedServer(server=_summary_for(server), version=server.version)


def archive_server(
    actor_admin_id: int,
    server_id: int,
    expected_version: int,
    *,
    request_id: str | None = None,
) -> UpdatedServer:
    """Мягко архивировать сервер с optimistic lock и событием аудита."""
    actor_id = _require_admin(actor_admin_id)
    server_pk = _require_positive_int(server_id, "server_id")
    expected = _require_positive_int(expected_version, "expected_version")
    audit_request_id = request_id or f"catalog.archive_server:{uuid4().hex}"

    with transaction.atomic():
        server = Server.objects.filter(pk=server_pk).first()
        if server is None:
            raise NotFound("Сервер не найден.")
        if server.version != expected:
            raise Conflict(expected_version=expected, current_version=server.version)

        server.visibility = Server.Visibility.ARCHIVED
        updated_rows = Server.objects.filter(
            pk=server.pk,
            version=expected,
        ).update(
            visibility=Server.Visibility.ARCHIVED,
            version=F("version") + 1,
            updated_at=timezone.now(),
        )
        if updated_rows != 1:
            current_version = (
                Server.objects.filter(pk=server.pk)
                .values_list("version", flat=True)
                .first()
            )
            if current_version is None:
                raise NotFound("Сервер не найден.")
            raise Conflict(expected_version=expected, current_version=current_version)

        server.version = expected + 1
        AuditRecorder.record_event(
            actor_id,
            "server.archived.v1",
            "server",
            str(server.pk),
            audit_request_id,
            None,
            None,
            {
                "slug": server.slug,
                "name": server.name,
                "edition": server.edition,
                "visibility": Server.Visibility.ARCHIVED,
                "version": server.version,
            },
        )

    return UpdatedServer(server=_summary_for(server), version=server.version)


def apply_approved_patch(
    context: ApprovedPatchContext,
    server_id: int,
    expected_version: int,
    patch: Mapping[str, Any],
    proposal_id: int,
) -> UpdatedServer:
    """Применить только одобренные модерацией поля с optimistic lock."""
    if not isinstance(context, ApprovedPatchContext):
        raise PermissionDenied("Нет подтверждённого контекста модерации.")
    context_proposal_id = _require_positive_int(context.proposal_id, "proposal_id")
    context_reviewer_id = _require_positive_int(context.reviewer_id, "reviewer_id")
    target_proposal_id = _require_positive_int(proposal_id, "proposal_id")
    if context_proposal_id != target_proposal_id:
        raise PermissionDenied("Контекст модерации относится к другому предложению.")
    server_pk = _require_positive_int(server_id, "server_id")
    expected = _require_positive_int(expected_version, "expected_version")
    if not isinstance(patch, Mapping) or not patch:
        raise ValidationError({"patch": "Нужно изменить хотя бы одно поле."})

    scalar_patch: dict[str, Any] = {}
    mods_path: str | None = None
    mods_ops: list[dict[str, Any]] | None = None
    wipe_ops: dict[str, dict[str, Any]] = {}
    gameplay_ops: dict[str, dict[str, Any]] = {}
    for key, value in patch.items():
        if key in _MOD_LIST_PATHS:
            mods_path = key
            mods_ops = _clean_mods_patch(value)
        elif key in _WIPE_PATHS:
            wipe_ops[key] = _clean_wipe_patch(value)
        elif key.startswith(_GAMEPLAY_PREFIX):
            gameplay_ops[key] = _clean_gameplay_patch(key, value)
        else:
            scalar_patch[key] = value
    data = _clean_payload(scalar_patch)
    if not data and mods_ops is None and not wipe_ops and not gameplay_ops:
        raise ValidationError({"patch": "Нужно изменить хотя бы одно поле."})
    allowed_paths = frozenset(
        path for path in context.accepted_paths if isinstance(path, str)
    )
    applied_paths = (
        set(data)
        | ({mods_path} if mods_path is not None else set())
        | set(wipe_ops)
        | set(gameplay_ops)
    )
    if not applied_paths.issubset(allowed_paths):
        raise PermissionDenied("Патч содержит поля, не одобренные модерацией.")
    changed_fields = (
        sorted(data)
        + ([mods_path] if mods_path is not None else [])
        + sorted(wipe_ops)
        + sorted(gameplay_ops)
    )
    audit_request_id = (
        f"catalog.apply_approved_patch:{target_proposal_id}:"
        f"{context.decision_id or uuid4().hex}"
    )

    with transaction.atomic():
        server = Server.objects.filter(pk=server_pk).first()
        if server is None:
            raise NotFound("Сервер не найден.")
        if server.version != expected:
            raise Conflict(expected_version=expected, current_version=server.version)

        for field, value in data.items():
            setattr(server, field, value)
        if mods_ops:
            _apply_mods(server, mods_ops)
        if wipe_ops:
            _apply_wipes(server, wipe_ops)
        if gameplay_ops:
            _apply_gameplay(server, gameplay_ops)
        server.full_clean()
        update_kwargs: dict[str, Any] = dict(data)
        update_kwargs.update(version=F("version") + 1, updated_at=timezone.now())
        try:
            updated_rows = Server.objects.filter(
                pk=server.pk,
                version=expected,
            ).update(**update_kwargs)
        except IntegrityError as exc:
            raise ValidationError({"slug": "Сервер с таким slug уже существует."}) from exc
        if updated_rows != 1:
            current_version = (
                Server.objects.filter(pk=server.pk)
                .values_list("version", flat=True)
                .first()
            )
            if current_version is None:
                raise NotFound("Сервер не найден.")
            raise Conflict(expected_version=expected, current_version=current_version)

        server.version = expected + 1
        AuditRecorder.record_event(
            context_reviewer_id,
            "server.updated.v1",
            "server",
            str(server.pk),
            audit_request_id,
            None,
            None,
            {
                "changed_fields": changed_fields,
                "slug": server.slug,
                "name": server.name,
                "edition": server.edition,
                "visibility": server.visibility,
                "version": server.version,
                "proposal_id": target_proposal_id,
                "decision_id": context.decision_id,
            },
        )

    return UpdatedServer(server=_summary_for(server), version=server.version)


class ServerEditor:
    """Публичный сервис ``catalog.ServerEditor.v1``."""

    version = CONTRACT_VERSION
    create_server = staticmethod(create_server)
    update_server = staticmethod(update_server)
    archive_server = staticmethod(archive_server)
    apply_approved_patch = staticmethod(apply_approved_patch)
