"""Ручной запуск обхода администратором с ограничением частоты."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

from apps.accounts.permissions import require_permission
from apps.crawler.models import CrawlRun, CrawlSource
from apps.crawler.queue import SourceNotEligible, enqueue_crawl

DEFAULT_COOLDOWN_SECONDS = 600


class RateLimited(Exception):
    """Ручной запуск запрошен слишком часто."""

    def __init__(
        self,
        retry_after_seconds: int,
        *,
        latest_run: CrawlRun | None = None,
    ) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        self.latest_run = latest_run
        super().__init__("Ручной запуск запрошен слишком часто.")


def manual_refresh_cooldown() -> timedelta:
    seconds = int(
        getattr(settings, "CRAWLER_MANUAL_REFRESH_COOLDOWN_SECONDS", DEFAULT_COOLDOWN_SECONDS)
    )
    return timedelta(seconds=max(0, seconds))


def request_manual_crawl(
    actor,
    source_id: int,
    *,
    now: datetime | None = None,
    enqueue: Callable[[int], object] | None = None,
) -> tuple[CrawlRun, bool]:
    """Разрешить ручной refresh только admin и не чаще заданного интервала.

    Возвращает ``(run, created)``. Повтор в пределах cooldown отклоняется
    ``RateLimited`` с числом секунд до следующего допустимого запуска.
    """
    require_permission(actor, "catalog.manage")
    current = now if now is not None else timezone.now()
    source = CrawlSource.objects.filter(pk=source_id).first()
    if source is None or not source.enabled or not source.is_approved:
        raise SourceNotEligible("Источник отсутствует или не одобрен для обхода.")

    cooldown = manual_refresh_cooldown()
    latest = CrawlRun.objects.filter(source_id=source_id).order_by("-started_at", "-pk").first()
    if latest is not None and cooldown > timedelta(0):
        elapsed = current - latest.started_at
        if elapsed < cooldown:
            remaining = cooldown - elapsed
            raise RateLimited(
                int(remaining.total_seconds()) + (1 if remaining.microseconds else 0),
                latest_run=latest,
            )

    return enqueue_crawl(source_id, now=current, enqueue=enqueue)
