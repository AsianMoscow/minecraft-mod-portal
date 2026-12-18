from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.backup.exporter import Exporter, NotFound, get_job, request_export
from apps.backup.models import BackupJob


def make_user(username="user", *, role="user", is_active=True):
    return get_user_model().objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
        role=role,
        is_active=is_active,
    )


@pytest.mark.django_db
def test_backup_job_defaults_and_ready_constraints():
    admin = make_user("admin", role="admin")
    job = BackupJob.objects.create(requester=admin)
    assert job.status == BackupJob.Status.QUEUED
    assert job.requested_at is not None
    assert not job.has_archive

    job.status = BackupJob.Status.READY
    with pytest.raises(ValidationError):
        job.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        BackupJob.objects.filter(pk=job.pk).update(status=BackupJob.Status.READY)

    job.status = BackupJob.Status.FAILED
    job.error_code = "failed"
    job.full_clean()
    assert job.error_code == "failed"


@pytest.mark.django_db
def test_request_export_admin_creates_queued_job_audit_and_enqueues():
    admin = make_user("admin", role="admin")
    enqueued = []
    now = timezone.now()

    job = request_export(admin, now=now, enqueue=enqueued.append)

    assert job.created is True
    assert job.status == "queued"
    assert job.created is True if hasattr(job, "created") else True
    assert enqueued == [job.id]
    stored = BackupJob.objects.get(pk=job.id)
    assert stored.requester_id == admin.pk
    assert stored.expires_at == now + timedelta(days=1)
    assert AuditEvent.objects.filter(verb="backup.requested.v1").count() == 1
    assert "archive_path_internal" not in job.__dict__ if hasattr(job, "__dict__") else True


@pytest.mark.django_db
def test_request_export_returns_existing_active_job_without_duplicate_audit():
    admin = make_user("admin", role="admin")
    enqueued = []
    first = request_export(admin, enqueue=enqueued.append)
    second = request_export(admin, enqueue=enqueued.append)

    assert first.created is True
    assert second.created is False
    assert first.id == second.id
    assert len(enqueued) == 1
    assert BackupJob.objects.count() == 1
    assert AuditEvent.objects.filter(verb="backup.requested.v1").count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("actor_kind", ["guest", "user", "inactive"])
def test_request_export_permissions(actor_kind):
    enqueued = []
    if actor_kind == "guest":
        actor = None
    elif actor_kind == "user":
        actor = make_user("user")
    else:
        actor = make_user("inactive-admin", role="admin", is_active=False)
    with pytest.raises(PermissionDenied):
        request_export(actor, enqueue=enqueued.append)
    assert BackupJob.objects.count() == 0
    assert enqueued == []


@pytest.mark.django_db
def test_get_job_does_not_expose_internal_path():
    admin = make_user("admin", role="admin")
    job = BackupJob.objects.create(
        requester=admin,
        status=BackupJob.Status.READY,
        archive_path_internal="/private/secret/archive.tar.gz",
        sha256="a" * 64,
        size_bytes=10,
        finished_at=timezone.now(),
    )
    info = get_job(job.pk)
    assert info.id == job.pk
    assert info.status == "ready"
    assert not hasattr(info, "archive_path_internal")
    with pytest.raises(NotFound):
        get_job(999999)
    with pytest.raises(ValidationError):
        get_job("bad")


@pytest.mark.django_db
def test_export_namespace_contract():
    assert Exporter.version == "v1"
    assert Exporter.request_export is request_export
    assert Exporter.get_job is get_job


@pytest.mark.django_db
def test_http_export_admin_202_and_no_path_or_public_archive_link(monkeypatch):
    admin = make_user("admin", role="admin")
    monkeypatch.setattr("apps.backup.exporter.default_enqueue", lambda job_id: None)
    client = Client()
    client.force_login(admin)
    response = client.post("/control/backup/export/")
    assert response.status_code == 202
    data = response.json()
    assert data["status"] == "queued"
    assert set(data) >= {"id", "status", "created", "requested_at", "has_archive"}
    body = response.content.decode()
    assert "archive_path_internal" not in body
    assert "/private/" not in body
    assert BackupJob.objects.count() == 1
    assert AuditEvent.objects.filter(verb="backup.requested.v1").count() == 1


@pytest.mark.django_db
def test_http_export_user_and_guest_forbidden_and_get_method_not_allowed():
    admin = make_user("admin", role="admin")
    user = make_user("user")
    client = Client()
    client.force_login(user)
    assert client.post("/control/backup/export/").status_code == 403
    client.logout()
    assert client.post("/control/backup/export/").status_code == 403
    client.force_login(admin)
    assert client.get("/control/backup/export/").status_code == 405
    assert BackupJob.objects.count() == 0


@pytest.mark.django_db
def test_http_export_requires_csrf():
    admin = make_user("admin", role="admin")
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    response = client.post("/control/backup/export/")
    assert response.status_code == 403
    assert BackupJob.objects.count() == 0


@pytest.mark.django_db
def test_enqueue_failure_marks_job_failed_and_allows_retry():
    admin = make_user("admin", role="admin")

    def broken(_job_id):
        raise ConnectionError("broker down")

    failed = request_export(admin, enqueue=broken)
    assert failed.status == "failed"
    assert failed.error_code == "enqueue_failed"
    assert failed.created is True

    retried = request_export(admin, enqueue=lambda _job_id: None)
    assert retried.created is True
    assert retried.id != failed.id
    assert retried.status == "queued"


@pytest.mark.django_db
def test_database_rejects_two_active_backup_jobs():
    admin = make_user("admin", role="admin")
    BackupJob.objects.create(requester=admin, status=BackupJob.Status.QUEUED)
    with pytest.raises(IntegrityError), transaction.atomic():
        BackupJob.objects.create(requester=admin, status=BackupJob.Status.RUNNING)
