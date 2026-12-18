"""Сборка защищённого архива резервной копии из pg_dump, media и manifest."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings
from django.db import connections

MANIFEST_VERSION = "1"
DB_FORMAT = "postgresql-plain"
CHUNK_SIZE = 1024 * 1024


class ArchiveError(Exception):
    """Безопасная ошибка сборки архива с машинным кодом."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ArchiveResult:
    archive_path: Path
    sha256: str
    size_bytes: int


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def default_database_dumper(output_path: str | Path) -> None:
    """Сделать логический дамп PostgreSQL в формате plain без пароля в argv."""
    db = connections["default"].settings_dict
    env = os.environ.copy()
    for key, pg_key in (
        ("HOST", "PGHOST"),
        ("PORT", "PGPORT"),
        ("USER", "PGUSER"),
        ("PASSWORD", "PGPASSWORD"),
        ("NAME", "PGDATABASE"),
    ):
        value = db.get(key)
        if value:
            env[pg_key] = str(value)
    timeout = int(getattr(settings, "BACKUP_DUMP_TIMEOUT_SECONDS", 300))
    command = [
        "pg_dump",
        "--format=plain",
        "--no-owner",
        "--no-privileges",
        "--file",
        str(output_path),
    ]
    try:
        completed = subprocess.run(
            command,
            env=env,
            check=False,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ArchiveError("dump_timeout") from exc
    except OSError as exc:
        raise ArchiveError("dump_unavailable") from exc
    if completed.returncode != 0:
        raise ArchiveError("dump_failed")


def _media_entries(media_root: Path) -> list[tuple[str, Path]]:
    if not media_root.exists():
        return []
    entries: list[tuple[str, Path]] = []
    for path in sorted(media_root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name == ".env" or path.name.startswith(".env."):
            continue
        relative = path.relative_to(media_root).as_posix()
        entries.append((f"media/{relative}", path))
    return entries


def _add_file(archive: tarfile.TarFile, arcname: str, source: Path, mtime: float) -> None:
    info = archive.gettarinfo(str(source), arcname=arcname)
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mode = 0o600
    info.mtime = int(mtime)
    with source.open("rb") as handle:
        archive.addfile(info, handle)


def build_archive(
    job,
    *,
    storage_root: str | Path | None = None,
    media_root: str | Path | None = None,
    database_dumper=None,
    now: datetime | None = None,
) -> ArchiveResult:
    """Собрать один tar.gz: database.sql, media/**, manifest.json с SHA-256."""
    if storage_root is not None:
        root = Path(storage_root)
    else:
        default_root = Path(settings.BASE_DIR) / ".private" / "backups"
        root = Path(getattr(settings, "BACKUP_STORAGE_ROOT", default_root))
    media = Path(media_root if media_root is not None else settings.MEDIA_ROOT)
    dumper = database_dumper or default_database_dumper
    if now is None:
        now = datetime.now(UTC)
    elif now.tzinfo is None or now.utcoffset() is None:
        raise ArchiveError("invalid_now")
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    workdir = Path(tempfile.mkdtemp(prefix=f"backup-{job.pk}-", dir=root))
    try:
        dump_path = workdir / "database.sql"
        try:
            dumper(dump_path)
        except ArchiveError:
            raise
        except Exception as exc:  # noqa: BLE001 - наружу только безопасный код
            raise ArchiveError("dump_failed") from exc
        if not dump_path.exists() or not dump_path.is_file():
            raise ArchiveError("dump_missing")

        # Снимок входных файлов: manifest и tar читают одни и те же байты.
        snapshot = workdir / "snapshot"
        snapshot.mkdir(mode=0o700)
        snapshot_db = snapshot / "database.sql"
        shutil.copyfile(dump_path, snapshot_db)
        files: list[tuple[str, Path]] = [("database.sql", snapshot_db)]
        for arcname, source in _media_entries(media):
            target = snapshot / arcname
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            files.append((arcname, target))
        manifest_files = []
        for arcname, source in files:
            manifest_files.append(
                {
                    "path": arcname,
                    "sha256": _sha256_file(source),
                    "size_bytes": source.stat().st_size,
                }
            )
        manifest = {
            "manifest_version": MANIFEST_VERSION,
            "app_version": str(getattr(settings, "APP_VERSION", "0.1.0")),
            "db_format": DB_FORMAT,
            "created_at": now.astimezone(UTC).isoformat(),
            "files": manifest_files,
        }
        manifest_path = workdir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        archive_tmp = workdir / "archive.tar.gz"
        mtime = now.timestamp()
        with tarfile.open(archive_tmp, "w:gz") as archive:
            for arcname, source in files:
                _add_file(archive, arcname, source, mtime)
            _add_file(archive, "manifest.json", manifest_path, mtime)
        final_name = f"backup-{job.pk}-{now.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}.tar.gz"
        final_path = root / final_name
        shutil.move(str(archive_tmp), final_path)
        os.chmod(final_path, 0o600)
        return ArchiveResult(
            archive_path=final_path,
            sha256=_sha256_file(final_path),
            size_bytes=final_path.stat().st_size,
        )
    except ArchiveError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ArchiveError("archive_failed") from exc
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
