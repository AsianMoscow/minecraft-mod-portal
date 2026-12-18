from datetime import timedelta
from hashlib import sha256

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.catalog.models import Endpoint, Server
from apps.crawler.metrics import crawl_summary
from apps.crawler.models import CrawlRun, CrawlSource
from apps.moderation.models import ChangeProposal
from apps.monitoring.models import StatusSample
from apps.monitoring.reader import overview


@pytest.fixture
def actors(db):
    User = get_user_model()
    admin = User.objects.create_user(
        username="admin",
        email="admin@example.com",
        password="strong-password-123",
        role="admin",
    )
    user = User.objects.create_user(
        username="player",
        email="player@example.com",
        password="strong-password-123",
    )
    return admin, user


def make_server(slug, *, visibility=Server.Visibility.PUBLISHED):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=visibility,
    )


def add_sample(server, availability, *, checked_at=None):
    endpoint = Endpoint.objects.create(
        server=server,
        hostname=f"{server.slug}.example.com",
        port=25565,
        edition=Server.Edition.JAVA,
    )
    return StatusSample.objects.create(
        endpoint=endpoint,
        availability=availability,
        checked_at=checked_at or timezone.now(),
    )


def make_proposal(server, status, index):
    return ChangeProposal.objects.create(
        server=server,
        base_version=1,
        fingerprint=sha256(f"proposal-{index}".encode()).hexdigest(),
        status=status,
    )


@pytest.mark.django_db
def test_kpi_home_is_admin_only_get(actors):
    admin, user = actors
    admin_client = Client()
    admin_client.force_login(admin)
    user_client = Client()
    user_client.force_login(user)

    assert admin_client.get("/control/").status_code == 200
    assert admin_client.post("/control/").status_code == 405
    assert user_client.get("/control/").status_code == 403


@pytest.mark.django_db
def test_empty_states_are_honest_without_fabricated_zeros(actors):
    admin, _ = actors
    client = Client()
    client.force_login(admin)

    response = client.get("/control/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Опубликованных серверов пока нет — данных мониторинга нет." in body
    assert "Запусков обхода ещё не было." in body
    assert "ошибок за 24 часа" not in body
    assert "0 из 0" not in body
    assert "Конфликты: 0" in body
    assert "предложений ожидают решения" in body


@pytest.mark.django_db
def test_missing_or_unknown_sample_is_counted_as_unknown_not_zero():
    now = timezone.now()
    make_server("no-sample")
    unknown_server = make_server("unknown-sample")
    add_sample(unknown_server, "unknown", checked_at=now)
    hidden = make_server("hidden", visibility=Server.Visibility.HIDDEN)
    add_sample(hidden, "online", checked_at=now)

    summary = overview(now=now)

    assert summary.total == 2
    assert summary.online == 0
    assert summary.offline == 0
    assert summary.error == 0
    assert summary.unknown == 2
    assert summary.stale == 0


@pytest.mark.django_db
def test_overview_counts_and_stale():
    now = timezone.now()
    add_sample(make_server("fresh-online"), "online", checked_at=now)
    add_sample(
        make_server("stale-online"),
        "online",
        checked_at=now - timedelta(minutes=16),
    )
    add_sample(make_server("offline"), "offline", checked_at=now)
    add_sample(make_server("error"), "error", checked_at=now)
    add_sample(make_server("unknown"), "unknown", checked_at=now)

    summary = overview(now=now)

    assert summary.total == 5
    assert summary.online == 2
    assert summary.offline == 1
    assert summary.error == 1
    assert summary.unknown == 1
    assert summary.stale == 1


@pytest.mark.django_db
def test_crawler_and_moderation_kpi_counts(actors):
    admin, _ = actors
    server = make_server("main")
    source = CrawlSource.objects.create(
        server=server, url="https://example.com/", is_approved=True
    )
    now = timezone.now()
    CrawlRun.objects.create(
        source=source,
        outcome=CrawlRun.Outcome.FAILED,
        started_at=now - timedelta(hours=1),
        completed_at=now - timedelta(minutes=50),
    )
    CrawlRun.objects.create(
        source=source,
        outcome=CrawlRun.Outcome.BLOCKED,
        started_at=now - timedelta(hours=25),
        completed_at=now - timedelta(hours=24, minutes=5),
    )
    queued_source = CrawlSource.objects.create(
        server=server, url="https://example.com/queued", is_approved=True
    )
    running_source = CrawlSource.objects.create(
        server=server, url="https://example.com/running", is_approved=True
    )
    CrawlRun.objects.create(source=queued_source, outcome=CrawlRun.Outcome.QUEUED)
    CrawlRun.objects.create(source=running_source, outcome=CrawlRun.Outcome.RUNNING)
    CrawlRun.objects.create(
        source=source,
        outcome=CrawlRun.Outcome.SUCCEEDED,
        completed_at=now - timedelta(hours=1),
    )
    make_proposal(server, ChangeProposal.Status.PENDING, 1)
    make_proposal(server, ChangeProposal.Status.PENDING, 2)
    make_proposal(server, ChangeProposal.Status.CONFLICTED, 3)

    summary = crawl_summary(now=now)
    assert summary.total_runs == 5
    assert summary.queued == 1
    assert summary.running == 1
    assert summary.errors_24h == 1
    assert summary.last_run_at is not None

    client = Client()
    client.force_login(admin)
    response = client.get("/control/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "ошибок за 24 часа" in body
    assert "В очереди: 1" in body
    assert "Выполняется: 1" in body
    assert "Всего запусков: 5" in body
    assert "предложений ожидают решения" in body
    assert "Конфликты: 1" in body


@pytest.mark.django_db
def test_kpi_query_count_is_constant_and_no_live_ping(actors, monkeypatch):
    admin, _ = actors
    client = Client()
    client.force_login(admin)

    def fail_ping(*args, **kwargs):
        raise AssertionError("dashboard must not perform live pings")

    monkeypatch.setattr("apps.monitoring.java.ping_java", fail_ping)
    monkeypatch.setattr("apps.monitoring.bedrock.ping_bedrock", fail_ping)
    with CaptureQueriesContext(connection) as first:
        first_response = client.get("/control/")
    assert first_response.status_code == 200

    server = make_server("with-data")
    add_sample(server, "online")
    source = CrawlSource.objects.create(
        server=server, url="https://example.org/", is_approved=True
    )
    completed = timezone.now()
    CrawlRun.objects.create(
        source=source,
        outcome=CrawlRun.Outcome.FAILED,
        started_at=completed - timedelta(minutes=1),
        completed_at=completed,
    )
    make_proposal(server, ChangeProposal.Status.PENDING, 1)

    with CaptureQueriesContext(connection) as second:
        second_response = client.get("/control/")
    assert second_response.status_code == 200
    assert len(second.captured_queries) == len(first.captured_queries)
