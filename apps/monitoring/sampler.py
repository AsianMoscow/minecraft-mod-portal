"""Idempotent проверка endpoint и запись одного StatusSample на окно."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.catalog.reader import get_published_endpoint
from apps.monitoring.bedrock import ping_bedrock
from apps.monitoring.java import StatusSnapshot, ping_java
from apps.monitoring.models import PollBackoff, StatusSample

CHECK_INTERVAL_MINUTES = 5


def window_start_for(moment: datetime) -> datetime:
    """Вернуть начало 5-минутного UTC-окна для момента времени."""
    if not isinstance(moment, datetime) or timezone.is_naive(moment):
        raise ValueError("Ожидается timezone-aware datetime.")
    utc = moment.astimezone(UTC)
    minute = (utc.minute // CHECK_INTERVAL_MINUTES) * CHECK_INTERVAL_MINUTES
    return utc.replace(minute=minute, second=0, microsecond=0)


def backoff_retry_at(consecutive_failures: int, now: datetime) -> datetime:
    """Вернуть время следующей попытки по экспоненциальному backoff.

    ``now + min(base * 2**(failures-1), max)``; при нуле ошибок возвращает
    ``now``. Границы берутся из настроек ``MONITORING_BACKOFF_BASE_SECONDS``
    и ``MONITORING_BACKOFF_MAX_SECONDS``.
    """
    if consecutive_failures <= 0:
        return now
    base = settings.MONITORING_BACKOFF_BASE_SECONDS
    cap = settings.MONITORING_BACKOFF_MAX_SECONDS
    seconds = min(base * (2 ** (consecutive_failures - 1)), cap)
    return now + timedelta(seconds=seconds)


def snapshot_from_sample(sample: StatusSample, *, server_id: int) -> StatusSnapshot:
    """Преобразовать сохранённый sample в публичный DTO."""
    return StatusSnapshot(
        server_id=server_id,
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
    endpoint = get_published_endpoint(endpoint_id)
    if endpoint is None:
        return None

    current = now if now is not None else timezone.now()
    window_start = window_start_for(current)
    existing = StatusSample.objects.filter(
        endpoint_id=endpoint.id, window_start=window_start
    ).first()
    if existing is not None:
        return snapshot_from_sample(existing, server_id=endpoint.server_id)

    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"monitoring:sample:{endpoint.id}:{window_start.isoformat()}"],
            )

        existing = StatusSample.objects.filter(
            endpoint_id=endpoint.id, window_start=window_start
        ).first()
        if existing is not None:
            return snapshot_from_sample(existing, server_id=endpoint.server_id)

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
            endpoint_id=endpoint.id,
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
        _update_backoff(endpoint.id, snapshot.availability, current)
        return snapshot_from_sample(sample, server_id=endpoint.server_id)


def _update_backoff(
    endpoint_id: int, availability: str, now: datetime
) -> None:
    """Обновить состояние backoff по результату опроса.

    Успешный опрос сбрасывает накопленные ошибки; оффлайн или ошибка
    увеличивает счётчик и откладывает следующую попытку. Вызывается внутри
    advisory lock и транзакции ``check_endpoint``, поэтому гонки по одному
    endpoint исключены.
    """
    online = availability == StatusSample.Availability.ONLINE
    backoff = PollBackoff.objects.filter(endpoint_id=endpoint_id).first()
    if online:
        if backoff is not None:
            backoff.delete()
        return
    failures = (backoff.consecutive_failures if backoff is not None else 0) + 1
    PollBackoff.objects.update_or_create(
        endpoint_id=endpoint_id,
        defaults={
            "consecutive_failures": failures,
            "retry_at": backoff_retry_at(failures, now),
        },
    )
