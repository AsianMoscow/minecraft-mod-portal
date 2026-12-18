from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from django.conf import settings

from apps.catalog.models import Server
from apps.crawler.models import CrawlRun, CrawlSource
from apps.crawler.scheduler import (
    default_slot_for_source,
    next_run_for_source,
    schedule_due,
)
from apps.crawler.tasks import schedule_due_task


def make_server(slug="crawler-scheduler-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


def make_source(server, index=0, **kwargs):
    defaults = {
        "server": server,
        "url": f"https://example.com/source-{index}",
        "is_approved": True,
        "enabled": True,
    }
    defaults.update(kwargs)
    return CrawlSource.objects.create(**defaults)


@pytest.mark.django_db
def test_schedule_due_assigns_stable_slot_and_next_run():
    server = make_server()
    source = make_source(server)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    enqueued = []

    dispatched = schedule_due(now, enqueue=enqueued.append)
    source.refresh_from_db()

    assert dispatched == []
    assert enqueued == []
    assert source.schedule_slot == default_slot_for_source(source.pk)
    assert now <= source.next_due_at < now + timedelta(days=1)
    first_due = source.next_due_at

    schedule_due(now + timedelta(minutes=1), enqueue=enqueued.append)
    source.refresh_from_db()
    assert source.schedule_slot == default_slot_for_source(source.pk)
    assert source.next_due_at == first_due


@pytest.mark.django_db
def test_schedule_due_dispatches_once_and_moves_to_next_day():
    server = make_server()
    now = datetime(2026, 12, 17, 12, 5, tzinfo=UTC)
    source = make_source(server, schedule_slot=144, next_due_at=now)
    enqueued = []

    dispatched = schedule_due(now, enqueue=enqueued.append)
    source.refresh_from_db()

    assert len(dispatched) == 1
    assert enqueued == [dispatched[0].pk]
    assert dispatched[0].source_id == source.pk
    assert dispatched[0].outcome == CrawlRun.Outcome.QUEUED
    assert source.next_due_at > now
    assert source.next_due_at == next_run_for_source(source, now)
    assert now + timedelta(hours=23) < source.next_due_at <= now + timedelta(days=1)

    again = schedule_due(now + timedelta(minutes=5), enqueue=enqueued.append)
    assert again == []
    assert enqueued == [dispatched[0].pk]


@pytest.mark.django_db
def test_schedule_due_skips_ineligible_disallowed_and_backoff_sources():
    server = make_server()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    unapproved = make_source(server, 1, is_approved=False)
    disabled = make_source(server, 2, enabled=False)
    disallowed = make_source(
        server,
        3,
        robots_state=CrawlSource.RobotsState.DISALLOWED,
        schedule_slot=1,
        next_due_at=now,
    )
    backoff = make_source(
        server,
        4,
        schedule_slot=2,
        next_due_at=now,
        backoff_until=now + timedelta(hours=1),
    )
    enqueued = []

    assert schedule_due(now, enqueue=enqueued.append) == []
    for source in (unapproved, disabled, disallowed, backoff):
        source.refresh_from_db()
    assert unapproved.schedule_slot is None
    assert disabled.schedule_slot is None
    assert backoff.next_due_at == now
    assert not CrawlRun.objects.exists()

    later = now + timedelta(hours=1)
    dispatched = schedule_due(later, enqueue=enqueued.append)
    assert [run.source_id for run in dispatched] == [backoff.pk]
    backoff.refresh_from_db()
    assert backoff.next_due_at > later


@pytest.mark.django_db
def test_schedule_due_does_not_advance_if_enqueue_fails():
    server = make_server()
    now = datetime(2026, 12, 17, 12, 5, tzinfo=UTC)
    source = make_source(server, schedule_slot=144, next_due_at=now)

    def fail(_run_id):
        raise RuntimeError("broker down")

    with pytest.raises(RuntimeError, match="broker down"):
        schedule_due(now, enqueue=fail)
    source.refresh_from_db()
    assert source.next_due_at == now
    assert not CrawlRun.objects.exists()


@pytest.mark.django_db
def test_fake_clock_100_sources_spread_across_day_without_peaks():
    server = make_server()
    start = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
    sources = [make_source(server, index) for index in range(100)]
    enqueued = []

    schedule_due(start, enqueue=enqueued.append)
    sources = list(CrawlSource.objects.filter(pk__in=[s.pk for s in sources]))
    slots = [source.schedule_slot for source in sources]
    assert None not in slots
    assert len(set(slots)) == 100
    assert all(start < source.next_due_at < start + timedelta(days=1) for source in sources)

    current = start
    for _ in range(288):
        current += timedelta(minutes=5)
        schedule_due(current, enqueue=enqueued.append)

    runs = list(CrawlRun.objects.filter(source_id__in=[s.pk for s in sources]))
    assert len(runs) == 100
    assert len({run.source_id for run in runs}) == 100
    assert len(enqueued) == 100
    hours = Counter(run.started_at.astimezone(UTC).hour for run in runs)
    assert len(hours) == 24
    assert max(hours.values()) <= 8
    assert min(hours.values()) >= 1


@pytest.mark.django_db
def test_schedule_due_task_wrapper_returns_summary():
    result = schedule_due_task("2026-12-17T12:00:00+00:00")
    assert result == {"dispatched": 0, "run_ids": []}


def test_crawler_schedule_is_in_beat_schedule():
    entry = settings.CELERY_BEAT_SCHEDULE["crawler-schedule-due"]
    assert entry["task"] == "crawler.schedule_due"
    assert entry["schedule"] == 300
    assert entry["options"]["expires"] < entry["schedule"]
