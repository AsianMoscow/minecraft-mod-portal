"""Планировщик опроса активных endpoint раз в 5 минут."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from django.utils import timezone

from apps.catalog.reader import list_published_endpoints
from apps.monitoring.models import CheckDispatch, PollBackoff, StatusSample
from apps.monitoring.sampler import window_start_for


def due_endpoints(now: datetime) -> list[int]:
    """Вернуть pk опубликованных endpoint без sample в текущем 5-минутном окне.

    Endpoint с активным backoff (``PollBackoff.retry_at`` в будущем) не
    считается due, чтобы не опрашивать недоступный сервер слишком часто.
    """
    window_start = window_start_for(now)
    published = [endpoint.id for endpoint in list_published_endpoints()]
    sampled = set(
        StatusSample.objects.filter(
            endpoint_id__in=published, window_start=window_start
        ).values_list("endpoint_id", flat=True)
    )
    backed_off = set(
        PollBackoff.objects.filter(
            endpoint_id__in=published, retry_at__gt=now
        ).values_list("endpoint_id", flat=True)
    )
    return [eid for eid in published if eid not in sampled and eid not in backed_off]


def dispatch_due_endpoints(
    now: datetime | None = None,
    *,
    enqueue: Callable[[int], object] | None = None,
) -> list[int]:
    """Поставить задачи проверки для due endpoint без дублей в том же окне.

    Уникальная отметка ``CheckDispatch(endpoint, window_start)`` защищает от
    повторной постановки при рестарте или параллельном запуске планировщика.
    Если постановка задачи завершилась ошибкой, отметка удаляется для retry.
    """
    current = now if now is not None else timezone.now()
    window_start = window_start_for(current)
    endpoint_ids = due_endpoints(current)
    if enqueue is None:
        from apps.monitoring.tasks import check_endpoint_task

        enqueue = lambda endpoint_id: check_endpoint_task.delay(  # noqa: E731
            endpoint_id, current.isoformat()
        )
    dispatched: list[int] = []
    for endpoint_id in endpoint_ids:
        dispatch, created = CheckDispatch.objects.get_or_create(
            endpoint_id=endpoint_id, window_start=window_start
        )
        if not created:
            continue
        try:
            enqueue(endpoint_id)
        except Exception:
            dispatch.delete()
            raise
        dispatched.append(endpoint_id)
    return dispatched
