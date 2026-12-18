"""Блокировки связанных полей модерации (mods.list / wipe.* / gameplay.<key>)."""

import hashlib

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError

from apps.catalog.models import Server
from apps.moderation.models import (
    ChangeProposal,
    FieldDiff,
    ManualFieldLock,
    ModerationDecision,
)
from apps.moderation.service import (
    FieldLocked,
    ProposalService,
    decide_proposal,
    lock_field,
    unlock_field,
)


def make_user(*, role="admin", is_active=True, username="lock-rel-admin"):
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
        "slug": "lock-related-server",
        "name": "Исходное имя",
        "edition": "java",
        "minecraft_version": "1.20.1",
        "description": "Исходное описание",
        "visibility": "published",
        "version": 1,
    }
    data.update(overrides)
    return Server.objects.create(**data)


def make_proposal(server, diffs, *, fingerprint="c" * 64, base_version=1):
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
def test_lock_related_paths_are_accepted_and_reversible():
    admin = make_user()
    server = make_server()

    for path in ("mods.list", "wipe.last", "wipe.next", "gameplay.pvp"):
        lock = lock_field(admin, server.pk, path, "Проверено вручную")
        assert isinstance(lock, ManualFieldLock)
        assert lock.field_path == path
        assert ManualFieldLock.objects.filter(server=server, field_path=path).exists()
        unlock_field(admin, lock.pk)
        assert not ManualFieldLock.objects.filter(pk=lock.pk).exists()


@pytest.mark.django_db
def test_gameplay_lock_normalizes_key_case():
    admin = make_user()
    server = make_server()
    lock = lock_field(admin, server.pk, "gameplay.PvP", "Проверено")
    assert lock.field_path == "gameplay.pvp"
    assert ManualFieldLock.objects.filter(server=server, field_path="gameplay.pvp").exists()


@pytest.mark.django_db
def test_invalid_paths_still_rejected():
    admin = make_user()
    server = make_server()
    for path in ("", "   ", "modpack.name", "source.link", "gameplay.", "unknown.path"):
        with pytest.raises(ValidationError):
            lock_field(admin, server.pk, path)


@pytest.mark.django_db
def test_related_lock_blocks_decide_and_partial_accept_other_field():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("mods.list", "add", None, {"name": "jei", "version": None}),
            ("name", "replace", "Исходное имя", "Новое имя"),
        ],
        fingerprint=hashlib.sha256(b"rel-lock").hexdigest(),
    )
    lock = lock_field(admin, server.pk, "mods.list", "Проверено вручную")

    with pytest.raises(FieldLocked) as exc_info:
        decide_proposal(admin, proposal.pk, 1, ["mods.list"])
    assert exc_info.value.field_paths == ("mods.list",)
    server.refresh_from_db()
    assert server.version == 1
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()

    # Частичное принятие незаблокированного скалярного поля работает.
    result = decide_proposal(admin, proposal.pk, 1, ["name"])
    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    server.refresh_from_db()
    assert server.name == "Новое имя"
    assert server.version == 2

    unlock_field(admin, lock.pk)


@pytest.mark.django_db
def test_gameplay_lock_blocks_decide_on_normalized_path():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("gameplay.pvp", "add", None, "Да")],
        fingerprint=hashlib.sha256(b"gameplay-lock").hexdigest(),
    )
    lock = lock_field(admin, server.pk, "gameplay.PvP", "Проверено")

    with pytest.raises(FieldLocked) as exc_info:
        decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])
    assert exc_info.value.field_paths == ("gameplay.pvp",)
    server.refresh_from_db()
    assert server.version == 1

    unlock_field(admin, lock.pk)


@pytest.mark.django_db
def test_lock_field_requires_moderation_permission_for_related_paths():
    make_user()
    user = make_user(role="user", username="lock-rel-user")
    server = make_server()
    with pytest.raises(PermissionDenied):
        lock_field(user, server.pk, "mods.list")
    with pytest.raises(PermissionDenied):
        lock_field(user, server.pk, "gameplay.pvp")

    assert ProposalService.lock_field is lock_field
    assert ProposalService.unlock_field is unlock_field
