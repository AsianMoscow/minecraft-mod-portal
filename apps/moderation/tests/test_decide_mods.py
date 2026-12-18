"""Применение и откат списка модов ``mods.list`` через модерацию (AUD-06.3)."""

import hashlib

import pytest
from django.contrib.auth import get_user_model

from apps.audit.models import AuditEvent
from apps.catalog.models import Mod, Server, ServerMod
from apps.moderation.models import ChangeProposal, FieldDiff, ModerationDecision
from apps.moderation.service import decide_proposal, revert_decision


def make_user(*, role="admin", username="mods-admin"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
    )


def make_server(**overrides):
    data = {
        "slug": "mods-server",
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


def _server_mod(server, name):
    return ServerMod.objects.filter(server=server, mod__canonical_name=name).first()


@pytest.mark.django_db
def test_accept_mods_add_creates_mod_and_servermod():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("mods.list", "add", None, {"name": "jei", "version": "12.0.0"})],
        fingerprint=hashlib.sha256(b"mods-add").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["mods.list"])

    assert result.decision_type == ModerationDecision.DecisionType.ACCEPTED
    assert result.resulting_server_version == 2
    server.refresh_from_db()
    assert server.version == 2
    assignment = _server_mod(server, "jei")
    assert assignment is not None
    assert assignment.mod_version == "12.0.0"
    assert Mod.objects.filter(canonical_name="jei").exists()
    event = AuditEvent.objects.get(verb="server.updated.v1")
    assert event.metadata_redacted["changed_fields"] == ["mods.list"]


@pytest.mark.django_db
def test_accept_mods_remove_deletes_only_assignment():
    admin = make_user()
    server = make_server()
    mod = Mod.objects.create(canonical_name="jei")
    ServerMod.objects.create(server=server, mod=mod, mod_version="12.0.0")
    proposal = make_proposal(
        server,
        [("mods.list", "remove", {"name": "jei", "version": "12.0.0"}, None)],
        fingerprint=hashlib.sha256(b"mods-remove").hexdigest(),
    )

    decide_proposal(admin, proposal.pk, 1, ["mods.list"])

    assert _server_mod(server, "jei") is None
    assert Mod.objects.filter(canonical_name="jei").exists()


@pytest.mark.django_db
def test_accept_mods_replace_updates_version():
    admin = make_user()
    server = make_server()
    mod = Mod.objects.create(canonical_name="jei")
    ServerMod.objects.create(server=server, mod=mod, mod_version="11.0.0")
    proposal = make_proposal(
        server,
        [
            (
                "mods.list",
                "replace",
                {"name": "jei", "version": "11.0.0"},
                {"name": "jei", "version": "12.0.0"},
            )
        ],
        fingerprint=hashlib.sha256(b"mods-replace").hexdigest(),
    )

    decide_proposal(admin, proposal.pk, 1, ["mods.list"])

    assignment = _server_mod(server, "jei")
    assert assignment is not None
    assert assignment.mod_version == "12.0.0"


@pytest.mark.django_db
def test_revert_mods_add_removes_assignment():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("mods.list", "add", None, {"name": "jei", "version": "12.0.0"})],
        fingerprint=hashlib.sha256(b"mods-add-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["mods.list"])
    assert _server_mod(server, "jei") is not None

    result = revert_decision(admin, decision.decision_id, "Ошибочно")

    assert result.resulting_server_version == 3
    assert _server_mod(server, "jei") is None
    assert result.restored_fields == ("mods.list",)


@pytest.mark.django_db
def test_revert_mods_remove_restores_assignment():
    admin = make_user()
    server = make_server()
    mod = Mod.objects.create(canonical_name="jei")
    ServerMod.objects.create(server=server, mod=mod, mod_version="12.0.0")
    proposal = make_proposal(
        server,
        [("mods.list", "remove", {"name": "jei", "version": "12.0.0"}, None)],
        fingerprint=hashlib.sha256(b"mods-remove-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["mods.list"])
    assert _server_mod(server, "jei") is None

    revert_decision(admin, decision.decision_id, "Ошибочно")

    assignment = _server_mod(server, "jei")
    assert assignment is not None
    assert assignment.mod_version == "12.0.0"


@pytest.mark.django_db
def test_revert_mods_replace_restores_version():
    admin = make_user()
    server = make_server()
    mod = Mod.objects.create(canonical_name="jei")
    ServerMod.objects.create(server=server, mod=mod, mod_version="11.0.0")
    proposal = make_proposal(
        server,
        [
            (
                "mods.list",
                "replace",
                {"name": "jei", "version": "11.0.0"},
                {"name": "jei", "version": "12.0.0"},
            )
        ],
        fingerprint=hashlib.sha256(b"mods-replace-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["mods.list"])
    assert _server_mod(server, "jei").mod_version == "12.0.0"

    revert_decision(admin, decision.decision_id, "Ошибочно")

    assert _server_mod(server, "jei").mod_version == "11.0.0"


@pytest.mark.django_db
def test_accept_multiple_mod_changes_and_revert_all():
    admin = make_user()
    server = make_server()
    mod = Mod.objects.create(canonical_name="existing")
    ServerMod.objects.create(server=server, mod=mod, mod_version="1.0.0")
    proposal = make_proposal(
        server,
        [
            ("mods.list", "add", None, {"name": "newmod", "version": None}),
            ("mods.list", "remove", {"name": "existing", "version": "1.0.0"}, None),
        ],
        fingerprint=hashlib.sha256(b"mods-multi").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["mods.list"])
    assert decision.decision_type == ModerationDecision.DecisionType.ACCEPTED
    assert _server_mod(server, "newmod") is not None
    assert _server_mod(server, "existing") is None

    revert_decision(admin, decision.decision_id, "Ошибочно")

    assert _server_mod(server, "newmod") is None
    assert _server_mod(server, "existing") is not None
