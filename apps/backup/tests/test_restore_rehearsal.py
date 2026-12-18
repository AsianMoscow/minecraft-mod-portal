import hashlib
import io
import tarfile
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone

from apps.audit.recorder import AuditRecorder
from apps.backup.archive import ArchiveError, build_archive
from apps.backup.models import BackupJob
from apps.backup.restore import (
    RestoreError,
    create_temporary_database,
    drop_temporary_database,
    extract_archive,
    restore_database,
    restore_media,
    verify_archive,
)
from apps.catalog.models import Endpoint, Server
from apps.monitoring.models import StatusSample


def make_archive(job, root, media, *, content=b"SQL DUMP\n"):
    return build_archive(
        job,
        storage_root=root,
        media_root=media,
        database_dumper=lambda path: path.write_bytes(content),
        now=datetime(2026, 12, 17, 12, 0, tzinfo=UTC),
    )


@pytest.mark.django_db
def test_archive_verify_extract_and_media_restore(tmp_path):
    user = get_user_model().objects.create_user(
        username="admin",
        email="admin@example.com",
        password="pass-12345",
        role="admin",
    )
    job = BackupJob.objects.create(requester=user)
    media = tmp_path / "media"
    (media / "logos").mkdir(parents=True)
    (media / "logos" / "logo.png").write_bytes(b"PNG-BYTES")
    (media / ".env").write_text("SECRET=1")
    root = tmp_path / "backups"

    result = make_archive(job, root, media)
    assert result.archive_path.exists()
    assert hashlib.sha256(result.archive_path.read_bytes()).hexdigest() == result.sha256
    manifest = verify_archive(result.archive_path)
    assert manifest["manifest_version"] == "1"
    assert {item["path"] for item in manifest["files"]} == {
        "database.sql",
        "media/logos/logo.png",
    }
    extracted = extract_archive(result.archive_path, tmp_path / "extracted")
    assert (extracted / "database.sql").read_bytes() == b"SQL DUMP\n"
    assert not (extracted / "media" / ".env").exists()
    restored_media = tmp_path / "restored_media"
    assert restore_media(extracted, restored_media) == 1
    assert (restored_media / "logos" / "logo.png").read_bytes() == b"PNG-BYTES"


@pytest.mark.django_db
def test_verify_rejects_checksum_tamper(tmp_path):
    user = get_user_model().objects.create_user(
        username="admin",
        email="admin@example.com",
        password="pass-12345",
        role="admin",
    )
    job = BackupJob.objects.create(requester=user)
    media = tmp_path / "media"
    media.mkdir()
    result = make_archive(job, tmp_path / "backups", media)
    tampered = tmp_path / "tampered.tar.gz"
    with (
        tarfile.open(result.archive_path, "r:gz") as source,
        tarfile.open(tampered, "w:gz") as target,
    ):
        for member in source.getmembers():
            data = source.extractfile(member).read()
            if member.name == "database.sql":
                data = b"EVIL SQL\n"
            info = tarfile.TarInfo(member.name)
            info.size = len(data)
            info.mtime = member.mtime
            target.addfile(info, io.BytesIO(data))
    with pytest.raises(RestoreError) as exc:
        verify_archive(tampered)
    assert exc.value.code == "checksum_mismatch"


@pytest.mark.django_db
def test_verify_rejects_traversal_and_unexpected_members(tmp_path):
    user = get_user_model().objects.create_user(
        username="admin",
        email="admin@example.com",
        password="pass-12345",
        role="admin",
    )
    job = BackupJob.objects.create(requester=user)
    media = tmp_path / "media"
    media.mkdir()
    result = make_archive(job, tmp_path / "backups", media)
    for name, code in (("../outside.txt", "unsafe_path"), ("other.txt", "unexpected_member")):
        bad = tmp_path / f"bad-{code}.tar.gz"
        with (
            tarfile.open(result.archive_path, "r:gz") as source,
            tarfile.open(bad, "w:gz") as target,
        ):
            for member in source.getmembers():
                data = source.extractfile(member).read()
                info = tarfile.TarInfo(member.name)
                info.size = len(data)
                target.addfile(info, io.BytesIO(data))
            info = tarfile.TarInfo(name)
            info.size = 3
            target.addfile(info, io.BytesIO(b"bad"))
        with pytest.raises(RestoreError) as exc:
            verify_archive(bad)
        assert exc.value.code == code


@pytest.mark.django_db(transaction=True)
def test_restore_rehearsal_server_history_and_media_match(tmp_path, settings):
    media_root = tmp_path / "media"
    (media_root / "logos").mkdir(parents=True)
    logo = media_root / "logos" / "server.png"
    logo.write_bytes(b"LOGO-DATA-123")
    storage_root = tmp_path / "backups"
    settings.MEDIA_ROOT = media_root
    settings.BACKUP_STORAGE_ROOT = storage_root

    admin = get_user_model().objects.create_user(
        username="admin",
        email="admin@example.com",
        password="pass-12345",
        role="admin",
    )
    server = Server.objects.create(
        slug="rehearsal",
        name="Rehearsal Server",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.PUBLISHED,
    )
    endpoint = Endpoint.objects.create(
        server=server,
        hostname="mc.example.com",
        port=25565,
        edition=Server.Edition.JAVA,
        is_primary=True,
    )
    checked_at = timezone.now() - timedelta(minutes=5)
    StatusSample.objects.create(
        endpoint=endpoint,
        checked_at=checked_at,
        availability=StatusSample.Availability.ONLINE,
        players_online=5,
        players_max=20,
    )
    AuditRecorder.record_event(
        admin.pk,
        "server.created.v1",
        "server",
        str(server.pk),
        "rehearsal-request",
        metadata_safe={"slug": server.slug},
    )
    job = BackupJob.objects.create(requester=admin)
    result = build_archive(job, now=timezone.now())
    verify_archive(result.archive_path)
    extracted = extract_archive(result.archive_path, tmp_path / "extracted")
    database_name = create_temporary_database()
    try:
        restore_database(extracted / "database.sql", database_name)
        db_params = {
            "host": connection.settings_dict.get("HOST") or "",
            "port": connection.settings_dict.get("PORT") or "",
            "user": connection.settings_dict.get("USER") or "",
            "password": connection.settings_dict.get("PASSWORD") or "",
            "dbname": database_name,
        }
        with psycopg.connect(**db_params) as restored:
            with restored.cursor() as cursor:
                cursor.execute(
                    "SELECT slug, name, edition, visibility FROM catalog_server WHERE id = %s",
                    [server.pk],
                )
                assert cursor.fetchone() == (
                    "rehearsal",
                    "Rehearsal Server",
                    "java",
                    "published",
                )
                cursor.execute(
                    "SELECT availability, players_online, players_max FROM monitoring_statussample "
                    "WHERE endpoint_id = %s",
                    [endpoint.pk],
                )
                assert cursor.fetchone() == ("online", 5, 20)
                cursor.execute(
                    "SELECT verb, target_type, target_id FROM audit_auditevent WHERE verb = %s",
                    ["server.created.v1"],
                )
                assert cursor.fetchone() == (
                    "server.created.v1",
                    "server",
                    str(server.pk),
                )
        restored_media = tmp_path / "restored_media"
        assert restore_media(extracted, restored_media) == 1
        restored_logo = restored_media / "logos" / "server.png"
        assert restored_logo.read_bytes() == logo.read_bytes()
    finally:
        drop_temporary_database(database_name)


def test_archive_error_codes():
    with pytest.raises(ArchiveError):
        build_archive(type("Job", (), {"pk": 1})(), storage_root="/tmp", now=datetime(2026, 1, 1))
