from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import Client

from apps.catalog.models import Server
from apps.crawler import manual
from apps.crawler.manual import RateLimited, request_manual_crawl
from apps.crawler.models import CrawlRun, CrawlSource
from apps.crawler.queue import enqueue_crawl as real_enqueue_crawl


def make_source(slug="manual-refresh-server", **kwargs):
    server = Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )
    defaults = {
        "server": server,
        "url": "https://example.com/news",
        "is_approved": True,
        "enabled": True,
    }
    defaults.update(kwargs)
    return CrawlSource.objects.create(**defaults)


@pytest.fixture
def admin(db):
    return get_user_model().objects.create_user(
        username="admin",
        email="admin@example.com",
        password="strong-password-123",
        role="admin",
    )


@pytest.fixture
def regular_user(db):
    return get_user_model().objects.create_user(
        username="user",
        email="user@example.com",
        password="strong-password-123",
    )


@pytest.mark.django_db
def test_request_manual_crawl_admin_enqueues_once(monkeypatch):
    source = make_source()
    admin = get_user_model().objects.create_user(
        username="admin-service",
        email="admin-service@example.com",
        password="strong-password-123",
        role="admin",
    )
    enqueued = []

    def fake_enqueue(source_id, *, now=None, enqueue=None):
        return real_enqueue_crawl(source_id, now=now, enqueue=enqueued.append)

    monkeypatch.setattr(manual, "enqueue_crawl", fake_enqueue)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    run, created = request_manual_crawl(admin, source.pk, now=now)

    assert created is True
    assert run.source_id == source.pk
    assert enqueued == [run.pk]
    assert CrawlRun.objects.filter(source=source).count() == 1


@pytest.mark.django_db
def test_request_manual_crawl_throttles_repeat(monkeypatch):
    source = make_source()
    admin = get_user_model().objects.create_user(
        username="admin-throttle",
        email="admin-throttle@example.com",
        password="strong-password-123",
        role="admin",
    )
    enqueued = []
    monkeypatch.setattr(
        manual,
        "enqueue_crawl",
        lambda source_id, *, now=None, enqueue=None: real_enqueue_crawl(
            source_id, now=now, enqueue=enqueued.append
        ),
    )
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    first, _ = request_manual_crawl(admin, source.pk, now=now)

    with pytest.raises(RateLimited) as excinfo:
        request_manual_crawl(admin, source.pk, now=now + timedelta(minutes=5))

    assert excinfo.value.retry_after_seconds == 300
    assert excinfo.value.latest_run.pk == first.pk
    assert enqueued == [first.pk]
    assert CrawlRun.objects.filter(source=source).count() == 1


@pytest.mark.django_db
def test_request_manual_crawl_allowed_after_cooldown(monkeypatch):
    source = make_source()
    admin = get_user_model().objects.create_user(
        username="admin-after-cooldown",
        email="admin-after-cooldown@example.com",
        password="strong-password-123",
        role="admin",
    )
    enqueued = []

    def fake_enqueue(source_id, *, now=None, enqueue=None):
        return real_enqueue_crawl(source_id, now=now, enqueue=enqueued.append)

    monkeypatch.setattr(manual, "enqueue_crawl", fake_enqueue)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    first, _ = request_manual_crawl(admin, source.pk, now=now)
    CrawlRun.objects.filter(pk=first.pk).update(
        outcome=CrawlRun.Outcome.SUCCEEDED,
        completed_at=now + timedelta(minutes=1),
    )
    second, created = request_manual_crawl(
        admin, source.pk, now=now + timedelta(minutes=11)
    )

    assert created is True
    assert second.pk != first.pk
    assert enqueued == [first.pk, second.pk]


@pytest.mark.django_db
def test_request_manual_crawl_requires_admin(regular_user):
    source = make_source()
    with pytest.raises(PermissionDenied):
        request_manual_crawl(regular_user, source.pk)
    assert CrawlRun.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("approved,enabled", [(False, True), (True, False)])
