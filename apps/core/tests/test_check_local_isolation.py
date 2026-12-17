from pathlib import Path


def test_check_local_clears_and_overrides_external_service_configuration():
    script = (Path(__file__).resolve().parents[3] / "scripts" / "check-local.sh").read_text()
    for name in (
        "CELERY_BROKER_URL",
        "CELERY_RESULT_BACKEND",
        "CELERY_TASK_ALWAYS_EAGER",
        "MEDIA_ROOT",
        "BACKUP_STORAGE_ROOT",
    ):
        assert name in script
    assert 'export CELERY_BROKER_URL="redis+socket://$tmpdir/redis.sock' in script
    assert 'export CELERY_RESULT_BACKEND="redis+socket://$tmpdir/redis.sock' in script
    assert "export CELERY_TASK_ALWAYS_EAGER=1" in script
    assert 'export MEDIA_ROOT="$tmpdir/media"' in script
    assert 'export BACKUP_STORAGE_ROOT="$tmpdir/backups"' in script
