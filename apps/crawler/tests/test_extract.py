from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.crawler.extract import (
    EXTRACTOR_VERSION,
    extract_discovered_facts,
    extract_gameplay_facts,
    extract_mod_facts,
    extract_modpack_facts,
    extract_source_link_facts,
    extract_wipe_facts,
    make_fact,
)
from apps.crawler.ssrf import UnsafeUrlError

FIXTURES = Path(__file__).parent / "fixtures"
SOURCE_URL = "https://example.com/news"
FETCHED_AT = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_occurred_wipe_is_extracted_with_evidence_and_fingerprint():
    facts = extract_wipe_facts(
        fixture("wipe_occurred.html"),
        server_id=7,
        source_url="HTTPS://Example.COM:443/news#comments",
        fetched_at=FETCHED_AT,
    )

    assert len(facts) == 1
    fact = facts[0]
    assert fact.server_id == 7
    assert fact.field_key == "wipe.last"
    assert fact.value == "2026-12-15"
    assert fact.source_url == "https://example.com/news"
    assert fact.fetched_at == FETCHED_AT
    assert fact.extractor_version == EXTRACTOR_VERSION
    assert "Вайп состоялся" in fact.evidence
    assert len(fact.evidence) <= 500
    assert fact.confidence == 0.9
    assert len(fact.fingerprint) == 64


def test_announced_wipe_is_distinguished_from_occurred_wipe():
    facts = extract_wipe_facts(
        fixture("wipe_announced.html"),
        server_id=7,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )

    assert [fact.field_key for fact in facts] == ["wipe.next"]
    assert facts[0].value == "2027-01-10"
    assert "запланирован" in facts[0].evidence
    assert facts[0].fingerprint != extract_wipe_facts(
        fixture("wipe_occurred.html"),
        server_id=7,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )[0].fingerprint


def test_empty_page_produces_no_facts():
    html = fixture("empty.html")
    assert extract_wipe_facts(
        html, server_id=1, source_url=SOURCE_URL, fetched_at=FETCHED_AT
    ) == ()
    assert extract_source_link_facts(
        html, server_id=1, source_url=SOURCE_URL, fetched_at=FETCHED_AT
    ) == ()
    assert extract_discovered_facts(
        html, server_id=1, source_url=SOURCE_URL, fetched_at=FETCHED_AT
    ) == ()


def test_relative_dates_use_published_at():
    facts = extract_wipe_facts(
        fixture("relative_dates.html"),
        server_id=3,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
        published_at=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
    )

    by_key = {fact.field_key: fact.value for fact in facts}
    assert by_key == {"wipe.last": "2026-12-16", "wipe.next": "2026-12-18"}


def test_relative_dates_without_published_at_are_not_guessed():
    facts = extract_wipe_facts(
        fixture("relative_dates.html"),
        server_id=3,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )

    # "Вчера"/"завтра" без даты публикации не превращаются в выдуманные даты.
    assert facts == ()


def test_ambiguous_wipe_is_skipped():
    facts = extract_wipe_facts(
        fixture("ambiguous.html"),
        server_id=3,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )

    assert facts == ()


def test_source_links_are_normalized_deduplicated_and_safe():
    facts = extract_source_link_facts(
        fixture("source_links.html"),
        server_id=5,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )

    assert [fact.value for fact in facts] == [
        "https://example.com/news/changelog",
        "https://example.com/wiki?x=1",
    ]
    assert all(fact.field_key == "source.link" for fact in facts)
    assert facts[0].evidence == "Changelog"
    assert facts[1].evidence == "Вики"
    assert facts[0].source_url == SOURCE_URL


def test_source_link_limit_is_respected():
    html = "".join(f'<a href="https://example.com/{i}">link {i}</a>' for i in range(10))
    facts = extract_source_link_facts(
        html,
        server_id=5,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
        max_links=3,
    )
    assert len(facts) == 3


def test_combined_extraction_is_deduplicated_and_ordered():
    html = fixture("wipe_announced.html") + fixture("source_links.html")
    facts = extract_discovered_facts(
        html,
        server_id=2,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )
    assert facts[0].field_key == "wipe.next"
    assert len({fact.fingerprint for fact in facts}) == len(facts)
    assert {fact.field_key for fact in facts} == {"wipe.next", "source.link"}


