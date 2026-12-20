from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.crawler.loliland import (
    LOLILAND_EXTRACTOR_VERSION,
    extract_loliland_facts,
    is_loliland_url,
)

FIXTURES = Path(__file__).parent / "fixtures" / "loliland"
FETCHED_AT = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
SERVER_URL = "https://loliland.ru/ru/servers/hitech"
NEWS_URL = "https://loliland.ru/ru/news/wipe-autumn-2026"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def by_key(facts):
    result = {}
    for fact in facts:
        result.setdefault(fact.field_key, []).append(fact)
    return result


def test_server_page_extracts_description_version_mods_and_gameplay():
    facts = extract_loliland_facts(
        fixture("server_hitech.html"),
        server_id=7,
        source_url=SERVER_URL,
        fetched_at=FETCHED_AT,
    )
    grouped = by_key(facts)

    assert grouped["name"][0].value == "HiTech"
    assert grouped["minecraft_version"][0].value == "1.7.10"
    description = grouped["description"][0].value
    assert "Для продвинутых инженеров" in description
    assert "Система мультимиров" in description
    assert "<" not in description
    assert "server-properties-component" not in description
    assert grouped["gameplay.category"][0].value == "Технический"
    assert grouped["gameplay.pvp"][0].value == "Да"

    mods = [fact.value for fact in grouped["mods.list"]]
    assert "Industrial Craft 2" in mods
    assert len(mods) == len({name.casefold() for name in mods})
    assert len(mods) >= 20
    for fact in facts:
        assert fact.server_id == 7
        assert fact.source_url == SERVER_URL
        assert fact.fetched_at == FETCHED_AT
        assert fact.extractor_version == LOLILAND_EXTRACTOR_VERSION
        assert fact.evidence
        assert len(fact.fingerprint) == 64


def test_server_without_mods_does_not_invent_mods():
    facts = extract_loliland_facts(
        fixture("server_poke_storm.html"),
        server_id=8,
        source_url="https://loliland.ru/ru/servers/poke-storm",
        fetched_at=FETCHED_AT,
    )
    grouped = by_key(facts)

    assert "mods.list" not in grouped
    assert grouped["name"][0].value == "PokeStorm"
    assert grouped["minecraft_version"][0].value == "1.7.10"
    assert grouped["gameplay.category"][0].value == "Другой"
    assert grouped["gameplay.pvp"][0].value == "Нет"
    assert "PokeStorm" in grouped["description"][0].value


def test_wipe_news_uses_visible_time_and_keeps_evidence():
    facts = extract_loliland_facts(
        fixture("news_wipe_autumn_2026.html"),
        server_id=7,
        source_url=NEWS_URL,
        fetched_at=FETCHED_AT,
    )

    assert len(facts) == 1
    fact = facts[0]
    assert fact.field_key == "wipe.last"
    assert fact.value == "2026-10-17"
    assert "Осенний вайп 2026" in fact.evidence
    assert "2026-10-17" in fact.evidence
    assert fact.confidence == 0.8
    assert fact.extractor_version == LOLILAND_EXTRACTOR_VERSION


def test_wipe_news_falls_back_to_create_time_without_time_element():
    html = fixture("news_wipe_autumn_2026.html")
    html = html.replace(
        '<time datetime="2026-10-17T07:10:00.000Z">17 октября 2026</time>', ""
    )
    facts = extract_loliland_facts(
        html,
        server_id=7,
        source_url=NEWS_URL,
        fetched_at=FETCHED_AT,
    )

    assert [(fact.field_key, fact.value) for fact in facts] == [
        ("wipe.last", "2026-10-17")
    ]


def test_non_wipe_news_and_broken_payload_produce_no_facts():
    non_wipe = fixture("news_wipe_autumn_2026.html").replace(
        "Осенний вайп 2026", "Обновление сайта"
    ).replace("wipe-autumn-2026", "site-update")
    assert extract_loliland_facts(
        non_wipe,
        server_id=7,
        source_url=NEWS_URL,
        fetched_at=FETCHED_AT,
    ) == ()
    broken_payloads = (
        "",
        "<html><body>нет данных</body></html>",
        '<script id="__NUXT_DATA__">{</script>',
    )
    for html in broken_payloads:
        assert extract_loliland_facts(
            html,
            server_id=7,
            source_url=SERVER_URL,
            fetched_at=FETCHED_AT,
        ) == ()


def test_loliland_host_detection_is_strict():
    assert is_loliland_url("https://loliland.ru/ru/servers/hitech")
    assert is_loliland_url("https://www.loliland.ru/ru/servers/hitech")
    assert not is_loliland_url("https://loliland.ru.example.com/")
    assert not is_loliland_url("https://example.com/loliland.ru")


@pytest.mark.django_db
def test_default_runner_uses_loliland_adapter_and_creates_proposals(monkeypatch):
    from apps.catalog.models import Server
    from apps.crawler.fetch import FetchResult
    from apps.crawler.models import CrawlSource, DiscoveredFact
    from apps.crawler.queue import enqueue_crawl, process_crawl_run
    from apps.moderation.models import ChangeProposal

    server = Server.objects.create(
        slug="hitech",
        name="HiTech",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )
    source = CrawlSource.objects.create(
        server=server,
        url=SERVER_URL,
        is_approved=True,
        enabled=True,
    )
    run, _ = enqueue_crawl(source.pk, enqueue=lambda pk: None)
    html = fixture("server_hitech.html").encode()

    class FakeFetcher:
        pages_fetched = 1

        def fetch(self, url):
            return FetchResult(
                url=url,
                status=200,
                body=html,
                content_type="text/html",
                bytes_count=len(html),
            )

    monkeypatch.setattr("apps.crawler.fetch.SafeFetcher", FakeFetcher)
    done = process_crawl_run(run.pk)
    done.refresh_from_db()

    assert done.outcome == "succeeded"
    assert done.extractor_version == LOLILAND_EXTRACTOR_VERSION
    assert DiscoveredFact.objects.filter(run=done, field_key="mods.list").count() >= 20
    pending = ChangeProposal.objects.filter(source_run=done, status="pending")
    assert pending.filter(diffs__field_path="description").exists()
    assert pending.filter(diffs__field_path="minecraft_version").exists()
    assert pending.filter(diffs__field_path="mods.list").exists()
    server.refresh_from_db()
    assert server.description == ""
    assert server.minecraft_version == ""
