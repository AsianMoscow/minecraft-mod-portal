from datetime import UTC, datetime, timedelta

import pytest
from django.conf import settings
from django.utils import timezone as django_timezone

from apps.catalog.models import Endpoint, Server
from apps.monitoring import sampler, scheduler
from apps.monitoring.java import StatusSnapshot
from apps.monitoring.models import CheckDispatch, StatusSample
from apps.monitoring.tasks import dispatch_due_endpoints_task


def make_endpoint(
    slug="scheduled-server",
    visibility=Server.Visibility.PUBLISHED,
    edition=Server.Edition.JAVA,
):
    server = Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=edition,
        visibility=visibility,
    )
    return Endpoint.objects.create(
        server=server,
        hostname=f"{slug}.example",
        port=25566 if edition == Server.Edition.JAVA else 19132,
        edition=edition,
        is_primary=True,
    )


def fake_snapshot(server_id, checked_at):
    return StatusSnapshot(
        server_id=server_id,
        checked_at=checked_at,
        availability=StatusSample.Availability.ONLINE,
        players_online=2,
        players_max=20,
        latency_ms=15,
    )


@pytest.mark.django_db
def test_five_minute_windows_no_double_poll_even_after_restart():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, 10, tzinfo=UTC)
    enqueued = []
    pings = []

    def fake_ping(server_id, host, port, *, now):
        pings.append(django_timezone.now())
        return fake_snapshot(server_id, now())

    def run_scheduler(moment):
        def enqueue(endpoint_id):
            enqueued.append(endpoint_id)
            sampler.check_endpoint(
                endpoint_id, now=moment, ping_java_func=fake_ping
            )

        return scheduler.dispatch_due_endpoints(moment, enqueue=enqueue)

    first = run_scheduler(now)
    second = run_scheduler(now + timedelta(minutes=4))
    # Рестарт планировщика: новый вызов без персистентного состояния.
    after_restart = run_scheduler(now + timedelta(minutes=4, seconds=40))
    next_window = run_scheduler(now + timedelta(minutes=5))

    assert first == [endpoint.pk]
    assert second == []
    assert after_restart == []
    assert next_window == [endpoint.pk]
    assert enqueued == [endpoint.pk, endpoint.pk]
    assert len(pings) == 2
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
def test_repeated_dispatch_before_worker_sample_does_not_enqueue_twice():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, 10, tzinfo=UTC)
    enqueued = []

    first = scheduler.dispatch_due_endpoints(now, enqueue=enqueued.append)
    second = scheduler.dispatch_due_endpoints(
        now + timedelta(minutes=2), enqueue=enqueued.append
    )

    assert first == [endpoint.pk]
    assert second == []
    assert enqueued == [endpoint.pk]
    assert CheckDispatch.objects.filter(endpoint=endpoint).count() == 1


@pytest.mark.django_db
def test_enqueue_failure_releases_dispatch_marker_for_retry():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    def failing_enqueue(endpoint_id):
        raise RuntimeError("broker unavailable")

    with pytest.raises(RuntimeError, match="broker unavailable"):
        scheduler.dispatch_due_endpoints(now, enqueue=failing_enqueue)
    assert not CheckDispatch.objects.filter(endpoint=endpoint).exists()

    enqueued = []
    assert scheduler.dispatch_due_endpoints(now, enqueue=enqueued.append) == [endpoint.pk]
    assert enqueued == [endpoint.pk]


@pytest.mark.django_db
def test_only_published_servers_are_scheduled():
    published = make_endpoint("published")
    make_endpoint("hidden", visibility=Server.Visibility.HIDDEN)
    make_endpoint("archived", visibility=Server.Visibility.ARCHIVED)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)

    assert scheduler.dispatch_due_endpoints(now, enqueue=lambda _: None) == [
        published.pk
    ]


@pytest.mark.django_db
def test_endpoint_with_sample_in_window_is_not_dispatched():
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    StatusSample.objects.create(
        endpoint=endpoint,
        window_start=sampler.window_start_for(now),
        checked_at=now,
        availability=StatusSample.Availability.ONLINE,
        players_online=0,
        players_max=10,
    )
    enqueued = []

    result = scheduler.dispatch_due_endpoints(now, enqueue=enqueued.append)

    assert result == []
    assert enqueued == []


@pytest.mark.django_db
def test_scheduler_task_and_beat_schedule_are_configured(monkeypatch):
    endpoint = make_endpoint()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    entry = settings.CELERY_BEAT_SCHEDULE["monitoring-dispatch-due"]
    monkeypatch.setattr(
        "apps.monitoring.tasks.check_endpoint_task.delay", lambda *args, **kwargs: None
    )

    assert entry["task"] == "monitoring.dispatch_due_endpoints"
    assert entry["schedule"] == 300
    assert dispatch_due_endpoints_task.run(now.isoformat()) == [endpoint.pk]
    assert dispatch_due_endpoints_task.run((now + timedelta(minutes=1)).isoformat()) == []


def test_check_endpoint_task_has_rate_limit():
    from apps.monitoring.tasks import check_endpoint_task

    assert check_endpoint_task.rate_limit == settings.MONITORING_CHECK_RATE_LIMIT
    assert settings.MONITORING_CHECK_RATE_LIMIT == "12/m"
