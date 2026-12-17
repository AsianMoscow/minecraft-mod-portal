from datetime import UTC, datetime, timedelta

import pytest
from django.conf import settings

from apps.catalog.models import Endpoint, Server
from apps.monitoring import sampler, scheduler
from apps.monitoring.java import StatusSnapshot
from apps.monitoring.models import PollBackoff, StatusSample


def make_endpoint(slug="backoff-server"):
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


def snapshot(server_id, checked_at, availability=StatusSample.Availability.ONLINE):
    return StatusSnapshot(
        server_id=server_id,
        checked_at=checked_at,
        availability=availability,
        players_online=3 if availability == StatusSample.Availability.ONLINE else None,
        players_max=20 if availability == StatusSample.Availability.ONLINE else None,
        latency_ms=42,
    )


def test_backoff_retry_at_formula_and_cap():
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    base = settings.MONITORING_BACKOFF_BASE_SECONDS
    cap = settings.MONITORING_BACKOFF_MAX_SECONDS

    assert sampler.backoff_retry_at(0, now) == now
    assert sampler.backoff_retry_at(1, now) == now + timedelta(seconds=base)
    assert sampler.backoff_retry_at(2, now) == now + timedelta(seconds=base * 2)
    # Кап: после превышения максимума время не растёт дальше.
    huge = sampler.backoff_retry_at(100, now)
    assert huge == now + timedelta(seconds=cap)
    assert sampler.backoff_retry_at(101, now) == huge


@pytest.mark.django_db
def test_offline_increments_backoff_and_online_resets_it():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    def offline_ping(server_id, host, port, *, now):
        return snapshot(
            server_id, now(), availability=StatusSample.Availability.OFFLINE
        )

    sampler.check_endpoint(endpoint.pk, now=now, ping_java_func=offline_ping)
    backoff = PollBackoff.objects.get(endpoint=endpoint)
    assert backoff.consecutive_failures == 1
    assert backoff.retry_at == sampler.backoff_retry_at(1, now)

    # Второй сбой в следующем окне увеличивает счётчик.
    later = now + timedelta(minutes=5)
    sampler.check_endpoint(endpoint.pk, now=later, ping_java_func=offline_ping)
    backoff.refresh_from_db()
    assert backoff.consecutive_failures == 2
    assert backoff.retry_at == sampler.backoff_retry_at(2, later)

    # Успешный опрос сбрасывает backoff.
    success_now = later + timedelta(minutes=5)

    def online_ping(server_id, host, port, *, now):
        return snapshot(server_id, now())

    sampler.check_endpoint(endpoint.pk, now=success_now, ping_java_func=online_ping)
    assert not PollBackoff.objects.filter(endpoint=endpoint).exists()


@pytest.mark.django_db
def test_error_creates_backoff_with_retry_at():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    def error_ping(server_id, host, port, *, now):
        return snapshot(
            server_id, now(), availability=StatusSample.Availability.ERROR
        )

    sampler.check_endpoint(endpoint.pk, now=now, ping_java_func=error_ping)
    backoff = PollBackoff.objects.get(endpoint=endpoint)
    assert backoff.consecutive_failures == 1
    assert backoff.retry_at is not None


@pytest.mark.django_db
def test_backed_off_endpoint_is_not_due_for_dispatch():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    PollBackoff.objects.create(
        endpoint=endpoint,
        consecutive_failures=1,
        retry_at=now + timedelta(minutes=10),
    )

    due = list(scheduler.due_endpoints(now).values_list("pk", flat=True))
    assert endpoint.pk not in due
    assert scheduler.dispatch_due_endpoints(now, enqueue=lambda _: None) == []

    # Когда backoff истёк, endpoint снова становится due.
    future = now + timedelta(minutes=11)
    due_after = list(scheduler.due_endpoints(future).values_list("pk", flat=True))
    assert endpoint.pk in due_after
