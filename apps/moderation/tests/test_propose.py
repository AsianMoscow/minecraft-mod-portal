from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.core.exceptions import ValidationError
from django.db import connections
from django.db.models.signals import pre_save

from apps.catalog.models import Mod, Server, ServerMod
from apps.crawler.models import CrawlRun, CrawlSource, DiscoveredFact
from apps.moderation.models import ChangeProposal, FieldDiff
from apps.moderation.service import Duplicate, ProposalService, list_pending, propose_change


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

    server.version += 1
    server.name = "Revised"
    server.save(update_fields=["version", "name"])
    revised = propose_change(fact)
    assert revised.proposal_id != result.proposal_id
    assert FieldDiff.objects.get(proposal_id=revised.proposal_id).before_value == "Revised"
    assert propose_change(fact) == Duplicate(proposal_id=revised.proposal_id)


@pytest.mark.django_db(transaction=True)
def test_concurrent_proposals_share_one_diff():
    server = Server.objects.create(slug="parallel", name="Old", edition="java")
    fact = {"server_id": server.pk, "field_key": "name", "value": "New", "fingerprint": "d" * 64}
    inserts = Barrier(2, timeout=10)

    def synchronize(**kwargs):
        inserts.wait()

    def submit():
        try:
            return propose_change(fact)
        finally:
            connections.close_all()

    # Обе транзакции должны дойти до INSERT до фиксации первой из них.
    pre_save.connect(synchronize, sender=ChangeProposal)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            results = [future.result() for future in futures]
    finally:
        pre_save.disconnect(synchronize, sender=ChangeProposal)

    proposal = ChangeProposal.objects.get(server=server)
    assert {result.proposal_id for result in results} == {proposal.pk}
    assert sum(isinstance(result, Duplicate) for result in results) == 1
    assert proposal.diffs.get().after_value == "New"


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
    page = ProposalService.list_pending(server.pk, {"source_url": fact.source_url})
    assert [item.source_run_id for item in page.items] == [fact.run_id]


@pytest.mark.django_db
def test_service_pages_filtered_open_proposals_in_stable_order():
    server = Server.objects.create(slug="pages", name="Old", edition="java")
    other = Server.objects.create(slug="other", name="Other", edition="java")
    ids = []
    for i, field in enumerate(("name", "name", "name", "name", "description")):
        result = ProposalService.propose_change({
            "server_id": other.pk if i == 3 else server.pk,
            "field_key": field, "value": f"New {i}", "fingerprint": str(i) * 64,
        })
        ids.append(result.proposal_id)
    ChangeProposal.objects.filter(pk=ids[0]).update(status="conflicted")
    ChangeProposal.objects.filter(pk=ids[2]).update(status="rejected")
    ChangeProposal.objects.update(created_at=ChangeProposal.objects.first().created_at)
    filters = {"field_path": "name"}
    first = ProposalService.list_pending(server.pk, filters, page_size=1)
    second = ProposalService.list_pending(server.pk, filters, page=2, page_size=1)
    assert (first.total, first.total_pages, first.page, first.page_size) == (2, 2, 1, 1)
    assert first.has_next and not first.has_previous
    assert second.has_previous and not second.has_next
    assert [item.proposal_id for item in first.items + second.items] == [ids[1], ids[0]]
    assert second.items[0].status == "conflicted"
    assert ProposalService.list_pending(server.pk, filters, page=3, page_size=1).items == ()
    empty = ProposalService.list_pending(filters={"field_path": "unknown"})
    assert empty.items == () and empty.total_pages == 0
    assert not empty.has_next and not empty.has_previous


@pytest.mark.parametrize("params", [
    {"page": 0}, {"page": True}, {"page_size": -1}, {"page_size": 101}, {"page_size": "5"},
])
def test_service_rejects_bad_pagination(params):
    with pytest.raises(ValidationError) as error:
        ProposalService.list_pending(**params)
    assert error.value.message_dict.keys() == params.keys()
