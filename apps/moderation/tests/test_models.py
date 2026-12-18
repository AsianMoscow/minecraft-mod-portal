import hashlib

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.accounts.models import User
from apps.catalog.models import Server
from apps.moderation.models import ChangeProposal, FieldDiff, ModerationDecision


def make_server(slug="moderation-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


def fingerprint(label="proposal"):
    return hashlib.sha256(label.encode()).hexdigest()


def make_proposal(server, **overrides):
    data = {
        "server": server,
        "base_version": server.version,
        "fingerprint": fingerprint(),
        "status": ChangeProposal.Status.PENDING,
    }
    data.update(overrides)
    return ChangeProposal.objects.create(**data)


def make_reviewer(username="admin"):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="test-password",
        role=User.Role.ADMIN,
    )


@pytest.mark.django_db
def test_proposal_defaults_to_pending_and_stores_base_version():
    server = make_server()
    fp = fingerprint("a")

    proposal = make_proposal(server, fingerprint=fp.upper())

    assert proposal.status == ChangeProposal.Status.PENDING
    assert proposal.base_version == server.version == 1
    assert proposal.source_run is None
    assert proposal.reviewer is None
    assert proposal.fingerprint == fp


@pytest.mark.django_db
def test_proposal_fingerprint_dedup_blocks_replay():
    server = make_server()
    fp = fingerprint("same")

    make_proposal(server, fingerprint=fp)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            make_proposal(server, fingerprint=fp)


@pytest.mark.django_db
def test_proposal_rejects_invalid_base_version_and_fingerprint():
    server = make_server()

    with pytest.raises(ValidationError):
        make_proposal(server, base_version=0)
    with pytest.raises(ValidationError):
        make_proposal(server, fingerprint="not-a-sha")
    with pytest.raises(ValidationError):
        make_proposal(server, fingerprint=" " * 64)


@pytest.mark.django_db
def test_proposal_status_transitions_are_restricted():
    server = make_server()
    proposal = make_proposal(server, fingerprint=fingerprint("transition"))

    proposal.transition_to(ChangeProposal.Status.ACCEPTED)
    assert proposal.status == ChangeProposal.Status.ACCEPTED
    with pytest.raises(ValidationError):
        proposal.transition_to(ChangeProposal.Status.REJECTED)
    with pytest.raises(ValidationError):
        proposal.transition_to("unknown")


@pytest.mark.django_db
def test_conflicted_proposal_can_return_to_pending():
    server = make_server()
    proposal = make_proposal(server, fingerprint=fingerprint("conflict"))

    proposal.transition_to(ChangeProposal.Status.CONFLICTED)
    proposal.transition_to(ChangeProposal.Status.PENDING)

    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING


@pytest.mark.django_db
def test_field_diff_add_and_remove_values():
    server = make_server()
    proposal = make_proposal(server, fingerprint=fingerprint("add-remove"))

    added = FieldDiff.objects.create(
        proposal=proposal,
        field_path="mods.list",
        change_type=FieldDiff.ChangeType.ADD,
        after_value="mekanism",
        position=0,
    )
    removed = FieldDiff.objects.create(
        proposal=proposal,
        field_path="mods.list",
        change_type=FieldDiff.ChangeType.REMOVE,
        before_value="thermal expansion",
        position=1,
    )

    assert added.before_value is None
    assert added.after_value == "mekanism"
    assert added.accepted is None
    assert removed.before_value == "thermal expansion"
    assert removed.after_value is None
    assert list(proposal.diffs.all()) == [added, removed]


@pytest.mark.django_db
def test_field_diff_rejects_wrong_values_for_change_type():
    server = make_server()
    proposal = make_proposal(server, fingerprint=fingerprint("invalid-diff"))

    with pytest.raises(ValidationError):
        FieldDiff.objects.create(
            proposal=proposal,
            field_path="wipe.last",
            change_type=FieldDiff.ChangeType.ADD,
            before_value="2026-01-01",
            after_value="2026-02-01",
            position=0,
        )
    with pytest.raises(ValidationError):
        FieldDiff.objects.create(
            proposal=proposal,
            field_path="wipe.last",
            change_type=FieldDiff.ChangeType.REMOVE,
            before_value=None,
            after_value="2026-02-01",
            position=0,
        )
    with pytest.raises(ValidationError):
        FieldDiff.objects.create(
            proposal=proposal,
            field_path=" ",
            change_type=FieldDiff.ChangeType.REPLACE,
            before_value="old",
            after_value="new",
            position=0,
        )


@pytest.mark.django_db
def test_field_diff_position_is_unique_per_proposal():
    server = make_server()
    proposal = make_proposal(server, fingerprint=fingerprint("position"))
    FieldDiff.objects.create(
        proposal=proposal,
        field_path="mods.list",
        change_type=FieldDiff.ChangeType.ADD,
        after_value="a",
        position=0,
    )

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            FieldDiff.objects.create(
                proposal=proposal,
                field_path="mods.list",
                change_type=FieldDiff.ChangeType.ADD,
                after_value="b",
                position=0,
            )


@pytest.mark.django_db
def test_decision_validates_paths_and_is_append_only():
    server = make_server()
    proposal = make_proposal(server, fingerprint=fingerprint("decision"))
    reviewer = make_reviewer()

    decision = ModerationDecision.objects.create(
        proposal=proposal,
        reviewer=reviewer,
        decision_type=ModerationDecision.DecisionType.PARTIALLY_ACCEPTED,
        accepted_paths=[" mods.list ", "wipe.last"],
        reason="  берем только часть  ",
        resulting_server_version=2,
    )

    assert decision.accepted_paths == ["mods.list", "wipe.last"]
    assert decision.reason == "берем только часть"
    with pytest.raises(ValidationError):
        decision.save()
    with pytest.raises(ValidationError):
        decision.delete()


@pytest.mark.django_db
def test_decision_rejects_inconsistent_accepted_paths():
    server = make_server()
    proposal = make_proposal(server, fingerprint=fingerprint("decision-invalid"))
    reviewer = make_reviewer()

    with pytest.raises(ValidationError):
        ModerationDecision.objects.create(
            proposal=proposal,
            reviewer=reviewer,
            decision_type=ModerationDecision.DecisionType.REJECTED,
            accepted_paths=["wipe.last"],
        )
    with pytest.raises(ValidationError):
        ModerationDecision.objects.create(
            proposal=proposal,
            reviewer=reviewer,
            decision_type=ModerationDecision.DecisionType.ACCEPTED,
            accepted_paths=[],
        )
    with pytest.raises(ValidationError):
        ModerationDecision.objects.create(
            proposal=proposal,
            reviewer=reviewer,
            decision_type=ModerationDecision.DecisionType.ACCEPTED,
            accepted_paths=["a", "a"],
        )
