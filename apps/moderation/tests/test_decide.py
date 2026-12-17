import hashlib

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError

from apps.audit.models import AuditEvent
from apps.catalog.editor import (
    ApprovedPatchContext,
    Conflict,
    apply_approved_patch,
)
from apps.catalog.models import Server
from apps.moderation.models import ChangeProposal, FieldDiff, ModerationDecision
from apps.moderation.service import DecisionResult, NotFound, ProposalService, decide_proposal


def make_user(*, role="user", is_active=True, username="actor"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
        is_active=is_active,
    )


def make_server(**overrides):
    data = {
        "slug": "moderation-server",
        "name": "Исходное имя",
        "edition": "java",
        "minecraft_version": "1.20.1",
        "description": "Исходное описание",
        "visibility": "published",
        "version": 1,
    }
    data.update(overrides)
    return Server.objects.create(**data)


def make_proposal(server, diffs, *, fingerprint="a" * 64, base_version=1):
    proposal = ChangeProposal.objects.create(
        server=server,
        base_version=base_version,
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


@pytest.mark.django_db
def test_accept_all_updates_server_decision_and_audit():
    admin = make_user(role="admin", username="mod-admin")
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Исходное имя", "Новое имя"),
            ("description", "replace", "Исходное описание", "Новое описание"),
        ],
        fingerprint=hashlib.sha256(b"accept").hexdigest(),
    )

    result = decide_proposal(
        admin,
        proposal.pk,
        1,
        ["description", "name"],
        "  Проверено  ",
    )

    assert ProposalService.version == "v1"
    assert ProposalService.decide_proposal is decide_proposal
    assert isinstance(result, DecisionResult)
    assert result.decision_type == ModerationDecision.DecisionType.ACCEPTED
    assert result.status == ChangeProposal.Status.ACCEPTED
    assert result.accepted_paths == ("description", "name")
    assert result.resulting_server_version == 2
    assert result.updated_server.version == 2
    server.refresh_from_db()
    assert server.name == "Новое имя"
    assert server.description == "Новое описание"
    assert server.version == 2
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.ACCEPTED
    assert proposal.reviewer_id == admin.pk
    decision = ModerationDecision.objects.get(pk=result.decision_id)
    assert decision.decision_type == ModerationDecision.DecisionType.ACCEPTED
    assert decision.accepted_paths == ["description", "name"]
    assert decision.reason == "Проверено"
    assert decision.resulting_server_version == 2
    event = AuditEvent.objects.get(verb="server.updated.v1")
    assert event.actor_id == admin.pk
    assert event.target_id == str(server.pk)
    assert event.metadata_redacted["changed_fields"] == ["description", "name"]
    assert event.metadata_redacted["proposal_id"] == proposal.pk
    assert event.metadata_redacted["decision_id"] == decision.pk


@pytest.mark.django_db
def test_partial_accept_applies_only_approved_paths():
    admin = make_user(role="admin", username="partial-admin")
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Исходное имя", "Частичное имя"),
            ("description", "replace", "Исходное описание", "Неодобренное описание"),
            ("minecraft_version", "replace", "1.20.1", "1.21.1"),
        ],
        fingerprint=hashlib.sha256(b"partial").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["name"], "Только название")

    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    assert result.status == ChangeProposal.Status.PARTIALLY_ACCEPTED
    assert result.accepted_paths == ("name",)
    server.refresh_from_db()
    assert server.name == "Частичное имя"
    assert server.description == "Исходное описание"
    assert server.minecraft_version == "1.20.1"
    assert server.version == 2
    decision = ModerationDecision.objects.get(pk=result.decision_id)
    assert decision.accepted_paths == ["name"]
    assert decision.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    assert decision.resulting_server_version == 2
    event = AuditEvent.objects.get(verb="server.updated.v1")
    assert event.metadata_redacted["changed_fields"] == ["name"]


@pytest.mark.django_db
def test_reject_changes_nothing_and_records_decision():
    admin = make_user(role="admin", username="reject-admin")
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Исходное имя", "Отклонённое имя")],
        fingerprint=hashlib.sha256(b"reject").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, [], "Не подтверждено")

    assert result.decision_type == ModerationDecision.DecisionType.REJECTED
    assert result.status == ChangeProposal.Status.REJECTED
    assert result.accepted_paths == ()
    assert result.resulting_server_version == 1
    assert result.updated_server is None
    server.refresh_from_db()
    assert server.name == "Исходное имя"
    assert server.version == 1
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.REJECTED
    assert proposal.reviewer_id == admin.pk
    decision = ModerationDecision.objects.get(pk=result.decision_id)
    assert decision.accepted_paths == []
    assert decision.reason == "Не подтверждено"
    assert not AuditEvent.objects.filter(verb="server.updated.v1").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("role,is_active", [("user", True), ("admin", False), ("user", False)])
