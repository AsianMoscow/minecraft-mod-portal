from __future__ import annotations

import hashlib
import json
import stat
import tarfile
from datetime import UTC, datetime

import pytest
from django.test import override_settings

from apps.accounts.models import User
from apps.backup.archive import ArchiveError, build_archive
from apps.backup.models import BackupJob
from apps.backup.tasks import process_export


@pytest.fixture
def admin(db):
    return User.objects.create_user(
        username="archive-admin",
        email="archive-admin@example.com",
        password="pass-12345",
        role="admin",
    )


@pytest.fixture
def storage(tmp_path, settings):
    media = tmp_path / "media"
    private = tmp_path / "private" / "backups"
    media.mkdir()
    (media / "screens").mkdir()
    (media / "screens" / "a.png").write_bytes(b"png-bytes")
    (media / "nested").mkdir()
    (media / "nested" / "b.txt").write_text("text", encoding="utf-8")
    (media / ".env").write_text("SECRET=1", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (media / "link.txt").symlink_to(outside)
    settings.MEDIA_ROOT = media
    settings.BACKUP_STORAGE_ROOT = private
    return media, private


def fake_dumper(content=b"-- dump\n"):
    def dump(output_path):
        with open(output_path, "wb") as handle:
            handle.write(content)
    return dump


def make_job(admin):
    return BackupJob.objects.create(requester=admin)


@pytest.mark.django_db
def test_build_archive_contains_dump_media_manifest_and_checksums(admin, storage):
    media, private = storage
    job = make_job(admin)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    result = build_archive(job, database_dumper=fake_dumper(b"-- dump\n"), now=now)

    archive = result.archive_path
    assert archive.exists()
    assert archive.parent == private
    assert archive.name.startswith(f"backup-{job.pk}-")
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    assert result.size_bytes == archive.stat().st_size
    assert result.sha256 == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert [p.name for p in private.iterdir()] == [archive.name]

    with tarfile.open(archive, "r:gz") as tar:
        names = sorted(tar.getnames())
        assert names == [
            "database.sql",
            "manifest.json",
            "media/nested/b.txt",
            "media/screens/a.png",
        ]
        assert tar.extractfile("database.sql").read() == b"-- dump\n"
        assert b"SECRET=1" not in archive.read_bytes()
        manifest = json.loads(tar.extractfile("manifest.json").read().decode("utf-8"))
        assert manifest["manifest_version"] == "1"
        assert manifest["app_version"] == "0.1.0"
        assert manifest["db_format"] == "postgresql-plain"
        assert manifest["created_at"] == "2026-12-17T12:00:00+00:00"
        assert [item["path"] for item in manifest["files"]] == names[:1] + names[2:]
        for item in manifest["files"]:
            payload = tar.extractfile(item["path"]).read()
            assert item["size_bytes"] == len(payload)
            assert item["sha256"] == hashlib.sha256(payload).hexdigest()
    assert (media / ".env").exists()


@pytest.mark.django_db
def test_build_archive_failure_cleans_workdir_and_writes_no_archive(admin, storage):
    _, private = storage
    job = make_job(admin)

    def failing(output_path):
        raise ArchiveError("dump_failed")

    with pytest.raises(ArchiveError) as exc:
        build_archive(job, database_dumper=failing, now=datetime(2026, 12, 17, tzinfo=UTC))

    assert exc.value.code == "dump_failed"
    assert list(private.iterdir()) == []


@pytest.mark.django_db
@override_settings(BACKUP_DUMP_TIMEOUT_SECONDS=300)
def test_process_export_marks_job_ready_and_is_idempotent(admin, storage):
    media, private = storage
    job = make_job(admin)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    result = process_export(
        job.pk,
        database_dumper=fake_dumper(),
        now=now,
        storage_root=private,
        media_root=media,
    )

    assert result["status"] == "ready"
    job.refresh_from_db()
    assert job.status == "ready"
    assert job.started_at == now
    assert job.finished_at == now
    assert job.sha256 and len(job.sha256) == 64
    assert job.size_bytes and job.size_bytes > 0
    assert job.archive_path_internal and job.has_archive
    archive = private / job.archive_path_internal.rsplit("/", 1)[-1]
    assert archive.exists()
    assert job.sha256 == hashlib.sha256(archive.read_bytes()).hexdigest()

    second = process_export(job.pk, database_dumper=fake_dumper(), now=now)
    assert second["status"] == "ready"
    assert len(list(private.iterdir())) == 1


@pytest.mark.django_db
def test_process_export_marks_failed_job_with_safe_error_code(admin, storage):
    media, private = storage
    job = make_job(admin)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    def failing(output_path):
        raise ArchiveError("dump_failed")

    result = process_export(
        job.pk,
        database_dumper=failing,
        now=now,
        storage_root=private,
        media_root=media,
    )

    assert result["status"] == "failed"
    job.refresh_from_db()
    assert job.status == "failed"
    assert job.error_code == "dump_failed"
    assert job.finished_at == now
    assert job.archive_path_internal == ""
    assert list(private.iterdir()) == []


@pytest.mark.django_db
def test_archive_manifest_matches_snapshot_after_media_changes(admin, storage, tmp_path):
    media, private = storage
    job = make_job(admin)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    result = build_archive(job, database_dumper=fake_dumper(), now=now)
    with tarfile.open(result.archive_path, "r:gz") as tar:
        manifest = json.loads(tar.extractfile("manifest.json").read().decode())
        for item in manifest["files"]:
            payload = tar.extractfile(item["path"]).read()
            assert hashlib.sha256(payload).hexdigest() == item["sha256"]
            assert len(payload) == item["size_bytes"]
