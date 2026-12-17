import pytest
from django.core.exceptions import ValidationError

from apps.catalog.models import Server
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