def test_fingerprint_is_stable_and_depends_on_fact_identity():
    first = make_fact(
        server_id=1,
        field_key="wipe.last",
        value="2026-12-15",
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
        evidence="one",
    )
    same = make_fact(
        server_id=1,
        field_key="wipe.last",
        value="2026-12-15",
        source_url=SOURCE_URL,
        fetched_at=datetime(2026, 12, 18, tzinfo=UTC),
        evidence="two",
    )
    other_value = make_fact(
        server_id=1,
        field_key="wipe.last",
        value="2026-12-16",
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
        evidence="one",
    )
    other_server = make_fact(
        server_id=2,
        field_key="wipe.last",
        value="2026-12-15",
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
        evidence="one",
    )
    other_source = make_fact(
        server_id=1,
        field_key="wipe.last",
        value="2026-12-15",
        source_url="https://example.com/other",
        fetched_at=FETCHED_AT,
        evidence="one",
    )

    assert first.fingerprint == same.fingerprint
    assert first.fingerprint != other_value.fingerprint
    assert first.fingerprint != other_server.fingerprint
    assert first.fingerprint != other_source.fingerprint


def test_mods_are_normalized_from_explicit_section_and_aliases_deduplicated():
    facts = extract_mod_facts(
        fixture("modpack_features.html"),
        server_id=8,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )

    values = [fact.value for fact in facts]
    assert values == [
        "just enough items",
        "sodium",
        "sodium extra",
        "fabric api",
        "create",
    ]
    assert all(fact.field_key == "mods.list" for fact in facts)
    assert facts[0].evidence == "JEI"
    assert facts[2].evidence == "Sodium Extra"


def test_modpack_and_loader_are_extracted_and_normalized():
    facts = extract_modpack_facts(
        fixture("modpack_features.html"),
        server_id=8,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )

    by_key = {fact.field_key: fact.value for fact in facts}
    assert by_key == {"modpack.name": "SkyTech", "modpack.loader": "neoforge"}
    assert all(fact.evidence in {"Название: SkyTech", "Загрузчик: NeoForge"} for fact in facts)


def test_gameplay_features_are_normalized_key_values():
    facts = extract_gameplay_facts(
        fixture("modpack_features.html"),
        server_id=8,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )

    by_key = {fact.field_key: fact.value for fact in facts}
    assert by_key == {
        "gameplay.pvp": "Разрешён",
        "gameplay.экономика": "С магазинами",
    }


def test_false_mentions_in_news_and_plans_produce_no_mod_or_pack_facts():
    for name in ("mod_false_mentions.html", "modcast_plans_only.html"):
        html = fixture(name)
        assert extract_mod_facts(
            html, server_id=8, source_url=SOURCE_URL, fetched_at=FETCHED_AT
        ) == ()
        assert extract_modpack_facts(
            html, server_id=8, source_url=SOURCE_URL, fetched_at=FETCHED_AT
        ) == ()
        assert extract_gameplay_facts(
            html, server_id=8, source_url=SOURCE_URL, fetched_at=FETCHED_AT
        ) == ()


def test_combined_extraction_includes_modpack_mods_gameplay_and_links():
    facts = extract_discovered_facts(
        fixture("modpack_features.html"),
        server_id=8,
        source_url=SOURCE_URL,
        fetched_at=FETCHED_AT,
    )
    keys = [fact.field_key for fact in facts]
    assert "modpack.name" in keys
    assert "mods.list" in keys
    assert "gameplay.pvp" in keys
    assert len({fact.fingerprint for fact in facts}) == len(facts)


def test_naive_timestamps_and_invalid_source_are_rejected():
    with pytest.raises(ValueError, match="fetched_at"):
        extract_wipe_facts(
            fixture("empty.html"),
            server_id=1,
            source_url=SOURCE_URL,
            fetched_at=datetime(2026, 12, 17, 12, 0),
        )
    with pytest.raises(ValueError, match="published_at"):
        extract_wipe_facts(
            fixture("empty.html"),
            server_id=1,
            source_url=SOURCE_URL,
            fetched_at=FETCHED_AT,
            published_at=datetime(2026, 12, 17, 12, 0),
        )
    with pytest.raises(UnsafeUrlError):
        extract_wipe_facts(
            fixture("empty.html"),
            server_id=1,
            source_url="http://127.0.0.1/news",
            fetched_at=FETCHED_AT,
        )
    with pytest.raises(ValueError, match="server_id"):
        make_fact(
            server_id=0,
            field_key="wipe.last",
            value="2026-12-15",
            source_url=SOURCE_URL,
            fetched_at=FETCHED_AT,
            evidence="x",
        )
