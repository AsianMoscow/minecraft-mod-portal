"""Celery-задачи веб-паука."""

from __future__ import annotations

from datetime import datetime

from django.conf import settings

from apps.crawler.queue import enqueue_crawl, process_crawl_run
from apps.crawler.scheduler import schedule_due
from celery import shared_task

TASK_SOFT_TIME_LIMIT = int(getattr(settings, "CRAWLER_TASK_TIMEOUT_SECONDS", 120))
TASK_HARD_TIME_LIMIT = int(getattr(settings, "CRAWLER_TASK_HARD_TIMEOUT_SECONDS", 150))


@shared_task(name="crawler.process_crawl_run", soft_time_limit=TASK_SOFT_TIME_LIMIT,
             hard_time_limit=TASK_HARD_TIME_LIMIT)
def process_crawl_run_task(run_id: int, now_iso: str | None = None):
    """Выполнить запуск обхода; повторный вызов идемпотентен."""
    now = datetime.fromisoformat(now_iso) if now_iso else None
    run = process_crawl_run(run_id, now=now)
    if run is None:
        return None
    return {
        "id": run.pk,
        "source_id": run.source_id,
        "outcome": run.outcome,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "error_code": run.error_code,
    }


@shared_task(name="crawler.enqueue_source")
def enqueue_source_task(source_id: int, now_iso: str | None = None):
    """Поставить одобренный источник в очередь, вернуть id запуска."""
    now = datetime.fromisoformat(now_iso) if now_iso else None
    run, created = enqueue_crawl(source_id, now=now)
    return {"run_id": run.pk, "created": created}


@shared_task(name="crawler.schedule_due")
def schedule_due_task(now_iso: str | None = None):
    """Назначить слоты и поставить просроченные источники в очередь."""
    now = datetime.fromisoformat(now_iso) if now_iso else None
    dispatched = schedule_due(now=now)
    return {
        "dispatched": len(dispatched),
        "run_ids": [run.pk for run in dispatched],
    }
