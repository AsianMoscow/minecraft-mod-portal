"""Read-only сводка запусков веб-паука для административной панели."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.db.models import Count, Max, Q

from apps.crawler.models import CrawlRun


@dataclass(frozen=True, slots=True)
class CrawlSummary:
    total_runs: int
    queued: int
    running: int
    errors_24h: int
    last_run_at: datetime | None


def crawl_summary(now: datetime | None = None) -> CrawlSummary:
    """Вернуть агрегаты запусков; ошибки считаются по завершению за 24 часа."""
    if now is None:
        now = datetime.now(UTC)
    elif now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now должен быть timezone-aware")
    since = now - timedelta(hours=24)
    aggregate = CrawlRun.objects.aggregate(
        total_runs=Count("pk"),
        queued=Count("pk", filter=Q(outcome=CrawlRun.Outcome.QUEUED)),
        running=Count("pk", filter=Q(outcome=CrawlRun.Outcome.RUNNING)),
        errors_24h=Count(
            "pk",
            filter=Q(outcome__in=[CrawlRun.Outcome.FAILED, CrawlRun.Outcome.BLOCKED])
            & Q(completed_at__gte=since),
        ),
        last_run_at=Max("started_at"),
    )
    return CrawlSummary(**aggregate)
