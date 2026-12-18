"""Проверка архива и автоматизированная репетиция восстановления в dev/test."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from uuid import uuid4

import psycopg
from django.conf import settings
from django.db import connections
from psycopg import sql

from apps.backup.archive import DB_FORMAT, MANIFEST_VERSION

CHUNK_SIZE = 1024 * 1024


class RestoreError(Exception):
    """Безопасная ошибка проверки/восстановления с машинным кодом."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_member_name(name: str) -> None:
    if not name or "\\" in name or "\x00" in name:
        raise RestoreError("unsafe_path")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise RestoreError("unsafe_path")
    text = path.as_posix()
    if text != name:
        raise RestoreError("unsafe_path")
    if text in {"database.sql", "manifest.json"}:
        return
    if text.startswith("media/") and len(path.parts) >= 2:
        return
    raise RestoreError("unexpected_member")


def verify_archive(archive_path: str | Path) -> dict:
    """Проверить tar.gz: пути, manifest, размеры и SHA-256 каждого файла."""
    path = Path(archive_path)
    if not path.is_file():
        raise RestoreError("archive_missing")
    try:
        with tarfile.open(path, "r:gz") as archive:
            members: dict[str, tarfile.TarInfo] = {}
            for member in archive.getmembers():
                if member.isdir():
                    continue
                if not member.isfile():
                    raise RestoreError("unsafe_path")
                _validate_member_name(member.name)
                if member.name in members:
                    raise RestoreError("unexpected_member")
                members[member.name] = member
            if "manifest.json" not in members:
                raise RestoreError("manifest_invalid")
            manifest_file = archive.extractfile(members["manifest.json"])
            if manifest_file is None:
                raise RestoreError("manifest_invalid")
            try:
                manifest = json.loads(manifest_file.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise RestoreError("manifest_invalid") from exc
            if not isinstance(manifest, dict):
                raise RestoreError("manifest_invalid")
            if (
                manifest.get("manifest_version") != MANIFEST_VERSION
                or manifest.get("db_format") != DB_FORMAT
            ):
                raise RestoreError("manifest_invalid")
            entries = manifest.get("files")
            if not isinstance(entries, list):
                raise RestoreError("manifest_invalid")
            planned: dict[str, dict] = {}
            for entry in entries:
                if not isinstance(entry, dict):
                    raise RestoreError("manifest_invalid")
                member_name = entry.get("path")
                sha256 = entry.get("sha256")
                size_bytes = entry.get("size_bytes")
                if (
                    not isinstance(member_name, str)
                    or not isinstance(sha256, str)
                    or len(sha256) != 64
                    or any(c not in "0123456789abcdef" for c in sha256)
                    or not isinstance(size_bytes, int)
                    or isinstance(size_bytes, bool)
                    or size_bytes < 0
                ):
                    raise RestoreError("manifest_invalid")
                _validate_member_name(member_name)
                if member_name in planned or member_name == "manifest.json":
                    raise RestoreError("manifest_invalid")
                planned[member_name] = entry
            actual = set(members) - {"manifest.json"}
            if actual != set(planned):
                if set(planned) - actual:
                    raise RestoreError("member_missing")
                raise RestoreError("unexpected_member")
            for member_name, entry in planned.items():
                member = members[member_name]
                if member.size != entry["size_bytes"]:
                    raise RestoreError("checksum_mismatch")
                handle = archive.extractfile(member)
                if handle is None:
                    raise RestoreError("checksum_mismatch")
                digest = hashlib.sha256()
                while chunk := handle.read(CHUNK_SIZE):
                    digest.update(chunk)
                if digest.hexdigest() != entry["sha256"]:
                    raise RestoreError("checksum_mismatch")
            return manifest
    except RestoreError:
        raise
    except (tarfile.TarError, OSError) as exc:
        raise RestoreError("invalid_archive") from exc


def extract_archive(archive_path: str | Path, destination: str | Path) -> Path:
    """Проверить и безопасно распаковать архив в пустой каталог."""
    manifest = verify_archive(archive_path)
    dest = Path(destination)
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                if member.isdir():
                    continue
                _validate_member_name(member.name)
                target = (dest / member.name).resolve()
                if dest.resolve() not in target.parents:
                    raise RestoreError("unsafe_path")
                target.parent.mkdir(parents=True, exist_ok=True)
                handle = archive.extractfile(member)
                if handle is None:
                    raise RestoreError("invalid_archive")
                with target.open("wb") as out:
                    shutil.copyfileobj(handle, out)
                os.chmod(target, 0o600)
        verify_extracted(dest, manifest)
        return dest
    except RestoreError:
        raise
    except (tarfile.TarError, OSError) as exc:
        raise RestoreError("invalid_archive") from exc


def verify_extracted(extracted_root: str | Path, manifest: dict) -> None:
    root = Path(extracted_root)
    for entry in manifest["files"]:
        file_path = root / entry["path"]
        if not file_path.is_file():
            raise RestoreError("member_missing")
        if file_path.stat().st_size != entry["size_bytes"]:
            raise RestoreError("checksum_mismatch")
        if _sha256_file(file_path) != entry["sha256"]:
            raise RestoreError("checksum_mismatch")


def restore_media(extracted_root: str | Path, media_root: str | Path) -> int:
    """Скопировать media/** из распакованного архива в целевой MEDIA_ROOT."""
    source_root = Path(extracted_root) / "media"
    dest_root = Path(media_root)
    dest_root.mkdir(parents=True, exist_ok=True)
    count = 0
    if not source_root.exists():
        return count
    for source in sorted(source_root.rglob("*")):
        if not source.is_file() or source.is_symlink():
            continue
        relative = source.relative_to(source_root)
        target = (dest_root / relative).resolve()
        if dest_root.resolve() not in target.parents:
            raise RestoreError("unsafe_path")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        os.chmod(target, 0o600)
        count += 1
    return count


def _db_params() -> dict[str, str]:
    raw = connections["default"].settings_dict
    params: dict[str, str] = {}
    for key, pg_key in (
        ("HOST", "host"),
        ("PORT", "port"),
        ("USER", "user"),
        ("PASSWORD", "password"),
    ):
        value = raw.get(key)
        if value:
            params[pg_key] = str(value)
    return params


def create_temporary_database(name: str | None = None) -> str:
    """Создать отдельную пустую БД для репетиции восстановления."""
    db_name = name or f"restore_rehearsal_{uuid4().hex[:10]}"
    if not db_name.replace("_", "").isalnum() or len(db_name) > 63:
        raise RestoreError("invalid_database_name")
    try:
        with psycopg.connect(dbname="postgres", autocommit=True, **_db_params()) as connection:
            connection.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name))
            )
    except psycopg.Error as exc:
        raise RestoreError("create_database_failed") from exc
    return db_name


