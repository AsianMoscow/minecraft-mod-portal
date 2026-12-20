"""Административные представления резервного копирования."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import permission_required
from apps.backup.cleanup import cleanup_expired_jobs, fail_stale_jobs
from apps.backup.exporter import request_export
from apps.backup.models import BackupJob
from apps.dashboard.views import render_control


def _resolve_archive(job: BackupJob) -> Path | None:
    if not job.archive_path_internal:
        return None
    try:
        path = Path(job.archive_path_internal).resolve()
        root = Path(settings.BACKUP_STORAGE_ROOT).resolve()
    except OSError:
        return None
    if root not in path.parents:
        return None
    return path


def _job_context(job: BackupJob, now) -> dict[str, object]:
    is_expired = bool(job.expires_at and job.expires_at <= now)
    path = _resolve_archive(job)
    download_available = bool(
        job.status == BackupJob.Status.READY
        and job.has_archive
        and not is_expired
        and path is not None
        and path.is_file()
    )
    return {
        "id": job.pk,
        "status": job.status,
        "status_label": job.get_status_display(),
        "requested_at": job.requested_at,
        "finished_at": job.finished_at,
        "expires_at": job.expires_at,
        "size_bytes": job.size_bytes,
        "sha256": job.sha256,
        "error_code": job.error_code,
        "is_expired": is_expired,
        "download_available": download_available,
    }


@permission_required("backup.export")
@require_GET
def status_view(request):
    now = timezone.now()
    fail_stale_jobs(now=now)
    cleanup_expired_jobs(now=now)
    jobs = [
        _job_context(job, now)
        for job in BackupJob.objects.select_related("requester").order_by(
            "-requested_at", "-pk"
        )[:50]
    ]
    return render_control(
        request,
        "backup/status.html",
        active_section="backup",
        extra={"jobs": jobs},
    )


@permission_required("backup.export")
@require_GET
def download_view(request, job_id: int):
    try:
        job = BackupJob.objects.get(pk=job_id)
    except BackupJob.DoesNotExist as exc:
        raise Http404("Задание резервного копирования не найдено.") from exc

    cleanup_expired_jobs()
    job.refresh_from_db()
    if job.status == BackupJob.Status.FAILED and job.error_code == "archive_expired":
        return HttpResponse("Срок хранения архива истёк.", status=410)
    if job.status != BackupJob.Status.READY or not job.has_archive:
        return HttpResponse("Архив ещё не готов.", status=409)
    path = _resolve_archive(job)
    if path is None or not path.is_file():
        return HttpResponse("Файл архива недоступен.", status=410)
    return FileResponse(
        path.open("rb"),
        as_attachment=True,
        filename=f"backup-{job.pk}.tar.gz",
        content_type="application/gzip",
    )


@permission_required("backup.export")
@require_POST
def request_export_view(request):
    job = request_export(request.user)
    if request.POST.get("redirect") == "1":
        messages.success(request, "Задание резервного копирования поставлено в очередь.")
        return redirect(reverse("backup:status"))
    return JsonResponse(
        {
            "id": job.id,
            "status": job.status,
            "created": job.created,
            "requested_at": job.requested_at.isoformat(),
            "has_archive": job.has_archive,
        },
        status=202,
    )
