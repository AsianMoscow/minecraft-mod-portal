import hashlib

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from apps.audit.models import AuditEvent
from apps.catalog.editor import ApprovedPatchContext, Conflict, apply_approved_patch
from apps.catalog.models import Server
from apps.moderation.models import (
    ChangeProposal,
    FieldDiff,
    ManualFieldLock,
    ModerationDecision,
)
from apps.moderation.service import (
    FieldLocked,
    NotFound,
    ProposalService,
    decide_proposal,
    lock_field,
    revert_decision,
    unlock_field,
)


def make_user(*, role="admin", is_active=True, username="lock-admin"):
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
        "slug": "lock-server",
        "name": "Исходное имя",
        "edition": "java",
        "minecraft_version": "1.20.1",
        "description": "Исходное описание",
        "visibility": "published",
        "version": 1,
    }
    data.update(overrides)
    return Server.objects.create(**data)


def make_proposal(server, diffs, *, fingerprint="b" * 64, base_version=1):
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
def test_lock_blocks_accepting_locked_field_and_partial_other_field_works():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Исходное имя", "Новое имя"),
            ("description", "replace", "Исходное описание", "Новое описание"),
        ],
    )
    lock = lock_field(admin, server.pk, "name", "Проверено вручную")
    assert isinstance(lock, ManualFieldLock)
    assert lock.locked_by_id == admin.pk
    assert ManualFieldLock.objects.filter(server=server, field_path="name").exists()

    with pytest.raises(FieldLocked) as exc_info:
        decide_proposal(admin, proposal.pk, 1, ["name"])
    assert exc_info.value.field_paths == ("name",)
    server.refresh_from_db()
    assert server.name == "Исходное имя"
    assert server.version == 1
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()

    result = decide_proposal(admin, proposal.pk, 1, ["description"])
    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    server.refresh_from_db()
    assert server.name == "Исходное имя"
    assert server.description == "Новое описание"

    unlock_field(admin, lock.pk)
    assert not ManualFieldLock.objects.filter(pk=lock.pk).exists()
    assert AuditEvent.objects.filter(verb="server.field_locked.v1").count() == 1
    assert AuditEvent.objects.filter(verb="server.field_unlocked.v1").count() == 1


@pytest.mark.django_db
def test_lock_field_permission_and_validation():
    admin = make_user()
    user = make_user(role="user", username="lock-user")
    server = make_server()
    with pytest.raises(PermissionDenied):
        lock_field(user, server.pk, "name")
    with pytest.raises(ValidationError):
        lock_field(admin, server.pk, "modpack.name")
    with pytest.raises(NotFound):
        lock_field(admin, 999999, "name")
    lock = lock_field(admin, server.pk, "name", "  причина  ")
    assert lock.reason == "причина"
    lock_again = lock_field(admin, server.pk, "name", "новая причина")
    assert lock_again.pk == lock.pk
    assert lock_again.reason == "новая причина"
    assert ProposalService.lock_field is lock_field
    assert ProposalService.unlock_field is unlock_field
    with pytest.raises(PermissionDenied):
        unlock_field(user, lock.pk)


@pytest.mark.django_db
def test_manual_field_lock_is_unique_per_server_and_path():
    admin = make_user()
    server = make_server()
    ManualFieldLock.objects.create(server=server, field_path="name", locked_by=admin)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            ManualFieldLock.objects.create(server=server, field_path="name", locked_by=admin)


@pytest.mark.django_db
def test_optimistic_race_second_apply_conflicts_without_overwrite():
    admin = make_user()
    server = make_server()
    context = ApprovedPatchContext(
        proposal_id=1,
        reviewer_id=admin.pk,
        accepted_paths=frozenset({"name"}),
        decision_id=1,
    )
    first = apply_approved_patch(context, server.pk, 1, {"name": "Первое имя"}, 1)
    assert first.version == 2
    with pytest.raises(Conflict) as exc_info:
        apply_approved_patch(context, server.pk, 1, {"name": "Второе имя"}, 1)
    assert exc_info.value.expected_version == 1
    assert exc_info.value.current_version == 2
    server.refresh_from_db()
    assert server.name == "Первое имя"
    assert server.version == 2
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 1


