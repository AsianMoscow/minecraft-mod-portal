"""Публичный читающий контракт ``monitoring.StatusReader.v1``."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.db.models import OuterRef, Subquery

from apps.catalog.models import Server
from apps.monitoring.java import StatusSnapshot
from apps.monitoring.models import StatusSample

CONTRACT_VERSION = "v1"

GRANULARITY_STEPS: dict[str, timedelta] = {
    "5m": timedelta(minutes=5),
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
}


@dataclass(frozen=True, slots=True)
class StatusPoint:
    """Точка истории онлайна.

    Поля игроков могут быть ``None``: отсутствие данных не превращается в
    ноль. ``checked_at`` всегда в UTC.
    """

    checked_at: datetime
    players_online: int | None
    players_max: int | None


def _published_samples(server_id: int):
    return StatusSample.objects.filter(
        endpoint__server_id=server_id,
        endpoint__server__visibility=Server.Visibility.PUBLISHED,
    )


def _require_aware(value: datetime, field_name: str) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError(f"Ожидается datetime в {field_name}.")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} должен быть timezone-aware.")
    return value.astimezone(UTC)


def latest(server_id: int) -> StatusSnapshot | None:
    """Вернуть последний сохранённый статус опубликованного сервера.

    Учитываются все endpoint сервера: после смены endpoint история и
    последний статус сервера не теряются. Если замеров нет или сервер не
    опубликован, возвращается ``None``.
    """
    sample = (
        _published_samples(server_id)
        .order_by("-checked_at", "-pk")
        .first()
    )
    if sample is None:
        return None
    return StatusSnapshot(
        server_id=server_id,
        checked_at=sample.checked_at.astimezone(UTC),
        availability=sample.availability,
        players_online=sample.players_online,
        players_max=sample.players_max,
        latency_ms=sample.latency_ms,
        error_code=sample.error_code,
    )


def _bucket_start(moment: datetime, step: timedelta) -> datetime:
    utc = moment.astimezone(UTC)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    seconds = int((utc - epoch).total_seconds())
    width = int(step.total_seconds())
    return epoch + timedelta(seconds=(seconds // width) * width)


def series(
    server_id: int,
    from_utc: datetime,
    to_utc: datetime,
    granularity: str,
) -> tuple[StatusPoint, ...]:
    """Вернуть историю сервера за полуинтервал ``[from_utc, to_utc)``.

    ``granularity`` задаёт ширину UTC-корзины: ``5m``, ``1h`` или ``6h``.
    Downsampling выбирает последний реальный замер в каждой корзине, а не
    усредняет и не достраивает пропуски: отсутствующие данные остаются
    отсутствующими. Точки идут по возрастанию времени.
    """
    start = _require_aware(from_utc, "from_utc")
    end = _require_aware(to_utc, "to_utc")
    if start >= end:
        raise ValueError("Начало интервала должно быть раньше конца.")
    try:
        step = GRANULARITY_STEPS[granularity]
    except KeyError as exc:
        raise ValueError("Неизвестная гранулярность.") from exc

    samples = (
        _published_samples(server_id)
        .filter(checked_at__gte=start, checked_at__lt=end)
        .order_by("checked_at", "pk")
    )
    buckets: dict[datetime, StatusPoint] = {}
    for sample in samples.iterator():
        checked_at = sample.checked_at.astimezone(UTC)
        bucket = _bucket_start(checked_at, step)
        buckets[bucket] = StatusPoint(
            checked_at=checked_at,
            players_online=sample.players_online,
            players_max=sample.players_max,
        )
    return tuple(buckets[key] for key in sorted(buckets))


STALE_AFTER = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class StatusOverview:
    """Сводка статусов опубликованных серверов без живых опросов."""

    total: int
    online: int
    offline: int
    error: int
    unknown: int
    stale: int


def overview(now: datetime | None = None) -> StatusOverview:
    """Посчитать статусы по последним сохранённым замерам одним запросом."""
    if now is None:
        now = datetime.now(UTC)
    else:
        _require_aware(now, "now")
    latest = StatusSample.objects.filter(endpoint__server=OuterRef("pk")).order_by(
        "-checked_at", "-pk"
    )
    rows = (
        Server.objects.filter(visibility=Server.Visibility.PUBLISHED)
        .annotate(
            latest_availability=Subquery(latest.values("availability")[:1]),
            latest_checked_at=Subquery(latest.values("checked_at")[:1]),
        )
        .values_list("latest_availability", "latest_checked_at")
    )
    total = online = offline = error = unknown = stale = 0
    stale_before = now - STALE_AFTER
    for availability, checked_at in rows:
        total += 1
        if availability == "online":
            online += 1
        elif availability == "offline":
            offline += 1
        elif availability == "error":
            error += 1
        else:
            unknown += 1
        if checked_at is not None and checked_at < stale_before:
            stale += 1
    return StatusOverview(
        total=total,
        online=online,
        offline=offline,
        error=error,
        unknown=unknown,
        stale=stale,
    )