def test_manual_refresh_http_rejects_ineligible_source(admin, approved, enabled, monkeypatch):
    source = make_source(is_approved=approved, enabled=enabled)
    client = Client()
    client.force_login(admin)
    response = client.post(f"/manage/crawler/sources/{source.pk}/refresh/")

    assert response.status_code == 409
    assert "Источник отсутствует или не одобрен" in response.content.decode()
    assert CrawlRun.objects.count() == 0


@pytest.mark.django_db
def test_manual_refresh_http_admin_enqueues(admin, monkeypatch):
    source = make_source()
    enqueued = []
    monkeypatch.setattr(
        manual,
        "enqueue_crawl",
        lambda source_id, *, now=None, enqueue=None: real_enqueue_crawl(
            source_id, now=now, enqueue=enqueued.append
        ),
    )
    client = Client()
    client.force_login(admin)
    response = client.post(f"/manage/crawler/sources/{source.pk}/refresh/")

    run = CrawlRun.objects.get(source=source)
    assert response.status_code == 302
    assert response["Location"] == f"/manage/crawler/runs/{run.pk}/"
    assert enqueued == [run.pk]

    status = client.get(response["Location"])
    assert status.status_code == 200
    html = status.content.decode()
    assert f"Задание обхода #{run.pk}" in html
    assert "В очереди" in html


@pytest.mark.django_db
def test_manual_refresh_http_repeat_is_throttled(admin, monkeypatch):
    source = make_source()
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    CrawlRun.objects.create(source=source, started_at=now, outcome=CrawlRun.Outcome.QUEUED)
    enqueued = []
    monkeypatch.setattr(
        manual,
        "enqueue_crawl",
        lambda source_id, *, now=None, enqueue=None: real_enqueue_crawl(
            source_id, now=now, enqueue=enqueued.append
        ),
    )
    monkeypatch.setattr(manual.timezone, "now", lambda: now + timedelta(minutes=1))
    client = Client()
    client.force_login(admin)

    response = client.post(f"/manage/crawler/sources/{source.pk}/refresh/")

    assert response.status_code == 429
    assert response["Retry-After"] == "540"
    assert "Запуск пока недоступен" in response.content.decode()
    assert enqueued == []


@pytest.mark.django_db
@pytest.mark.parametrize("path_kind", ["refresh", "source_status", "run_status"])
def test_manual_views_forbid_non_admin(admin, regular_user, path_kind):
    source = make_source()
    run = CrawlRun.objects.create(source=source, outcome=CrawlRun.Outcome.QUEUED)
    paths = {
        "refresh": f"/manage/crawler/sources/{source.pk}/refresh/",
        "source_status": f"/manage/crawler/sources/{source.pk}/status/",
        "run_status": f"/manage/crawler/runs/{run.pk}/",
    }
    client = Client()
    for user in (None, regular_user):
        if user is not None:
            client.force_login(user)
        if path_kind == "refresh" and user is None:
            response = client.post(paths[path_kind])
        elif path_kind == "refresh":
            response = client.post(paths[path_kind])
        else:
            response = client.get(paths[path_kind])
        assert response.status_code == 403


@pytest.mark.django_db
def test_manual_refresh_get_is_method_not_allowed_for_admin(admin):
    source = make_source()
    client = Client()
    client.force_login(admin)
    response = client.get(f"/manage/crawler/sources/{source.pk}/refresh/")
    assert response.status_code == 405


@pytest.mark.django_db
def test_source_status_lists_runs(admin):
    source = make_source()
    run = CrawlRun.objects.create(source=source, outcome=CrawlRun.Outcome.QUEUED)
    client = Client()
    client.force_login(admin)
    response = client.get(f"/manage/crawler/sources/{source.pk}/status/")
    assert response.status_code == 200
    html = response.content.decode()
    assert f"Задание #{run.pk}" in html
    assert source.url in html
