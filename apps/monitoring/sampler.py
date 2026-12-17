"""Idempotent проверка endpoint и запись одного StatusSample на окно."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from django.db import connection, transaction
from django.utils import timezone

from apps.catalog.models import Endpoint
from apps.monitoring.bedrock import ping_bedrock
from apps.monitoring.java import StatusSnapshot, ping_java
from apps.monitoring.models import StatusSample

CHECK_INTERVAL_MINUTES = 5


def window_start_for(moment: datetime) -> datetime:
    """Вернуть начало 5-минутного UTC-окна для момента времени."""
    if not isinstance(moment, datetime) or timezone.is_naive(moment):
        raise ValueError("Ожидается timezone-aware datetime.")
    utc = moment.astimezone(UTC)
    minute = (utc.minute // CHECK_INTERVAL_MINUTES) * CHECK_INTERVAL_MINUTES
    return utc.replace(minute=minute, second=0, microsecond=0)


def snapshot_from_sample(sample: StatusSample) -> StatusSnapshot:
    """Преобразовать сохранённый sample в публичный DTO."""
    return StatusSnapshot(
        server_id=sample.endpoint.server_id,
        checked_at=sample.checked_at.astimezone(UTC),
        availability=sample.availability,
        players_online=sample.players_online,
        players_max=sample.players_max,
        latency_ms=sample.latency_ms,
        error_code=sample.error_code,
    )


def check_endpoint(
    endpoint_id: int,
    *,
    now: datetime | None = None,
    ping_java_func: Callable[..., StatusSnapshot] | None = None,
    ping_bedrock_func: Callable[..., StatusSnapshot] | None = None,
) -> StatusSnapshot | None:
    """Проверить endpoint не более одного раза за 5-минутное окно.

    Повторный вызов в том же окне возвращает существующий sample и не
    выполняет сетевой запрос. Конкурентные вызовы из разных процессов Celery
    сериализуются advisory lock PostgreSQL по ключу ``(endpoint, window_start)``:
    локальный кэш ``LocMemCache`` синхронизируется только в пределах процесса,
    поэтому для исключения повторного сетевого опроса блокировка берётся на
    уровне базы данных. Уникальный индекс по ``(endpoint, window_start)``
    дополнительно защищает от дублей. Удалённый endpoint даёт ``None``.
    """
    endpoint = (
        Endpoint.objects.select_related("server").filter(pk=endpoint_id).first()
    )
    if endpoint is None:
        return None

    current = now if now is not None else timezone.now()
    window_start = window_start_for(current)
    existing = StatusSample.objects.filter(
        endpoint=endpoint, window_start=window_start
    ).first()
    if existing is not None:
        return snapshot_from_sample(existing)

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"monitoring:sample:{endpoint.pk}:{window_start.isoformat()}"],
            )

        existing = StatusSample.objects.filter(
            endpoint=endpoint, window_start=window_start
        ).first()
        if existing is not None:
            return snapshot_from_sample(existing)

        java_func = ping_java_func if ping_java_func is not None else ping_java
        bedrock_func = ping_bedrock_func if ping_bedrock_func is not None else ping_bedrock
        ping = java_func if endpoint.edition == "java" else bedrock_func
        snapshot = ping(
            endpoint.server_id,
            endpoint.hostname,
            endpoint.port,
            now=lambda: current,
        )

        sample, _created = StatusSample.objects.get_or_create(
            endpoint=endpoint,
            window_start=window_start,
            defaults={
                "checked_at": snapshot.checked_at,
                "availability": snapshot.availability,
                "players_online": snapshot.players_online,
                "players_max": snapshot.players_max,
                "latency_ms": snapshot.latency_ms,
                "error_code": snapshot.error_code,
            },
        )
        return snapshot_from_sample(sample)
