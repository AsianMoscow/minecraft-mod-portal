"""Применение и откат событий вайпов ``wipe.last``/``wipe.next`` (AUD-06.4)."""

import hashlib
from datetime import UTC, datetime

import pytest
from django.contrib.auth import get_user_model

from apps.audit.models import AuditEvent
from apps.catalog.models import Server, WipeEvent
from apps.moderation.models import ChangeProposal, FieldDiff, ModerationDecision
from apps.moderation.service import decide_proposal, revert_decision


def make_user(*, role="admin", username="wipes-admin"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
    )


def make_server(**overrides):
    data = {
        "slug": "wipes-server",
        "name": "Исходное имя",
        "edition": "java",
        "minecraft_version": "1.20.1",
        "description": "Исходное описание",
        "visibility": "published",
        "version": 1,
    }
    data.update(overrides)
    return Server.objects.create(**data)


def make_proposal(server, diffs, *, fingerprint):
    proposal = ChangeProposal.objects.create(
        server=server,
        base_version=server.version,
        fingerprint=fingerprint,
    )
    for position, (path, change_type, before, after) in enumerate(diffs):
        FieldDiff.objects.create(
            proposal=proposal,
            field_path=path,
            change_type=change_type,
            before_value=before,
            after_value=after,
            position=position,
        )
    return proposal


def _dt(year, month, day):
    return datetime(year, month, day, tzinfo=UTC)


def _wipe(server, status):
    return WipeEvent.objects.filter(server=server, status=status)


@pytest.mark.django_db
def test_accept_wipe_last_add_creates_occurred_event():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("wipe.last", "add", None, "2026-01-15")],
        fingerprint=hashlib.sha256(b"wipe-last-add").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["wipe.last"])

    assert result.decision_type == ModerationDecision.DecisionType.ACCEPTED
    assert result.resulting_server_version == 2
    server.refresh_from_db()
    assert server.version == 2
    events = list(_wipe(server, WipeEvent.Status.OCCURRED))
    assert len(events) == 1
    assert events[0].occurred_at.date().isoformat() == "2026-01-15"
    event = AuditEvent.objects.get(verb="server.updated.v1")
    assert event.metadata_redacted["changed_fields"] == ["wipe.last"]


@pytest.mark.django_db
def test_accept_wipe_last_replace_updates_date():
    admin = make_user()
    server = make_server()
    WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=_dt(2026, 1, 10),
    )
    proposal = make_proposal(
        server,
        [("wipe.last", "replace", "2026-01-10", "2026-01-20")],
        fingerprint=hashlib.sha256(b"wipe-last-replace").hexdigest(),
    )

    decide_proposal(admin, proposal.pk, 1, ["wipe.last"])

    events = list(_wipe(server, WipeEvent.Status.OCCURRED))
    assert len(events) == 1
    assert events[0].occurred_at.date().isoformat() == "2026-01-20"


@pytest.mark.django_db
def test_accept_wipe_last_remove_deletes_event():
    admin = make_user()
    server = make_server()
    WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=_dt(2026, 1, 10),
    )
    proposal = make_proposal(
        server,
        [("wipe.last", "remove", "2026-01-10", None)],
        fingerprint=hashlib.sha256(b"wipe-last-remove").hexdigest(),
    )

    decide_proposal(admin, proposal.pk, 1, ["wipe.last"])

    assert _wipe(server, WipeEvent.Status.OCCURRED).count() == 0


@pytest.mark.django_db
def test_accept_wipe_next_add_creates_announced_event():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("wipe.next", "add", None, "2026-02-01")],
        fingerprint=hashlib.sha256(b"wipe-next-add").hexdigest(),
    )

    decide_proposal(admin, proposal.pk, 1, ["wipe.next"])

    events = list(_wipe(server, WipeEvent.Status.ANNOUNCED))
    assert len(events) == 1
    assert events[0].announced_for.date().isoformat() == "2026-02-01"
    assert events[0].occurred_at is None


@pytest.mark.django_db
def test_revert_wipe_last_add_removes_event():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("wipe.last", "add", None, "2026-01-15")],
        fingerprint=hashlib.sha256(b"wipe-last-add-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["wipe.last"])
    assert _wipe(server, WipeEvent.Status.OCCURRED).count() == 1

    result = revert_decision(admin, decision.decision_id, "Ошибочно")

    assert result.resulting_server_version == 3
    assert _wipe(server, WipeEvent.Status.OCCURRED).count() == 0
    assert result.restored_fields == ("wipe.last",)


@pytest.mark.django_db
def test_revert_wipe_last_replace_restores_date():
    admin = make_user()
    server = make_server()
    WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=_dt(2026, 1, 10),
    )
    proposal = make_proposal(
        server,
        [("wipe.last", "replace", "2026-01-10", "2026-01-20")],
        fingerprint=hashlib.sha256(b"wipe-last-replace-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["wipe.last"])
    assert (
        _wipe(server, WipeEvent.Status.OCCURRED)
        .first()
        .occurred_at.date()
        .isoformat()
        == "2026-01-20"
    )

    revert_decision(admin, decision.decision_id, "Ошибочно")

    assert (
        _wipe(server, WipeEvent.Status.OCCURRED)
        .first()
        .occurred_at.date()
        .isoformat()
        == "2026-01-10"
    )


@pytest.mark.django_db
def test_revert_wipe_next_add_removes_event():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("wipe.next", "add", None, "2026-02-01")],
        fingerprint=hashlib.sha256(b"wipe-next-add-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["wipe.next"])
    assert _wipe(server, WipeEvent.Status.ANNOUNCED).count() == 1

    revert_decision(admin, decision.decision_id, "Ошибочно")

    assert _wipe(server, WipeEvent.Status.ANNOUNCED).count() == 0
