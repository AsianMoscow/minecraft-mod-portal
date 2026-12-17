"""Celery-задачи резервного копирования."""

from __future__ import annotations

from django.utils import timezone

from apps.backup.models import BackupJob
from celery import shared_task


@shared_task(name="backup.process_export")
def process_export_task(job_id: int) -> dict[str, object]:
    """Заглушка фоновой обработки до реализации сборки архива в T-051."""
    BackupJob.objects.filter(
        pk=job_id, status=BackupJob.Status.QUEUED
    ).update(
        status=BackupJob.Status.FAILED,
        finished_at=timezone.now(),
        error_code="export_not_implemented",
    )
    job = BackupJob.objects.filter(pk=job_id).only("status", "error_code").first()
    if job is None:
        return {"job_id": job_id, "status": None}
    return {"job_id": job.pk, "status": job.status, "error_code": job.error_code}
