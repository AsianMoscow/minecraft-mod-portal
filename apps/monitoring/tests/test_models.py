from datetime import UTC, datetime

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.catalog.models import Endpoint, Server
from apps.monitoring.models import StatusSample


def make_endpoint(slug="status-server"):
    server = Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.PUBLISHED,
    )
    return Endpoint.objects.create(
        server=server,
        hostname=f"{slug}.example",
        port=25565,
        edition=Server.Edition.JAVA,
        is_primary=True,
    )


@pytest.mark.django_db
def test_status_sample_defaults_to_unknown_with_nullable_values():
    endpoint = make_endpoint()

    sample = StatusSample.objects.create(endpoint=endpoint)

    assert sample.availability == StatusSample.Availability.UNKNOWN
    assert sample.players_online is None
    assert sample.players_max is None
    assert sample.latency_ms is None
    assert sample.error_code is None
    assert sample.checked_at.tzinfo is not None
    stored = StatusSample.objects.get(pk=sample.pk)
    assert stored.checked_at.utcoffset().total_seconds() == 0
    assert stored.checked_at.utcoffset() is not None


@pytest.mark.django_db
def test_unknown_status_is_not_the_same_as_zero_online():
    endpoint = make_endpoint()
    checked = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    unknown = StatusSample.objects.create(
        endpoint=endpoint,
        checked_at=checked,
        availability=StatusSample.Availability.UNKNOWN,
    )
    online_zero = StatusSample.objects.create(
        endpoint=endpoint,
        checked_at=checked,
        availability=StatusSample.Availability.ONLINE,
        players_online=0,
        players_max=20,
        latency_ms=35,
    )

    assert unknown.players_online is None
    assert online_zero.players_online == 0
    assert StatusSample.objects.filter(players_online__isnull=True).count() == 1
    assert StatusSample.objects.filter(players_online=0).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "kwargs",
    [
        {"availability": "offline", "players_online": 0, "players_max": 20},
        {"availability": "error", "players_online": 1, "players_max": 20},
        {"availability": "unknown", "players_online": 0, "players_max": 20},
        {"availability": "online", "players_online": 21, "players_max": 20},
        {"availability": "online", "players_online": -1, "players_max": 20},
        {"availability": "online", "players_online": 1, "players_max": -2},
        {"availability": "online", "latency_ms": -1},
        {"availability": "invalid"},
    ],
)
def test_status_sample_rejects_inconsistent_values(kwargs):
    endpoint = make_endpoint()
    sample = StatusSample(endpoint=endpoint, **kwargs)

    with pytest.raises(ValidationError):
        sample.full_clean()

    with pytest.raises(ValidationError):
        StatusSample.objects.create(endpoint=endpoint, **kwargs)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "availability,players_online,players_max",
    [
        ("offline", 1, 20),
        ("error", 0, 20),
        ("unknown", 1, None),
        ("online", 21, 20),
    ],
)
def test_status_sample_database_constraints_enforce_invariants(
    availability, players_online, players_max
):
    endpoint = make_endpoint()
    sample = StatusSample(
        endpoint=endpoint,
        availability=availability,
        players_online=players_online,
        players_max=players_max,
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        StatusSample.objects.bulk_create([sample])


@pytest.mark.django_db
def test_status_sample_has_endpoint_time_index():
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, StatusSample._meta.db_table)

    index = constraints["mon_sample_endpoint_time_idx"]
    assert index["index"] is True
    assert index["columns"] == ["endpoint_id", "checked_at"]


@pytest.mark.django_db
def test_status_sample_normalizes_error_code_and_orders_latest_first():
    endpoint = make_endpoint()
    older = StatusSample.objects.create(
        endpoint=endpoint,
        checked_at=datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
        error_code="  timeout  ",
    )
    newer = StatusSample.objects.create(
        endpoint=endpoint,
        checked_at=datetime(2026, 12, 17, 11, 0, tzinfo=UTC),
        error_code="   ",
    )

    assert older.error_code == "timeout"
    assert newer.error_code is None
    assert list(StatusSample.objects.values_list("pk", flat=True)) == [newer.pk, older.pk]
    assert timezone.is_aware(older.checked_at)
