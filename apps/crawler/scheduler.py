"""Распределённое суточное расписание обхода источников."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from django.utils import timezone

from apps.crawler.models import MAX_SCHEDULE_SLOT, CrawlRun, CrawlSource
from apps.crawler.queue import enqueue_crawl

SLOT_COUNT = MAX_SCHEDULE_SLOT + 1
SLOT_MINUTES = 5
SLOT_SECONDS = SLOT_MINUTES * 60
SLOT_STRIDE = 89
JITTER_MAX_SECONDS = 240
JITTER_STRIDE = 37


def default_slot_for_source(source_id: int) -> int:
    """Стабильный слот 0..287 с равномерным разбросом по суткам.

    Множитель взаимно прост с 288, поэтому последовательные идентификаторы
    источников получают разные слоты по всей окружности суток, а не кучу в
    начале или конце дня.
    """
    return (int(source_id) * SLOT_STRIDE) % SLOT_COUNT


def jitter_for_source(source_id: int) -> int:
    """Стабильная добавка секунд внутри 5-минутного слота."""
    return (int(source_id) * JITTER_STRIDE) % JITTER_MAX_SECONDS


def _require_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Время расписания должно быть timezone-aware.")
    return value.astimezone(UTC)


def _occurrence(
    slot: int,
    after: datetime,
    *,
    jitter_seconds: int = 0,
    allow_equal: bool = False,
) -> datetime:
    if not (0 <= slot < SLOT_COUNT):
        raise ValueError("Некорректный слот расписания.")
    current = _require_aware_utc(after)
    day_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    candidate = day_start + timedelta(
        minutes=slot * SLOT_MINUTES,
        seconds=jitter_seconds % JITTER_MAX_SECONDS,
    )
    if allow_equal:
        if candidate < current:
            candidate += timedelta(days=1)
    elif candidate <= current:
        candidate += timedelta(days=1)
    return candidate


def next_run_for_source(
    source: CrawlSource,
    after: datetime,
    *,
    include_now: bool = False,
) -> datetime:
    """Следующий момент запуска источника после указанного времени."""
    slot = source.schedule_slot
    if slot is None:
        slot = default_slot_for_source(source.pk)
    return _occurrence(
        slot,
        after,
        jitter_seconds=jitter_for_source(source.pk),
        allow_equal=include_now,
    )


def _eligible_sources():
    return (
        CrawlSource.objects.filter(enabled=True, is_approved=True)
        .exclude(robots_state=CrawlSource.RobotsState.DISALLOWED)
        .order_by("pk")
    )


def schedule_due(
    now: datetime | None = None,
    *,
    enqueue: Callable[[int], object] | None = None,
) -> list[CrawlRun]:
    """Назначить стабильные слоты и поставить просроченные источники в очередь.

    Повторный вызов в том же слоте идемпотентен: после успешной постановки
    ``next_due_at`` переносится на следующий день, а очередь дополнительно
    дедуплицирует активные запуски источника. Выключенные, неодобренные и
    запрещённые robots.txt источники не планируются. Во время backoff источник
    пропускается до его окончания.
    """
    current = _require_aware_utc(now if now is not None else timezone.now())
    dispatched: list[CrawlRun] = []

    for source in _eligible_sources():
        if source.schedule_slot is None:
            slot = default_slot_for_source(source.pk)
            CrawlSource.objects.filter(pk=source.pk, schedule_slot__isnull=True).update(
                schedule_slot=slot
            )
            source.schedule_slot = slot

        if source.next_due_at is None:
            due = next_run_for_source(source, current, include_now=True)
            CrawlSource.objects.filter(pk=source.pk, next_due_at__isnull=True).update(
                next_due_at=due
            )
            source.next_due_at = due

        if source.backoff_until is not None and source.backoff_until > current:
            continue
        if source.next_due_at > current:
            continue

        run, _created = enqueue_crawl(source.pk, now=current, enqueue=enqueue)
        following = next_run_for_source(source, current, include_now=False)
        CrawlSource.objects.filter(pk=source.pk).update(next_due_at=following)
        dispatched.append(run)

    return dispatched
