"""Применение и откат игровых особенностей ``gameplay.<key>`` (AUD-06.5)."""

import hashlib

import pytest
from django.contrib.auth import get_user_model

from apps.audit.models import AuditEvent
from apps.catalog.models import GameFeature, Server
from apps.moderation.models import ChangeProposal, FieldDiff, ModerationDecision
from apps.moderation.service import decide_proposal, revert_decision


def make_user(*, role="admin", username="gameplay-admin"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
    )


def make_server(**overrides):
    data = {
        "slug": "gameplay-server",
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


def _feature(server, key):
    return GameFeature.objects.filter(server=server, key=key)


@pytest.mark.django_db
def test_accept_gameplay_add_creates_feature():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("gameplay.pvp", "add", None, "Разрешён")],
        fingerprint=hashlib.sha256(b"gameplay-add").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])

    assert result.decision_type == ModerationDecision.DecisionType.ACCEPTED
    assert result.resulting_server_version == 2
    server.refresh_from_db()
    assert server.version == 2
    features = list(_feature(server, "pvp"))
    assert len(features) == 1
    assert features[0].value == "Разрешён"
    event = AuditEvent.objects.get(verb="server.updated.v1")
    assert event.metadata_redacted["changed_fields"] == ["gameplay.pvp"]


@pytest.mark.django_db
def test_accept_gameplay_replace_updates_value():
    admin = make_user()
    server = make_server()
    GameFeature.objects.create(server=server, key="pvp", value="Запрещён")
    proposal = make_proposal(
        server,
        [("gameplay.pvp", "replace", "Запрещён", "Разрешён")],
        fingerprint=hashlib.sha256(b"gameplay-replace").hexdigest(),
    )

    decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])

    features = list(_feature(server, "pvp"))
    assert len(features) == 1
    assert features[0].value == "Разрешён"


@pytest.mark.django_db
def test_accept_gameplay_remove_deletes_feature():
    admin = make_user()
    server = make_server()
    GameFeature.objects.create(server=server, key="pvp", value="Разрешён")
    proposal = make_proposal(
        server,
        [("gameplay.pvp", "remove", "Разрешён", None)],
        fingerprint=hashlib.sha256(b"gameplay-remove").hexdigest(),
    )

    decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])

    assert _feature(server, "pvp").count() == 0


@pytest.mark.django_db
def test_revert_gameplay_add_removes_feature():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [("gameplay.pvp", "add", None, "Разрешён")],
        fingerprint=hashlib.sha256(b"gameplay-add-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])
    assert _feature(server, "pvp").count() == 1

    result = revert_decision(admin, decision.decision_id, "Ошибочно")

    assert result.resulting_server_version == 3
    assert _feature(server, "pvp").count() == 0
    assert result.restored_fields == ("gameplay.pvp",)


@pytest.mark.django_db
def test_revert_gameplay_replace_restores_value():
    admin = make_user()
    server = make_server()
    GameFeature.objects.create(server=server, key="pvp", value="Запрещён")
    proposal = make_proposal(
        server,
        [("gameplay.pvp", "replace", "Запрещён", "Разрешён")],
        fingerprint=hashlib.sha256(b"gameplay-replace-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])
    assert _feature(server, "pvp").first().value == "Разрешён"

    revert_decision(admin, decision.decision_id, "Ошибочно")

    assert _feature(server, "pvp").first().value == "Запрещён"


@pytest.mark.django_db
def test_revert_gameplay_remove_restores_feature():
    admin = make_user()
    server = make_server()
    GameFeature.objects.create(server=server, key="pvp", value="Разрешён")
    proposal = make_proposal(
        server,
        [("gameplay.pvp", "remove", "Разрешён", None)],
        fingerprint=hashlib.sha256(b"gameplay-remove-revert").hexdigest(),
    )
    decision = decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])
    assert _feature(server, "pvp").count() == 0

    revert_decision(admin, decision.decision_id, "Ошибочно")

    features = list(_feature(server, "pvp"))
    assert len(features) == 1
    assert features[0].value == "Разрешён"
