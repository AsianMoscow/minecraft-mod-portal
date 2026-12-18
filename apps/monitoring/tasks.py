"""Celery-задачи мониторинга."""

from __future__ import annotations

from datetime import datetime

from django.conf import settings

from apps.monitoring.sampler import check_endpoint
from apps.monitoring.scheduler import dispatch_due_endpoints
from celery import shared_task


@shared_task(
    name="monitoring.check_endpoint",
    rate_limit=settings.MONITORING_CHECK_RATE_LIMIT,
)
def check_endpoint_task(endpoint_id: int, now_iso: str | None = None):
    """Проверить один endpoint; повторный запуск в окне идемпотентен."""
    now = datetime.fromisoformat(now_iso) if now_iso else None
    snapshot = check_endpoint(endpoint_id, now=now)
    if snapshot is None:
        return None
    return {
        "server_id": snapshot.server_id,
        "checked_at": snapshot.checked_at.isoformat(),
        "availability": snapshot.availability,
        "players_online": snapshot.players_online,
        "players_max": snapshot.players_max,
        "latency_ms": snapshot.latency_ms,
        "error_code": snapshot.error_code,
    }


@shared_task(name="monitoring.dispatch_due_endpoints")
def dispatch_due_endpoints_task(now_iso: str | None = None):
    """Поставить проверки для endpoint без sample в текущем 5-минутном окне."""
    now = datetime.fromisoformat(now_iso) if now_iso else None
    return dispatch_due_endpoints(now)
