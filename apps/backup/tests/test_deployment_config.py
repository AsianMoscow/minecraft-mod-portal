from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_image_has_pg_tools_and_private_storage_permissions():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "postgresql-client-16" in dockerfile
    assert "/app/.private" in dockerfile


def test_web_and_worker_share_media_and_backup_volumes():
    for name in ("compose.dev.yaml", "compose.prod.yaml"):
        text = (ROOT / name).read_text()
        assert "backup_storage:/app/.private/backups" in text
        assert text.count("backup_storage:/app/.private/backups") == 2
        assert "media:/app/media" in text or "../media:/app/media" in text
