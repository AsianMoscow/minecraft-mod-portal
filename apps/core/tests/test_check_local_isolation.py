import os
from pathlib import Path

import pytest
from redis import Redis

from config.celery import app


@pytest.mark.skipif("MMP_LOCAL_TEST_ROOT" not in os.environ, reason="check-local.sh only")
def test_local_services_are_private(db, settings):
    from django.db import connection

    root = Path(os.environ["MMP_LOCAL_TEST_ROOT"])
    assert root.name.startswith("mmp-local-check.")
    assert root.stat().st_mode & 0o077 == 0
    for path in (root / "media", root / "backups"):
        assert path.is_dir() and not path.is_symlink()
    assert settings.MEDIA_ROOT == root / "media"
    assert settings.BACKUP_STORAGE_ROOT == root / "backups"
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_setting('port'), inet_server_addr()")
        name, port, address = cursor.fetchone()
        assert name == "test_" + os.environ["PGDATABASE"]
        assert port == os.environ["PGPORT"]
        assert str(address) in {"None", "127.0.0.1", "::1"}

    socket = root / "redis.sock"
    assert socket.is_socket()
    assert os.environ["REDIS_URL"] == f"unix://{socket}"
    assert app.conf.task_always_eager
    assert app.conf.broker_read_url == app.conf.broker_write_url == (
        f"redis+socket://{socket}?virtual_host=1"
    )
    assert app.conf.result_backend == f"redis+socket://{socket}?virtual_host=2"
    with Redis.from_url(os.environ["REDIS_URL"]) as cache, app.connection() as broker:
        for index, client in enumerate((cache, broker.default_channel.client, app.backend.client)):
            assert client.ping()
            client.set("local-isolation", index, ex=60)
            with Redis(unix_socket_path=str(socket), db=index) as probe:
                assert probe.get("local-isolation") == str(index).encode()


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
