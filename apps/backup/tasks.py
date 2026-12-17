"""Celery-задачи резервного копирования."""

from __future__ import annotations

from django.utils import timezone

from apps.backup.archive import ArchiveError, build_archive
from apps.backup.models import BackupJob
from celery import shared_task


def process_export(
    job_id: int,
    *,
    database_dumper=None,
    now=None,
    storage_root=None,
    media_root=None,
):
    """Обработать queued-задание: running -> ready/failed с сохранением результата."""
    now = now or timezone.now()
    claimed = BackupJob.objects.filter(pk=job_id, status="queued").update(
        status="running",
        started_at=now,
    )
    job = BackupJob.objects.filter(pk=job_id).first()
    if job is None:
        return None
    if not claimed:
        return {
            "job_id": job.pk,
            "status": job.status,
            "error_code": job.error_code,
        }
    try:
        result = build_archive(
            job,
            storage_root=storage_root,
            media_root=media_root,
            database_dumper=database_dumper,
            now=now,
        )
    except ArchiveError as exc:
        BackupJob.objects.filter(pk=job.pk).update(
            status="failed",
            finished_at=now,
            error_code=exc.code,
        )
    except Exception:  # noqa: BLE001 - не раскрывать детали наружу
        BackupJob.objects.filter(pk=job.pk).update(
            status="failed",
            finished_at=now,
            error_code="export_failed",
        )
    else:
        BackupJob.objects.filter(pk=job.pk).update(
            status="ready",
            finished_at=now,
            archive_path_internal=str(result.archive_path),
            sha256=result.sha256,
            size_bytes=result.size_bytes,
            error_code="",
        )
    job.refresh_from_db()
    return {
        "job_id": job.pk,
        "status": job.status,
        "error_code": job.error_code,
        "sha256": job.sha256,
        "size_bytes": job.size_bytes,
    }


@shared_task(name="backup.process_export")
def process_export_task(job_id: int):
    """Celery-обёртка над process_export."""
    return process_export(job_id)
