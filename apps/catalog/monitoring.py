"""Адаптер карточки каталога к публичному ``monitoring.StatusReader.v1``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from django.utils import timezone

from apps.catalog import reader as catalog_reader
from apps.monitoring import reader as monitoring_reader

# Три пропущенных пятиминутных опроса подряд: последний статус показываем,
# но явно помечаем как устаревший, не выдавая его за актуальный.
STALE_AFTER = timedelta(minutes=15)

_SERIES_WINDOWS: tuple[tuple[str, timedelta, str], ...] = (
    ("series_24h", timedelta(hours=24), "5m"),
    ("series_7d", timedelta(days=7), "1h"),
    ("series_30d", timedelta(days=30), "6h"),
)


def _map_series(
    server_id: int,
    start: datetime,
    end: datetime,
    granularity: str,
) -> tuple[catalog_reader.StatusPoint, ...]:
    points = monitoring_reader.series(server_id, start, end, granularity)
    return tuple(
        catalog_reader.StatusPoint(
            checked_at=point.checked_at.astimezone(UTC),
            players_online=point.players_online,
            players_max=point.players_max,
        )
        for point in points
    )


def get_monitoring_info(
    server_id: int,
    *,
    now: datetime | None = None,
) -> catalog_reader.MonitoringInfo | None:
    """Вернуть актуальный статус и серии 24ч/7д/30д для карточки сервера.

    Данные читаются только через ``monitoring.StatusReader.v1``. Если замеров
    ещё нет, возвращается ``MonitoringInfo`` с ``status=None`` и пустыми
    сериями: UI покажет честное «нет данных», а не вымышленные нули.
    """
    current = now if now is not None else timezone.now()
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now должен быть timezone-aware.")
    current = current.astimezone(UTC)

    snapshot = monitoring_reader.latest(server_id)
    status = None
    if snapshot is not None:
        checked_at = snapshot.checked_at.astimezone(UTC)
        status = catalog_reader.StatusInfo(
            server_id=snapshot.server_id,
            checked_at=checked_at,
            availability=snapshot.availability,
            players_online=snapshot.players_online,
            players_max=snapshot.players_max,
            latency_ms=snapshot.latency_ms,
            error_code=snapshot.error_code,
            is_stale=current - checked_at > STALE_AFTER,
        )

    series: dict[str, tuple[catalog_reader.StatusPoint, ...]] = {}
    for attr, width, granularity in _SERIES_WINDOWS:
        series[attr] = _map_series(
            server_id,
            current - width,
            current,
            granularity,
        )

    return catalog_reader.MonitoringInfo(
        status=status,
        series_24h=series["series_24h"],
        series_7d=series["series_7d"],
        series_30d=series["series_30d"],
    )
