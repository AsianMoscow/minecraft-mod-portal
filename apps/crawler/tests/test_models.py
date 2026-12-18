import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Server
from apps.crawler.models import CrawlSource


def make_server(slug="crawl-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


@pytest.mark.django_db
def test_create_source_with_defaults_and_normalized_url(monkeypatch):
    def fail_network(*args, **kwargs):
        raise AssertionError("сохранение источника не должно обращаться к сети")

    monkeypatch.setattr("socket.getaddrinfo", fail_network)
    server = make_server()
    source = CrawlSource.objects.create(
        server=server,
        url=" HTTPS://Example.COM:443/wiki?x=1 ",
    )
    source.refresh_from_db()

    assert source.url == "https://example.com/wiki?x=1"
    assert source.is_approved is False
    assert source.enabled is True
    assert source.robots_state == "unknown"
    assert source.schedule_slot is None
    assert source.next_due_at is None
    assert source.last_checked_at is None
    assert source.backoff_until is None
    assert str(source) == f"{server.pk}: https://example.com/wiki?x=1"


@pytest.mark.django_db
def test_duplicate_normalized_url_for_same_server_rejected():
    server = make_server()
    CrawlSource.objects.create(server=server, url="https://example.com/news")

    with pytest.raises(IntegrityError), transaction.atomic():
        CrawlSource.objects.create(server=server, url="https://Example.COM:443/news#x")


@pytest.mark.django_db
def test_same_url_allowed_for_different_servers():
    first = make_server("first")
    second = make_server("second")
    CrawlSource.objects.create(server=first, url="https://example.com/news")
    CrawlSource.objects.create(server=second, url="https://example.com/news")
    assert CrawlSource.objects.count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://example.com/",
        "http://localhost/",
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://example.com:22/",
        "https://user:pass@example.com/",
    ],
)
def test_invalid_source_url_rejected(url):
    server = make_server()
    source = CrawlSource(server=server, url=url)
    with pytest.raises(ValidationError, match="url"):
        source.full_clean()
    assert not CrawlSource.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("slot", [-1, 288])
def test_schedule_slot_out_of_range_rejected(slot):
    server = make_server()
    source = CrawlSource(server=server, url="https://example.com/", schedule_slot=slot)
    with pytest.raises(ValidationError, match="schedule_slot"):
        source.full_clean()


@pytest.mark.django_db
def test_schedule_slot_boundaries_accepted():
    server = make_server()
    for slot in (0, 287):
        source = CrawlSource(server=server, url=f"https://example.com/{slot}", schedule_slot=slot)
        source.full_clean()
        source.save()
    assert CrawlSource.objects.count() == 2


@pytest.mark.django_db
def test_invalid_robots_state_rejected():
    server = make_server()
    source = CrawlSource(server=server, url="https://example.com/", robots_state="bad")
    with pytest.raises(ValidationError, match="robots_state"):
        source.full_clean()
