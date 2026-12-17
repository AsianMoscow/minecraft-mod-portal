"""Очистка истёкших архивов резервных копий."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from apps.backup.models import BackupJob


def _safe_remove(path_text: str) -> None:
    if not path_text:
        return
    try:
        path = Path(path_text).resolve()
        root = Path(settings.BACKUP_STORAGE_ROOT).resolve()
    except OSError:
        return
    if root not in path.parents:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return


def cleanup_expired_jobs(now: datetime | None = None) -> int:
    """Удалить файлы истёкших готовых архивов и отметить задания failed."""
    if now is None:
        now = timezone.now()
    elif now.tzinfo is None or now.utcoffset() is None:
        now = now.replace(tzinfo=UTC)
    jobs = BackupJob.objects.filter(
        status=BackupJob.Status.READY,
        expires_at__isnull=False,
        expires_at__lte=now,
    )
    count = 0
    for job in jobs:
        _safe_remove(job.archive_path_internal)
        job.status = BackupJob.Status.FAILED
        job.error_code = "archive_expired"
        job.archive_path_internal = ""
        job.sha256 = ""
        job.size_bytes = None
        job.save(
            update_fields=[
                "status",
                "error_code",
                "archive_path_internal",
                "sha256",
                "size_bytes",
                "updated_at",
            ]
        )
        count += 1
    return count
