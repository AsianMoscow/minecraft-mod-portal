from datetime import UTC, datetime, timedelta, timezone

import pytest

from apps.catalog.models import Endpoint, Server
from apps.monitoring import reader
from apps.monitoring.models import StatusSample


def make_server(slug="reader-server", visibility=Server.Visibility.PUBLISHED):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=visibility,
    )


def make_endpoint(server, hostname="reader.example"):
    return Endpoint.objects.create(
        server=server,
        hostname=hostname,
        port=25565,
        edition=Server.Edition.JAVA,
        is_primary=True,
    )


def add_sample(
    endpoint,
    checked_at,
    *,
    availability=StatusSample.Availability.ONLINE,
    players_online=2,
    players_max=20,
    latency_ms=30,
    error_code=None,
):
    return StatusSample.objects.create(
        endpoint=endpoint,
        checked_at=checked_at,
        availability=availability,
        players_online=players_online,
        players_max=players_max,
        latency_ms=latency_ms,
        error_code=error_code,
    )


@pytest.mark.django_db
def test_latest_without_samples_is_unknown():
    server = make_server()
    make_endpoint(server)

    assert reader.latest(server.pk) is None


@pytest.mark.django_db
def test_latest_returns_newest_sample_across_endpoints_in_utc():
    server = make_server()
    old_endpoint = make_endpoint(server, "old.example")
    new_endpoint = make_endpoint(server, "new.example")
    older = datetime(2026, 12, 17, 10, 0, tzinfo=timezone(timedelta(hours=5)))
    newer = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    add_sample(old_endpoint, older, players_online=1)
    add_sample(new_endpoint, newer, players_online=7, players_max=30)

    status = reader.latest(server.pk)

    assert status is not None
    assert status.server_id == server.pk
    assert status.checked_at == newer
    assert status.players_online == 7
    assert status.players_max == 30


@pytest.mark.django_db
def test_latest_hides_unpublished_server():
    server = make_server(visibility=Server.Visibility.HIDDEN)
    endpoint = make_endpoint(server)
    add_sample(endpoint, datetime(2026, 12, 17, 12, 0, tzinfo=UTC))

    assert reader.latest(server.pk) is None


@pytest.mark.django_db
def test_latest_keeps_error_counts_null():
    server = make_server()
    endpoint = make_endpoint(server)
    add_sample(
        endpoint,
        datetime(2026, 12, 17, 12, 0, tzinfo=UTC),
        availability=StatusSample.Availability.ERROR,
        players_online=None,
        players_max=None,
        error_code="timeout",
    )

    status = reader.latest(server.pk)

    assert status is not None
    assert status.availability == StatusSample.Availability.ERROR
    assert status.players_online is None
    assert status.players_max is None
    assert status.error_code == "timeout"


@pytest.mark.django_db
def test_series_uses_half_open_interval_and_utc_timezone():
    server = make_server()
    endpoint = make_endpoint(server)
    start = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    end = datetime(2026, 12, 17, 12, 10, tzinfo=UTC)
    add_sample(endpoint, start - timedelta(seconds=1))
    add_sample(endpoint, start)
    add_sample(endpoint, end - timedelta(seconds=1))
    add_sample(endpoint, end)

    result = reader.series(
        server.pk,
        start.astimezone(timezone(timedelta(hours=3))),
        end.astimezone(timezone(timedelta(hours=3))),
        "5m",
    )

    assert [point.checked_at for point in result] == [
        start,
        end - timedelta(seconds=1),
    ]
    assert all(point.checked_at.utcoffset() == timedelta(0) for point in result)


@pytest.mark.django_db
def test_series_downsamples_each_bucket_to_latest_real_sample():
    server = make_server()
    endpoint = make_endpoint(server)
    bucket = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    add_sample(endpoint, bucket + timedelta(minutes=1), players_online=1)
    latest_in_bucket = bucket + timedelta(minutes=4, seconds=30)
    add_sample(endpoint, latest_in_bucket, players_online=5, players_max=25)
    next_bucket = bucket + timedelta(minutes=6)
    add_sample(endpoint, next_bucket, players_online=9)

    result = reader.series(
        server.pk,
        bucket,
        bucket + timedelta(minutes=10),
        "5m",
    )

    assert [(p.checked_at, p.players_online, p.players_max) for p in result] == [
        (latest_in_bucket, 5, 25),
        (next_bucket, 9, 20),
    ]


@pytest.mark.django_db
def test_series_does_not_invent_points_or_zero_for_errors():
    server = make_server()
    endpoint = make_endpoint(server)
    at = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    add_sample(
        endpoint,
        at,
        availability=StatusSample.Availability.ERROR,
        players_online=None,
        players_max=None,
        error_code="timeout",
    )

    result = reader.series(server.pk, at, at + timedelta(minutes=10), "5m")

    assert len(result) == 1
    assert result[0].players_online is None
    assert result[0].players_max is None


@pytest.mark.django_db
def test_series_aggregates_endpoints_of_only_requested_server():
    server = make_server("first")
    other = make_server("second")
    endpoint = make_endpoint(server, "first.example")
    other_endpoint = make_endpoint(other, "second.example")
    at = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    add_sample(endpoint, at, players_online=3)
    add_sample(other_endpoint, at + timedelta(minutes=1), players_online=99, players_max=100)

    result = reader.series(server.pk, at, at + timedelta(hours=1), "1h")

    assert len(result) == 1
    assert result[0].players_online == 3


@pytest.mark.django_db
def test_series_empty_and_invalid_arguments():
    server = make_server()
    make_endpoint(server)
    start = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    assert reader.series(server.pk, start, start + timedelta(hours=1), "6h") == ()

    with pytest.raises(ValueError):
        reader.series(server.pk, start.replace(tzinfo=None), start, "5m")
    with pytest.raises(ValueError):
        reader.series(server.pk, start, start, "5m")
    with pytest.raises(ValueError):
        reader.series(server.pk, start, start + timedelta(hours=1), "1d")
