import pytest
from django.core.exceptions import ValidationError

from apps.catalog.models import Mod, Server, ServerMod
from apps.crawler.models import CrawlRun, CrawlSource, DiscoveredFact
from apps.moderation.models import ChangeProposal, FieldDiff
from apps.moderation.service import Duplicate, list_pending, propose_change


@pytest.mark.django_db
def test_propose_change_creates_diff_without_modifying_server():
    server = Server.objects.create(
        slug="propose-one", name="Old", edition="java", visibility="published"
    )
    source = CrawlSource.objects.create(
        server=server, url="https://example.com/server", is_approved=True
    )
    run = CrawlRun.objects.create(source=source)
    fact = DiscoveredFact.objects.create(
        run=run, server=server, field_key="name", value="New",
        source_url="https://example.com/server", fetched_at="2026-12-17T10:00:00Z",
        extractor_version="v1", fingerprint="a" * 64,
    )
    result = propose_change(fact)
    assert result.status == "pending"
    proposal = ChangeProposal.objects.get(pk=result.proposal_id)
    assert proposal.base_version == server.version
    diff = FieldDiff.objects.get(proposal=proposal)
    assert diff.change_type == "replace"
    assert diff.before_value == "Old" and diff.after_value == "New"
    server.refresh_from_db()
    assert server.name == "Old"
    again = propose_change(fact)
    assert isinstance(again, Duplicate)
    assert list_pending(server.pk).count() == 1


@pytest.mark.django_db
def test_propose_change_rejects_unchanged_value():
    server = Server.objects.create(slug="propose-two", name="Same", edition="java")
    source = CrawlSource.objects.create(
        server=server, url="https://example.com/two", is_approved=True
    )
    run = CrawlRun.objects.create(source=source)
    fact = DiscoveredFact.objects.create(
        run=run, server=server, field_key="name", value="Same",
        source_url="https://example.com/two", fetched_at="2026-12-17T10:00:00Z",
        extractor_version="v1", fingerprint="b" * 64,
    )
    with pytest.raises(ValidationError):
        propose_change(fact)


@pytest.mark.django_db
def test_mod_snapshot_compares_versions_and_keeps_source_runs_separate():
    server = Server.objects.create(slug="mod-test", name="Hidden", edition="java")
    for name in ("Sodium", "Iris"):
        ServerMod.objects.create(
            server=server, mod=Mod.objects.create(canonical_name=name), mod_version="1"
        )

    def snapshot(key, mods):
        source = CrawlSource.objects.create(
            server=server, url=f"https://example.org/{key}", is_approved=True
        )
        return DiscoveredFact.objects.create(
            run=CrawlRun.objects.create(source=source), server=server,
            field_key="mods.list", value=mods, source_url=f"{source.url}/mods",
            fetched_at="2026-12-17T10:00:00Z", extractor_version="v1", fingerprint=key * 64,
        )

    iris = {"name": "iris", "version": "1"}
    old = {"name": "sodium", "version": "1"}
    new = {"name": "sodium", "version": "2"}
    with pytest.raises(ValidationError, match="не изменяет"):
        propose_change(snapshot("a", [iris, old]))
    assert not ChangeProposal.objects.exists()
    fact = snapshot("b", [new, "Create"])
    proposal = ChangeProposal.objects.get(pk=propose_change(fact).proposal_id)
    assert proposal.source_run_id == fact.run_id
    assert list(proposal.diffs.order_by("position").values_list(
        "change_type", "before_value", "after_value"
    )) == [
        ("add", None, {"name": "create", "version": None}),
        ("remove", iris, None),
        ("replace", old, new),
    ]
    other = snapshot("c", [iris])
    propose_change(other)
    assert list_pending(server.pk, {"source_url": fact.source_url}).get() == proposal
    second = list_pending(server.pk, {"source_url": other.source_url}).get()
    assert second.source_run_id == other.run_id
    assert list(server.server_mods.values_list("mod_version", flat=True)) == ["1", "1"]
