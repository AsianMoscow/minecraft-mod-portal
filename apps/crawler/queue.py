"""Очередь запусков обхода с дедупликацией активных заданий."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.crawler.models import CrawlRun, CrawlSource


class SourceNotEligible(Exception):
    """Источник нельзя поставить в очередь обхода."""


class RunnerUnavailable(RuntimeError):
    """Исполнитель обхода ещё не подключён."""

    code = "runner_unavailable"


def active_runs() -> QuerySet[CrawlRun]:
    return CrawlRun.objects.filter(outcome__in=CrawlRun.ACTIVE_OUTCOMES)


def enqueue_crawl(
    source_id: int,
    *,
    now: datetime | None = None,
    enqueue: Callable[[int], object] | None = None,
) -> tuple[CrawlRun, bool]:
    """Поставить источник в очередь или вернуть уже активный запуск.

    Возвращает ``(run, created)``. Уникальное ограничение на активный запуск
    источника защищает от дублей при гонке; если постановка задачи в брокер
    не удалась, созданная запись удаляется, чтобы запуск можно было повторить.
    """
    source = CrawlSource.objects.filter(pk=source_id).first()
    if source is None or not source.enabled or not source.is_approved:
        raise SourceNotEligible("Источник отсутствует или не одобрен для обхода.")

    existing = active_runs().filter(source_id=source_id).first()
    if existing is not None:
        return existing, False

    current = now if now is not None else timezone.now()
    created_run: CrawlRun | None = None
    try:
        with transaction.atomic():
            created_run = CrawlRun.objects.create(
                source=source,
                started_at=current,
                outcome=CrawlRun.Outcome.QUEUED,
            )
    except IntegrityError:
        existing = active_runs().filter(source_id=source_id).first()
        if existing is None:
            raise
        return existing, False

    if enqueue is None:
        from apps.crawler.tasks import process_crawl_run_task

        enqueue = process_crawl_run_task.delay
    try:
        enqueue(created_run.pk)
    except Exception:
        CrawlRun.objects.filter(
            pk=created_run.pk,
            outcome=CrawlRun.Outcome.QUEUED,
        ).delete()
        raise
    return created_run, True


def default_runner(run: CrawlRun) -> Mapping[str, object]:
    raise RunnerUnavailable("Исполнитель обхода не подключён.")


def _safe_error_code(exc: BaseException) -> str:
    raw = getattr(exc, "code", None) or "runner_error"
    code = str(raw).strip().lower()
    code = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in code)
    return code[:64] or "runner_error"


def _extract_result(result: object) -> dict[str, object]:
    if result is None:
        return {}
    if isinstance(result, Mapping):
        return dict(result)
    return {
        key: getattr(result, key)
        for key in ("pages_count", "bytes_count", "extractor_version")
        if hasattr(result, key)
    }


def _non_negative_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Некорректное значение {field}")
    return value


def process_crawl_run(
    run_id: int,
    *,
    now: datetime | None = None,
    runner: Callable[[CrawlRun], object] | None = None,
) -> CrawlRun | None:
    """Выполнить поставленный запуск ровно один раз и сохранить результат.

    Повторный вызов для уже завершённого или выполняющегося запуска не
    запускает исполнитель заново. Исключение ``TimeoutError`` (и celery
    ``SoftTimeLimitExceeded``) фиксируется как ошибка ``timeout``.
    """
    current = now if now is not None else timezone.now()
    claimed = CrawlRun.objects.filter(
        pk=run_id,
        outcome=CrawlRun.Outcome.QUEUED,
    ).update(outcome=CrawlRun.Outcome.RUNNING, updated_at=current)
    run = CrawlRun.objects.filter(pk=run_id).select_related("source").first()
    if run is None or not claimed:
        return run

    execute = runner or default_runner
    try:
        result = execute(run)
    except TimeoutError:
        run.outcome = CrawlRun.Outcome.FAILED
        run.error_code = "timeout"
        run.completed_at = current
    except Exception as exc:
        from celery.exceptions import SoftTimeLimitExceeded

        if isinstance(exc, SoftTimeLimitExceeded):
            run.outcome = CrawlRun.Outcome.FAILED
            run.error_code = "timeout"
        else:
            run.outcome = CrawlRun.Outcome.FAILED
            run.error_code = _safe_error_code(exc)
        run.completed_at = current
    else:
        try:
            fields = _extract_result(result)
            run.pages_count = _non_negative_int(fields.get("pages_count", 0), "pages_count")
            run.bytes_count = _non_negative_int(fields.get("bytes_count", 0), "bytes_count")
            version = fields.get("extractor_version", "")
            if not isinstance(version, str):
                raise ValueError("Некорректная версия извлечения")
            run.extractor_version = version.strip()[:64]
            run.error_code = ""
            run.outcome = CrawlRun.Outcome.SUCCEEDED
        except Exception:
            run.outcome = CrawlRun.Outcome.FAILED
            run.error_code = "invalid_result"
        run.completed_at = current
    run.save(
        update_fields=[
            "outcome",
            "completed_at",
            "pages_count",
            "bytes_count",
            "error_code",
            "extractor_version",
            "updated_at",
        ]
    )
    return run
