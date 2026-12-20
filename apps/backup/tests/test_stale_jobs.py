from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.backup.cleanup import STALE_ERROR_CODE, fail_stale_jobs
from apps.backup.exporter import request_export
from apps.backup.models import BackupJob


def make_admin(username="stale-admin"):
    return get_user_model().objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
        role="admin",
    )


@pytest.mark.django_db
def test_fail_stale_jobs_marks_only_timed_out_queued_job(settings):
    settings.BACKUP_JOB_STALE_SECONDS = 3600
    admin = make_admin()
    now = timezone.now()
    old_job = BackupJob.objects.create(requester=admin, requested_at=now - timedelta(hours=2))

    assert fail_stale_jobs(now=now) == 1
    old_job.refresh_from_db()
    assert old_job.status == BackupJob.Status.FAILED
    assert old_job.error_code == STALE_ERROR_CODE
    assert old_job.finished_at == now

    fresh = BackupJob.objects.create(requester=admin)
    assert fail_stale_jobs(now=now) == 0
    fresh.refresh_from_db()
    assert fresh.status == BackupJob.Status.QUEUED


@pytest.mark.django_db
def test_fail_stale_jobs_marks_timed_out_running_job(settings):
    settings.BACKUP_JOB_STALE_SECONDS = 60
    admin = make_admin("stale-running-admin")
    now = timezone.now()
    old = now - timedelta(minutes=5)
    job = BackupJob.objects.create(requester=admin, requested_at=old)
    BackupJob.objects.filter(pk=job.pk).update(
        status=BackupJob.Status.RUNNING,
        started_at=old,
    )

    assert fail_stale_jobs(now=now) == 1
    job.refresh_from_db()
    assert job.status == BackupJob.Status.FAILED
    assert job.error_code == STALE_ERROR_CODE
    assert job.finished_at == now


@pytest.mark.django_db
def test_request_export_unblocks_after_stale_job(settings):
    settings.BACKUP_JOB_STALE_SECONDS = 60
    admin = make_admin("stale-export-admin")
    now = timezone.now()
    old_job = BackupJob.objects.create(
        requester=admin, requested_at=now - timedelta(minutes=5)
    )
    enqueued = []

    new_job = request_export(admin, now=now, enqueue=enqueued.append)

    assert new_job.created is True
    assert new_job.id != old_job.id
    old_job.refresh_from_db()
    assert old_job.status == BackupJob.Status.FAILED
    assert old_job.error_code == STALE_ERROR_CODE
    assert enqueued == [new_job.id]