def drop_temporary_database(name: str) -> None:
    try:
        with psycopg.connect(dbname="postgres", autocommit=True, **_db_params()) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
    except psycopg.Error as exc:
        raise RestoreError("drop_database_failed") from exc


def restore_database(sql_path: str | Path, database_name: str) -> None:
    """Восстановить plain SQL dump в указанную отдельную БД через psql."""
    raw = connections["default"].settings_dict
    env = os.environ.copy()
    for key, pg_key in (
        ("HOST", "PGHOST"),
        ("PORT", "PGPORT"),
        ("USER", "PGUSER"),
        ("PASSWORD", "PGPASSWORD"),
    ):
        value = raw.get(key)
        if value:
            env[pg_key] = str(value)
    env["PGDATABASE"] = database_name
    timeout = int(getattr(settings, "BACKUP_RESTORE_TIMEOUT_SECONDS", 600))
    try:
        completed = subprocess.run(
            [
                "psql",
                "--no-psqlrc",
                "--set",
                "ON_ERROR_STOP=1",
                "--file",
                str(sql_path),
            ],
            env=env,
            check=False,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise RestoreError("restore_timeout") from exc
    except OSError as exc:
        raise RestoreError("restore_unavailable") from exc
    if completed.returncode != 0:
        raise RestoreError(f"restore_failed: {completed.stderr[-2000:]}")
