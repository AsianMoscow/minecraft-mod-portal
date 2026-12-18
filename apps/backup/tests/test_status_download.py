from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.backup.cleanup import cleanup_expired_jobs
from apps.backup.models import BackupJob


def make_user(username="admin", *, role="admin", is_active=True):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
        is_active=is_active,
    )


def make_job(requester, *, status="ready", **overrides):
    now = timezone.now()
    data = {
        "requester": requester,
        "status": status,
        "requested_at": now,
        "expires_at": now + timedelta(days=1),
    }
    if status == "ready":
        data.update(
            started_at=now,
            finished_at=now,
            archive_path_internal="",
            sha256="a" * 64,
            size_bytes=10,
        )
    data.update(overrides)
    return BackupJob.objects.create(**data)


@pytest.fixture
def actors(db):
    return make_user(), make_user("player", role="user"), make_user("inactive", is_active=False)


@pytest.fixture
def storage(tmp_path, settings):
    root = tmp_path / "backups"
    root.mkdir()
    settings.BACKUP_STORAGE_ROOT = root
    return root


def archive_file(storage, name="backup.tar.gz", content=b"archive-bytes"):
    path = storage / name
    path.write_bytes(content)
    return path


@pytest.mark.django_db
def test_status_page_is_admin_only_and_has_export_button(actors, storage):
    admin, user, inactive = actors
    client = Client()
    client.force_login(admin)
    response = client.get("/control/backup/")
    body = response.content.decode()
    assert response.status_code == 200
    assert "Резервные копии" in body
    assert "Скачать все данные" in body
    assert "Заданий резервного копирования пока нет." in body
    assert 'name="csrfmiddlewaretoken"' in body
    assert "backup.tar.gz" not in body
    assert client.post("/control/backup/").status_code == 405
    for actor in (None, user, inactive):
        c = Client()
        if actor is not None:
            c.force_login(actor)
        assert c.get("/control/backup/").status_code == 403
        assert c.post("/control/backup/export/").status_code == 403


@pytest.mark.django_db
def test_ui_export_post_redirects_and_creates_queued_job(actors, storage, monkeypatch):
    admin, _, _ = actors
    enqueued = []

    def capture(job_id):
        enqueued.append(job_id)

    monkeypatch.setattr("apps.backup.exporter.default_enqueue", capture)
    client = Client()
    client.force_login(admin)
    response = client.post("/control/backup/export/", {"redirect": "1"})
    assert response.status_code == 302
    assert response.url == "/control/backup/"
    job = BackupJob.objects.get()
    assert job.status == BackupJob.Status.QUEUED
    assert enqueued == [job.pk]
    assert AuditEvent.objects.filter(verb="backup.requested.v1").count() == 1
    status = client.get("/control/backup/")
    assert "В очереди" in status.content.decode()


@pytest.mark.django_db
def test_ui_export_requires_csrf(actors, storage, monkeypatch):
    admin, _, _ = actors
    monkeypatch.setattr("apps.backup.exporter.default_enqueue", lambda job_id: None)
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    response = client.post("/control/backup/export/", {"redirect": "1"})
    assert response.status_code == 403
    assert not BackupJob.objects.exists()


@pytest.mark.django_db
def test_ready_job_download_streams_archive_without_path_leak(actors, storage):
    admin, user, _ = actors
    file_path = archive_file(storage, "backup-1.tar.gz", b"archive-bytes")
    job = make_job(admin, archive_path_internal=str(file_path), size_bytes=len(b"archive-bytes"))
    client = Client()
    client.force_login(admin)
    page = client.get("/control/backup/").content.decode()
    assert f"/control/backup/jobs/{job.pk}/download/" in page
    assert str(storage) not in page
    response = client.get(f"/control/backup/jobs/{job.pk}/download/")
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"archive-bytes"
    assert response["Content-Type"] == "application/gzip"
    assert f'filename="backup-{job.pk}.tar.gz"' in response["Content-Disposition"]
    client.force_login(user)
    assert client.get(f"/control/backup/jobs/{job.pk}/download/").status_code == 403


@pytest.mark.django_db
def test_download_non_ready_missing_and_outside_storage(actors, storage, tmp_path):
    admin, _, _ = actors
    queued = make_job(admin, status="queued")
    failed = make_job(
        admin,
        status="failed",
        finished_at=timezone.now(),
        error_code="export_timeout",
    )
    outside = tmp_path / "outside.tar.gz"
    outside.write_bytes(b"secret")
    escaped = make_job(admin, archive_path_internal=str(outside))
    missing_path = storage / "missing.tar.gz"
    missing = make_job(admin, archive_path_internal=str(missing_path))
    client = Client()
    client.force_login(admin)
    assert client.get(f"/control/backup/jobs/{queued.pk}/download/").status_code == 409
    page = client.get("/control/backup/").content.decode()
    assert "export_timeout" in page
    assert client.get(f"/control/backup/jobs/{failed.pk}/download/").status_code == 409
    escaped_response = client.get(f"/control/backup/jobs/{escaped.pk}/download/")
    assert escaped_response.status_code == 410
    assert outside.exists()
    assert client.get(f"/control/backup/jobs/{missing.pk}/download/").status_code == 410
    assert client.get("/control/backup/jobs/999999/download/").status_code == 404


@pytest.mark.django_db
def test_expired_archive_is_removed_and_download_returns_gone(actors, storage):
    admin, _, _ = actors
    now = timezone.now()
    file_path = archive_file(storage, "expired.tar.gz")
    job = make_job(
        admin,
        archive_path_internal=str(file_path),
        expires_at=now - timedelta(minutes=1),
    )
    assert cleanup_expired_jobs(now=now) == 1
    job.refresh_from_db()
    assert not file_path.exists()
    assert job.status == BackupJob.Status.FAILED
    assert job.error_code == "archive_expired"
    assert job.archive_path_internal == ""
    assert job.sha256 == ""
    assert job.size_bytes is None

    fresh_path = archive_file(storage, "fresh.tar.gz")
    fresh = make_job(admin, archive_path_internal=str(fresh_path))
    assert cleanup_expired_jobs(now=now) == 0
    fresh.refresh_from_db()
    assert fresh.status == BackupJob.Status.READY
    assert fresh_path.exists()

    client = Client()
    client.force_login(admin)
    expired_response = client.get(f"/control/backup/jobs/{job.pk}/download/")
    assert expired_response.status_code == 410
    assert file_path.exists() is False


@pytest.mark.django_db
def test_status_page_shows_progress_and_errors(actors, storage):
    admin, _, _ = actors
    now = timezone.now()
    make_job(
        admin,
        status="running",
        requested_at=now - timedelta(minutes=1),
        started_at=now,
        finished_at=None,
        expires_at=None,
    )
    make_job(
        admin,
        status="failed",
        requested_at=now,
        finished_at=now,
        error_code="dump_timeout",
        expires_at=None,
    )
    client = Client()
    client.force_login(admin)
    body = client.get("/control/backup/").content.decode()
    assert "Выполняется" in body
    assert "Ошибка" in body
    assert "dump_timeout" in body
    assert "<script" not in body.lower()
