import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from django.db import IntegrityError, connections, transaction

from apps.catalog.models import Endpoint, Server
from apps.monitoring import sampler
from apps.monitoring.java import StatusSnapshot, ping_java
from apps.monitoring.models import StatusSample
from apps.monitoring.tasks import check_endpoint_task


def make_endpoint(slug="sample-server", edition=Server.Edition.JAVA):
    server = Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=edition,
        visibility=Server.Visibility.PUBLISHED,
    )
    return Endpoint.objects.create(
        server=server,
        hostname=f"{slug}.example",
        port=25565 if edition == Server.Edition.JAVA else 19132,
        edition=edition,
        is_primary=True,
    )


def snapshot(server_id, checked_at, **overrides):
    values = {
        "server_id": server_id,
        "checked_at": checked_at,
        "availability": StatusSample.Availability.ONLINE,
        "players_online": 3,
        "players_max": 20,
        "latency_ms": 42,
    }
    values.update(overrides)
    return StatusSnapshot(**values)


@pytest.mark.django_db
def test_repeated_job_same_window_writes_one_sample_and_does_not_ping_twice():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 3, 45, tzinfo=UTC)
    calls = []

    def fake_ping(server_id, host, port, *, now):
        calls.append((server_id, host, port))
        return snapshot(server_id, now())

    first = sampler.check_endpoint(endpoint.pk, now=now, ping_java_func=fake_ping)
    second = sampler.check_endpoint(
        endpoint.pk, now=now + timedelta(minutes=1), ping_java_func=fake_ping
    )

    assert first == second
    assert len(calls) == 1
    assert StatusSample.objects.filter(endpoint=endpoint).count() == 1
    sample = StatusSample.objects.get(endpoint=endpoint)
    assert sample.window_start == datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    assert sample.checked_at == now
    assert sample.availability == StatusSample.Availability.ONLINE
    assert sample.players_online == 3


@pytest.mark.django_db(transaction=True)
def test_concurrent_poll_same_window_pings_once():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    pings = []
    a_in_ping = threading.Event()
    release_a = threading.Event()

    def fake_ping(server_id, host, port, *, now):
        pings.append((server_id, host, port))
        a_in_ping.set()
        release_a.wait(timeout=10)
        return snapshot(server_id, now())

    def run():
        try:
            return sampler.check_endpoint(
                endpoint.pk, now=now, ping_java_func=fake_ping
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run)
        assert a_in_ping.wait(timeout=10), "первый поток не вошёл в ping"
        second = pool.submit(run)
        time.sleep(0.5)
        release_a.set()
        first_result = first.result(timeout=10)
        second_result = second.result(timeout=10)

    assert len(pings) == 1
    assert StatusSample.objects.filter(endpoint=endpoint).count() == 1
    assert first_result.availability == StatusSample.Availability.ONLINE
    assert second_result == first_result


@pytest.mark.django_db
def test_next_window_creates_new_sample():
    endpoint = make_endpoint()
    first_now = datetime(2026, 12, 17, 12, 4, 59, tzinfo=UTC)
    second_now = datetime(2026, 12, 17, 12, 5, tzinfo=UTC)
    calls = []

    def fake_ping(server_id, host, port, *, now):
        calls.append(now())
        return snapshot(server_id, now())

    sampler.check_endpoint(endpoint.pk, now=first_now, ping_java_func=fake_ping)
    sampler.check_endpoint(endpoint.pk, now=second_now, ping_java_func=fake_ping)

    assert len(calls) == 2
    assert StatusSample.objects.filter(endpoint=endpoint).count() == 2
    windows = list(
        StatusSample.objects.filter(endpoint=endpoint)
        .order_by("window_start")
        .values_list("window_start", flat=True)
    )
    assert windows == [
        datetime(2026, 12, 17, 12, 0, tzinfo=UTC),
        datetime(2026, 12, 17, 12, 5, tzinfo=UTC),
    ]


@pytest.mark.django_db
def test_unique_window_constraint_rejects_duplicate_sample():
    endpoint = make_endpoint()
    window = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    StatusSample.objects.create(endpoint=endpoint, window_start=window)
    duplicate = StatusSample(endpoint=endpoint, window_start=window)

    with pytest.raises(IntegrityError), transaction.atomic():
        duplicate.save()


@pytest.mark.django_db
def test_bedrock_endpoint_uses_bedrock_adapter():
    endpoint = make_endpoint(slug="bedrock-sample", edition=Server.Edition.BEDROCK)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    called = []

    def fake_bedrock(server_id, host, port, *, now):
        called.append((server_id, host, port))
        return snapshot(server_id, now(), players_online=0, players_max=0)

    def unexpected_java(*args, **kwargs):
        raise AssertionError("Java adapter must not be used for bedrock endpoint")

    result = sampler.check_endpoint(
        endpoint.pk,
        now=now,
        ping_java_func=unexpected_java,
        ping_bedrock_func=fake_bedrock,
    )

    assert called == [(endpoint.server_id, "bedrock-sample.example", 19132)]
    assert result.availability == StatusSample.Availability.ONLINE
    assert result.players_online == 0
    sample = StatusSample.objects.get(endpoint=endpoint)
    assert sample.players_online == 0
    assert sample.window_start == now


@pytest.mark.django_db
def test_timeout_is_stored_as_error_with_null_counts(public_dns):
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    def timeout_connector(*args, **kwargs):
        raise TimeoutError("timed out")

    def fake_java(server_id, host, port, *, now):
        return ping_java(
            server_id,
            host,
            port,
            connector=timeout_connector,
            srv_lookup=lambda *_: None,
            now=now,
        )

    result = sampler.check_endpoint(
        endpoint.pk, now=now, ping_java_func=fake_java, ping_bedrock_func=None
    )

    assert result.availability == StatusSample.Availability.ERROR
    assert result.error_code == "timeout"
    assert result.players_online is None
    assert result.players_max is None
    sample = StatusSample.objects.get(endpoint=endpoint)
    assert sample.availability == StatusSample.Availability.ERROR
    assert sample.error_code == "timeout"
    assert sample.players_online is None
    assert sample.players_max is None


@pytest.mark.django_db
def test_invalid_response_is_stored_as_malformed_error(public_dns):
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    class BadSocket:
        def settimeout(self, value):
            pass

        def sendall(self, data):
            pass

        def recv(self, size):
            # varint length 1, затем неизвестный packet id
            return b"\x01" if size == 1 else b"\x01"

        def close(self):
            pass

    def fake_java(server_id, host, port, *, now):
        return ping_java(
            server_id,
            host,
            port,
            connector=lambda *args, **kwargs: BadSocket(),
            srv_lookup=lambda *_: None,
            now=now,
        )

    result = sampler.check_endpoint(
        endpoint.pk, now=now, ping_java_func=fake_java, ping_bedrock_func=None
    )

    assert result.availability == StatusSample.Availability.ERROR
    assert result.error_code == "malformed_response"
    sample = StatusSample.objects.get(endpoint=endpoint)
    assert sample.error_code == "malformed_response"
    assert sample.players_online is None


@pytest.mark.django_db
def test_celery_task_returns_serializable_snapshot_and_handles_missing_endpoint():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    def fake_ping(server_id, host, port, *, now):
        return snapshot(server_id, now())

    original = sampler.ping_java
    sampler.ping_java = fake_ping
    try:
        result = check_endpoint_task.run(endpoint.pk, now.isoformat())
        assert result["availability"] == "online"
        assert result["checked_at"] == now.isoformat()
        assert check_endpoint_task.run(999999, now.isoformat()) is None
    finally:
        sampler.ping_java = original