def test_non_admin_or_inactive_actor_denied(role, is_active):
    actor = make_user(role=role, is_active=is_active, username=f"{role}-{is_active}")
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Исходное имя", "Чужое имя")],
        fingerprint=hashlib.sha256(f"{role}-{is_active}".encode()).hexdigest(),
    )

    with pytest.raises(PermissionDenied):
        decide_proposal(actor, proposal.pk, 1, ["name"])

    server.refresh_from_db()
    proposal.refresh_from_db()
    assert server.name == "Исходное имя"
    assert server.version == 1
    assert proposal.status == ChangeProposal.Status.PENDING
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()


@pytest.mark.django_db
def test_admin_id_is_resolved_and_guest_denied():
    admin = make_user(role="admin", username="id-admin")
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Исходное имя", "Имя по id")],
        fingerprint=hashlib.sha256(b"admin-id").hexdigest(),
    )
    assert decide_proposal(admin.pk, proposal.pk, 1, ["name"]).status == "accepted"

    other = make_server(slug="guest-server", name="Другое")
    second = make_proposal(
        other,
        [("name", "replace", "Другое", "Нельзя")],
        fingerprint=hashlib.sha256(b"guest").hexdigest(),
    )
    with pytest.raises(PermissionDenied):
        decide_proposal(None, second.pk, 1, ["name"])
    other.refresh_from_db()
    assert other.name == "Другое"


@pytest.mark.django_db
def test_unknown_duplicate_or_unsupported_paths_rejected_without_changes():
    admin = make_user(role="admin", username="invalid-admin")
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Исходное имя", "Новое имя"),
            ("mods.list", "add", None, {"name": "jei", "version": None}),
        ],
        fingerprint=hashlib.sha256(b"invalid-paths").hexdigest(),
    )

    for paths in (["missing"], ["name", "name"], ["mods.list"]):
        with pytest.raises(ValidationError):
            decide_proposal(admin, proposal.pk, 1, paths)
        proposal.refresh_from_db()
        assert proposal.status == ChangeProposal.Status.PENDING
    server.refresh_from_db()
    assert server.name == "Исходное имя"
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()

    with pytest.raises(ValidationError):
        decide_proposal(admin, proposal.pk, 1, "name")


@pytest.mark.django_db
def test_stale_version_conflict_leaves_everything_unchanged():
    admin = make_user(role="admin", username="conflict-admin")
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Исходное имя", "Новое имя")],
        fingerprint=hashlib.sha256(b"conflict").hexdigest(),
    )
    Server.objects.filter(pk=server.pk).update(version=2, name="Ручная правка")

    with pytest.raises(Conflict) as exc_info:
        decide_proposal(admin, proposal.pk, 1, ["name"])
    assert exc_info.value.expected_version == 1
    assert exc_info.value.current_version == 2
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()
    assert not AuditEvent.objects.filter(verb="server.updated.v1").exists()


@pytest.mark.django_db
def test_terminal_proposal_cannot_be_decided_again_and_not_found():
    admin = make_user(role="admin", username="terminal-admin")
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Исходное имя", "Новое имя")],
        fingerprint=hashlib.sha256(b"terminal").hexdigest(),
    )
    decide_proposal(admin, proposal.pk, 1, ["name"])
    with pytest.raises(ValidationError):
        decide_proposal(admin, proposal.pk, 2, [])
    with pytest.raises(NotFound):
        decide_proposal(admin, 999999, 1, [])


@pytest.mark.django_db
def test_server_editor_apply_approved_patch_requires_matching_context():
    admin = make_user(role="admin", username="context-admin")
    server = make_server()
    with pytest.raises(PermissionDenied):
        apply_approved_patch(object(), server.pk, 1, {"name": "X"}, 1)
    with pytest.raises(PermissionDenied):
        apply_approved_patch(
            ApprovedPatchContext(
                proposal_id=1,
                reviewer_id=admin.pk,
                accepted_paths=frozenset({"name"}),
            ),
            server.pk,
            1,
            {"name": "X"},
            2,
        )
    with pytest.raises(PermissionDenied):
        apply_approved_patch(
            ApprovedPatchContext(
                proposal_id=1,
                reviewer_id=admin.pk,
                accepted_paths=frozenset({"name"}),
            ),
            server.pk,
            1,
            {"description": "Y"},
            1,
        )
    server.refresh_from_db()
    assert server.name == "Исходное имя"
    assert server.version == 1
