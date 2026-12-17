"""Публичный читающий контракт журнала ``audit.AuditReader.v1``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime

from django.core.exceptions import ValidationError
from django.db.models import QuerySet

from apps.audit.models import AuditEvent

CONTRACT_VERSION = "v1"
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


class NotFound(LookupError):
    """Событие журнала не найдено."""


@dataclass(frozen=True, slots=True)
class AuditFilters:
    actor_id: int | None = None
    verb: str | None = None
    target_type: str | None = None
    target_id: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None


@dataclass(frozen=True, slots=True)
class AuditEventInfo:
    id: int
    actor_type: str
    actor_id: int | None
    verb: str
    target_type: str
    target_id: str
    request_id: str | None
    job_id: str | None
    before_hash: str | None
    after_hash: str | None
    metadata: dict[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AuditPage:
    items: tuple[AuditEventInfo, ...]
    page: int
    page_size: int
    total: int
    total_pages: int
    has_previous: bool
    has_next: bool


def _positive_int(value: object, field: str, *, maximum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValidationError({field: "Ожидается положительное целое число."})
    if maximum is not None and value > maximum:
        raise ValidationError({field: f"Допустимое значение до {maximum}."})
    return value


def _optional_text(value: object, field: str, max_length: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError({field: "Ожидается строка."})
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValidationError({field: f"Слишком длинное значение (до {max_length})."})
    return cleaned


def _parse_datetime(value: object, field: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day, tzinfo=UTC)
    elif isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            if len(raw) == 10:
                value_date = date.fromisoformat(raw)
                parsed = datetime(value_date.year, value_date.month, value_date.day, tzinfo=UTC)
            else:
                parsed = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise ValidationError({field: "Ожидается дата в формате ISO."}) from exc
    else:
        raise ValidationError({field: "Ожидается дата в формате ISO."})
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _to_info(event: AuditEvent) -> AuditEventInfo:
    return AuditEventInfo(
        id=event.pk,
        actor_type=event.actor_type,
        actor_id=event.actor_id,
        verb=event.verb,
        target_type=event.target_type,
        target_id=event.target_id,
        request_id=event.request_id,
        job_id=event.job_id,
        before_hash=event.before_hash,
        after_hash=event.after_hash,
        metadata=event.metadata_redacted,
        created_at=event.created_at,
    )


def _filtered_queryset(filters: AuditFilters) -> QuerySet[AuditEvent]:
    if not isinstance(filters, AuditFilters):
        raise ValidationError({"filters": "Ожидается AuditFilters."})
    queryset = AuditEvent.objects.all()
    if filters.actor_id is not None:
        actor_id = _positive_int(filters.actor_id, "actor_id")
        queryset = queryset.filter(actor_id=actor_id)
    verb = _optional_text(filters.verb, "verb", 100)
    if verb is not None:
        queryset = queryset.filter(verb=verb)
    target_type = _optional_text(filters.target_type, "target_type", 64)
    if target_type is not None:
        queryset = queryset.filter(target_type=target_type)
    target_id = _optional_text(filters.target_id, "target_id", 128)
    if target_id is not None:
        queryset = queryset.filter(target_id=target_id)
    date_from = _parse_datetime(filters.date_from, "date_from")
    date_to = _parse_datetime(filters.date_to, "date_to")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ValidationError({"date_to": "Начало периода позже окончания."})
    if date_from is not None:
        queryset = queryset.filter(created_at__gte=date_from)
    if date_to is not None:
        queryset = queryset.filter(created_at__lte=date_to)
    return queryset


def query_events(
    filters: AuditFilters | None = None,
    page: int = 1,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> AuditPage:
    """Вернуть страницу событий аудита с фильтрами (только admin-UI)."""
    if filters is None:
        filters = AuditFilters()
    page = _positive_int(page, "page")
    page_size = _positive_int(page_size, "page_size", maximum=MAX_PAGE_SIZE)
    queryset = _filtered_queryset(filters)
    total = queryset.count()
    total_pages = (total + page_size - 1) // page_size if total else 0
    offset = (page - 1) * page_size
    events = list(queryset.order_by("-created_at", "-pk")[offset : offset + page_size])
    return AuditPage(
        items=tuple(_to_info(event) for event in events),
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        has_previous=page > 1 and total_pages > 0,
        has_next=page < total_pages,
    )


def get_event(event_id: int) -> AuditEventInfo:
    """Вернуть событие аудита по ID или поднять ``NotFound``."""
    event_id = _positive_int(event_id, "event_id")
    event = AuditEvent.objects.filter(pk=event_id).first()
    if event is None:
        raise NotFound("Событие журнала не найдено.")
    return _to_info(event)


class AuditReader:
    """Пространство имён контракта ``audit.AuditReader.v1``."""

    version = CONTRACT_VERSION
    query_events = staticmethod(query_events)
    get_event = staticmethod(get_event)
