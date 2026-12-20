"""Сервис записи журнала аудита ``audit.AuditRecorder.v1``.

Сервис не импортирует бизнес-модели: актор и цель передаются нейтральными
идентификаторами. Перед сохранением метаданные рекурсивно очищаются от
значений под чувствительными ключами (пароли, токены, cookies и т.п.).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import NewType

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.audit.models import AuditEvent

CONTRACT_VERSION = "v1"
REDACTED = "[REDACTED]"

EventId = NewType("EventId", int)

_SYSTEM_ACTOR = AuditEvent.ActorType.SYSTEM
_USER_ACTOR = AuditEvent.ActorType.USER

_SENSITIVE_KEY_MARKERS = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "apikey",
    "accesskey",
    "privatekey",
    "authorization",
    "cookie",
    "session",
    "credential",
    "csrf",
)


def _is_sensitive_key(key: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(marker in normalized for marker in _SENSITIVE_KEY_MARKERS)


def _redact(value):
    if isinstance(value, Mapping):
        redacted = {}
        for key, item in value.items():
            if isinstance(key, str) and _is_sensitive_key(key):
                redacted[key] = REDACTED
            else:
                redacted[key] = _redact(item)
        return redacted
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    return value


def _parse_actor(actor_id_or_system) -> tuple[str, int | None]:
    if isinstance(actor_id_or_system, bool):
        raise ValidationError({"actor_id_or_system": "Недопустимый идентификатор актора."})
    if isinstance(actor_id_or_system, int):
        if actor_id_or_system <= 0:
            raise ValidationError({"actor_id_or_system": "Идентификатор актора должен быть > 0."})
        return _USER_ACTOR, actor_id_or_system
    if isinstance(actor_id_or_system, str) and actor_id_or_system.strip().lower() == _SYSTEM_ACTOR:
        return _SYSTEM_ACTOR, None
    raise ValidationError(
        {"actor_id_or_system": "Ожидается положительный ID пользователя или 'system'."}
    )


def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError({name: "Поле не может быть пустым."})


def _optional_text(name: str, value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError({name: "Ожидается строка или None."})
    normalized = value.strip()
    return normalized or None


def _idempotency_key(
    actor_type: str,
    actor_id: int | None,
    verb: str,
    target_type: str,
    target_id: str,
    request_id: str,
    job_id: str | None,
) -> str:
    payload = json.dumps(
        [actor_type, actor_id, verb, target_type, target_id, request_id, job_id],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def record_event(
    actor_id_or_system,
    verb: str,
    target_type: str,
    target_id: str,
    request_id: str,
    before_hash: str | None = None,
    after_hash: str | None = None,
    metadata_safe: Mapping[str, object] | None = None,
    *,
    job_id: str | None = None,
) -> EventId:
    """Записать неизменяемое событие аудита и вернуть его ``EventId``.

    Повтор вызова с теми же ключами request/job и той же операцией возвращает
    существующий ``EventId`` и не создаёт дубликат события.
    """
    actor_type, actor_id = _parse_actor(actor_id_or_system)
    _require_text("verb", verb)
    _require_text("target_type", target_type)
    _require_text("target_id", target_id)
    _require_text("request_id", request_id)
    job_id = _optional_text("job_id", job_id)
    verb = verb.strip()
    target_type = target_type.strip()
    target_id = target_id.strip()
    request_id = request_id.strip()

    if metadata_safe is None:
        metadata = {}
    elif isinstance(metadata_safe, Mapping):
        metadata = _redact(dict(metadata_safe))
    else:
        raise ValidationError({"metadata_safe": "Ожидается JSON-объект."})

    key = _idempotency_key(
        actor_type,
        actor_id,
        verb,
        target_type,
        target_id,
        request_id,
        job_id,
    )
    existing_id = (
        AuditEvent.objects.filter(idempotency_key=key).values_list("pk", flat=True).first()
    )
    if existing_id is not None:
        return EventId(existing_id)
    try:
        with transaction.atomic():
            event = AuditEvent.objects.create(
                actor_type=actor_type,
                actor_id=actor_id,
                verb=verb,
                target_type=target_type,
                target_id=target_id,
                request_id=request_id,
                job_id=job_id,
                idempotency_key=key,
                before_hash=before_hash,
                after_hash=after_hash,
                metadata_redacted=metadata,
            )
    except (IntegrityError, ValidationError):
        existing_id = (
            AuditEvent.objects.filter(idempotency_key=key).values_list("pk", flat=True).first()
        )
        if existing_id is not None:
            return EventId(existing_id)
        raise
    return EventId(event.pk)


class AuditRecorder:
    """Публичный сервис ``audit.AuditRecorder.v1``."""

    version = CONTRACT_VERSION
    record_event = staticmethod(record_event)
