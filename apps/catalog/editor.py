"""Сервис редактирования каталога ``catalog.ServerEditor.v1``.

Создание сервера доступно только активному пользователю с ролью ``admin``.
Запись сервера и событие аудита выполняются в одной транзакции: ошибка аудита
откатывает создание.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from apps.accounts.permissions import require_permission
from apps.audit.recorder import AuditRecorder
from apps.catalog.models import Server
from apps.catalog.reader import ServerSummary

CONTRACT_VERSION = "v1"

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


def _summary_for(server: Server) -> ServerSummary:
    return ServerSummary(
        id=server.pk,
        slug=server.slug,
        name=server.name,
        edition=server.edition,
        minecraft_version=server.minecraft_version.strip() or None,
        loader=None,
        status_display_fields=None,
        last_wipe=None,
        website_url=None,
    )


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


class ServerEditor:
    """Публичный сервис ``catalog.ServerEditor.v1``."""

    version = CONTRACT_VERSION
    create_server = staticmethod(create_server)
