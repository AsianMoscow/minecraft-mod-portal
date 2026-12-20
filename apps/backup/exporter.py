"""Публичный сервис постановки задания резервного копирования ``backup.Exporter.v1``."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.permissions import require_permission
from apps.audit.recorder import AuditRecorder
from apps.backup.cleanup import fail_stale_jobs
from apps.backup.models import BackupJob

CONTRACT_VERSION = "v1"
DEFAULT_ARCHIVE_TTL = timedelta(days=1)


class NotFound(LookupError):
    """Задание резервного копирования не найдено."""


@dataclass(frozen=True, slots=True)
class BackupJobInfo:
    """Безопасный DTO задания: без внутреннего пути к файлу."""

    id: int
    requester_id: int
    status: str
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    expires_at: datetime | None
    sha256: str
    size_bytes: int | None
    error_code: str
    has_archive: bool
    created: bool = False


def _resolve_admin(actor: object):
    if isinstance(actor, int) and not isinstance(actor, bool):
        if actor < 1:
            raise PermissionDenied("Недостаточно прав: backup.export")
        user = get_user_model().objects.filter(pk=actor).first()
        if user is None:
            raise PermissionDenied("Недостаточно прав: backup.export")
    else:
        user = actor
    require_permission(user, "backup.export")
    return user


def _job_info(job: BackupJob, *, created: bool = False) -> BackupJobInfo:
    return BackupJobInfo(
        id=job.pk,
        requester_id=job.requester_id,
        status=job.status,
        requested_at=job.requested_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        expires_at=job.expires_at,
        sha256=job.sha256,
        size_bytes=job.size_bytes,
        error_code=job.error_code,
        has_archive=job.has_archive,
        created=created,
    )


def default_enqueue(job_id: int) -> None:
    """Поставить фоновую задачу формирования архива."""
    from apps.backup.tasks import process_export_task

    process_export_task.delay(job_id)


def request_export(
    actor: object,
    *,
    now: datetime | None = None,
    enqueue: Callable[[int], object] | None = None,
) -> BackupJobInfo:
    """Создать задание экспорта только для активного администратора."""
    user = _resolve_admin(actor)
    if now is None:
        now = timezone.now()
    elif now.tzinfo is None or now.utcoffset() is None:
        raise ValidationError({"now": "Время должно быть timezone-aware."})
    try:
        with transaction.atomic():
            fail_stale_jobs(now=now)
            active = BackupJob.objects.filter(status__in=BackupJob.ACTIVE_STATUSES).order_by(
                "-requested_at", "-pk"
            ).first()
            if active is not None:
                return _job_info(active, created=False)
            job = BackupJob.objects.create(
                requester=user,
                status=BackupJob.Status.QUEUED,
                requested_at=now,
                expires_at=now + DEFAULT_ARCHIVE_TTL,
            )
            AuditRecorder.record_event(
                user.pk,
                "backup.requested.v1",
                "backup_job",
                str(job.pk),
                f"backup.request:{job.pk}:{uuid4().hex}",
                None,
                None,
                {"status": job.status, "requester_id": user.pk},
            )
    except IntegrityError:
        active = BackupJob.objects.filter(status__in=BackupJob.ACTIVE_STATUSES).order_by(
            "-requested_at", "-pk"
        ).first()
        if active is not None:
            return _job_info(active, created=False)
        raise
    try:
        (enqueue or default_enqueue)(job.pk)
    except Exception:  # noqa: BLE001 - не оставлять задание вечно queued
        BackupJob.objects.filter(pk=job.pk, status=BackupJob.Status.QUEUED).update(
            status=BackupJob.Status.FAILED,
            finished_at=now,
            error_code="enqueue_failed",
        )
        job.refresh_from_db()
        return _job_info(job, created=True)
    return _job_info(job, created=True)


def get_job(job_id: int) -> BackupJobInfo:
    if not isinstance(job_id, int) or isinstance(job_id, bool) or job_id < 1:
        raise ValidationError({"job_id": "Ожидается положительное целое число."})
    job = BackupJob.objects.filter(pk=job_id).first()
    if job is None:
        raise NotFound("Задание резервного копирования не найдено.")
    return _job_info(job)


class Exporter:
    """Пространство имён контракта ``backup.Exporter.v1``."""

    version = CONTRACT_VERSION
    request_export = staticmethod(request_export)
    get_job = staticmethod(get_job)