@pytest.mark.django_db
def test_revert_decision_restores_previous_value_without_erasing_history():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Исходное имя", "Новое имя"),
            ("description", "replace", "Исходное описание", "Новое описание"),
        ],
        fingerprint=hashlib.sha256(b"rollback").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["name"], "Принято имя")
    server.refresh_from_db()
    original_name = server.name

    result = revert_decision(admin, decision.decision_id, "  Ошибочное решение  ")

    assert result.original_decision_id == decision.decision_id
    server.refresh_from_db()
    assert server.name == "Исходное имя"
    assert server.description == "Исходное описание"
    assert server.version == 3
    assert original_name == "Новое имя"
    assert result.resulting_server_version == 3
    assert result.restored_fields == ("name",)
    assert ProposalService.revert_decision is revert_decision

    old_decision = ModerationDecision.objects.get(pk=decision.decision_id)
    assert old_decision.reason == "Принято имя"
    rollback_decision = ModerationDecision.objects.get(pk=result.decision_id)
    assert rollback_decision.proposal_id == result.proposal_id
    assert rollback_decision.reason == "Ошибочное решение"
    assert rollback_decision.accepted_paths == ["name"]
    rollback_proposal = ChangeProposal.objects.get(pk=result.proposal_id)
    assert rollback_proposal.status == ChangeProposal.Status.ACCEPTED
    assert rollback_proposal.base_version == 2
    assert rollback_proposal.diffs.get().before_value == "Новое имя"
    assert rollback_proposal.diffs.get().after_value == "Исходное имя"
    event = AuditEvent.objects.get(verb="moderation.decision.reverted.v1")
    assert event.actor_id == admin.pk
    assert event.target_id == str(old_decision.pk)
    assert event.metadata_redacted["rollback_decision_id"] == rollback_decision.pk
    assert event.metadata_redacted["restored_fields"] == ["name"]


@pytest.mark.django_db
def test_revert_decision_handles_add_and_remove_and_rejects_bad_cases():
    admin = make_user()
    user = make_user(role="user", username="revert-user")
    server = make_server()
    remove_proposal = make_proposal(
        server,
        [("description", "remove", "Исходное описание", None)],
        fingerprint=hashlib.sha256(b"remove-rollback").hexdigest(),
    )
    decision = decide_proposal(admin, remove_proposal.pk, 1, ["description"])
    server.refresh_from_db()
    assert server.description == ""
    assert server.version == 2
    with pytest.raises(PermissionDenied):
        revert_decision(user, decision.decision_id, "нельзя")
    revert_decision(admin, decision.decision_id, "Вернуть описание")
    server.refresh_from_db()
    assert server.description == "Исходное описание"
    assert server.version == 3

    reject_proposal = make_proposal(
        server,
        [("description", "replace", "Исходное описание", "Другое")],
        fingerprint=hashlib.sha256(b"reject-rollback").hexdigest(),
        base_version=3,
    )
    rejected = decide_proposal(admin, reject_proposal.pk, 3, [])
    with pytest.raises(ValidationError):
        revert_decision(admin, rejected.decision_id, "нечего откатывать")
    with pytest.raises(NotFound):
        revert_decision(admin, 999999, "нет решения")

    manual = Server.objects.filter(pk=server.pk).update(version=4, name="Ручная правка")
    assert manual == 1
    rollback_proposal = make_proposal(
        server,
        [("name", "replace", "Ручная правка", "Из паука")],
        fingerprint=hashlib.sha256(b"stale-rollback").hexdigest(),
        base_version=4,
    )
    rollback_decision = decide_proposal(admin, rollback_proposal.pk, 4, ["name"])
    Server.objects.filter(pk=server.pk).update(version=6, name="Ещё правка")
    with pytest.raises(Conflict):
        revert_decision(admin, rollback_decision.decision_id, "устарело")
    server.refresh_from_db()
    assert server.name == "Ещё правка"


@pytest.mark.django_db
def test_revert_decision_respects_manual_lock():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Исходное имя", "Новое имя")],
        fingerprint=hashlib.sha256(b"lock-rollback").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["name"])
    lock_field(admin, server.pk, "name", "Ручная правка")
    with pytest.raises(FieldLocked) as exc_info:
        revert_decision(admin, decision.decision_id, "Откат")
    assert exc_info.value.field_paths == ("name",)
    server.refresh_from_db()
    assert server.name == "Новое имя"
    assert server.version == 2
    assert not ChangeProposal.objects.filter(pk__gt=proposal.pk).exists()
