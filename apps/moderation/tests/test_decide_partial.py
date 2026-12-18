"""Частичное принятие связанных полей (AUD-06.6).

Проверяет, что подмножество ``accepted_paths`` применяет только одобренные
типы изменений (mods.list, wipe.last/next, gameplay.<key>, скалярные поля) и
не затрагивает остальные поля предложения.
"""

import hashlib

import pytest
from django.contrib.auth import get_user_model

from apps.catalog.models import GameFeature, Server, ServerMod, WipeEvent
from apps.moderation.models import ChangeProposal, FieldDiff, ModerationDecision
from apps.moderation.service import decide_proposal


def make_user(*, role="admin", username="partial-admin"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
    )


def make_server(**overrides):
    data = {
        "slug": "partial-server",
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


@pytest.mark.django_db
def test_partial_accept_only_mods_leaves_wipe_untouched():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("mods.list", "add", None, {"name": "jei", "version": "12.0.0"}),
            ("wipe.last", "add", None, "2026-01-15"),
        ],
        fingerprint=hashlib.sha256(b"partial-mods-only").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["mods.list"])

    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    assert result.accepted_paths == ("mods.list",)
    assert result.resulting_server_version == 2
    assert ServerMod.objects.filter(
        server=server, mod__canonical_name="jei"
    ).exists()
    assert not WipeEvent.objects.filter(server=server).exists()


@pytest.mark.django_db
def test_partial_accept_only_wipe_leaves_mods_untouched():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("mods.list", "add", None, {"name": "jei", "version": "12.0.0"}),
            ("wipe.last", "add", None, "2026-01-15"),
        ],
        fingerprint=hashlib.sha256(b"partial-wipe-only").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["wipe.last"])

    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    assert result.accepted_paths == ("wipe.last",)
    assert not ServerMod.objects.filter(
        server=server, mod__canonical_name="jei"
    ).exists()
    wipe = WipeEvent.objects.get(server=server)
    assert wipe.status == WipeEvent.Status.OCCURRED
    assert wipe.occurred_at.date().isoformat() == "2026-01-15"


@pytest.mark.django_db
def test_partial_accept_only_gameplay_leaves_mods_untouched():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("mods.list", "add", None, {"name": "jei", "version": "12.0.0"}),
            ("gameplay.pvp", "add", None, "Есть PvP"),
        ],
        fingerprint=hashlib.sha256(b"partial-gameplay-only").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])

    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    assert result.accepted_paths == ("gameplay.pvp",)
    assert not ServerMod.objects.filter(
        server=server, mod__canonical_name="jei"
    ).exists()
    feature = GameFeature.objects.get(server=server, key="pvp")
    assert feature.value == "Есть PvP"


@pytest.mark.django_db
def test_partial_accept_one_of_two_gameplay_keys():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("gameplay.pvp", "add", None, "Есть PvP"),
            ("gameplay.grief", "add", None, "Запрещён грифер"),
        ],
        fingerprint=hashlib.sha256(b"partial-one-gameplay").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["gameplay.pvp"])

    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    assert GameFeature.objects.filter(server=server, key="pvp").exists()
    assert not GameFeature.objects.filter(server=server, key="grief").exists()


@pytest.mark.django_db
def test_partial_accept_scalar_leaves_related_untouched():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Исходное имя", "Новое имя"),
            ("mods.list", "add", None, {"name": "jei", "version": "12.0.0"}),
        ],
        fingerprint=hashlib.sha256(b"partial-scalar-only").hexdigest(),
    )

    result = decide_proposal(admin, proposal.pk, 1, ["name"])

    assert result.decision_type == ModerationDecision.DecisionType.PARTIALLY_ACCEPTED
    assert result.accepted_paths == ("name",)
    server.refresh_from_db()
    assert server.name == "Новое имя"
    assert not ServerMod.objects.filter(
        server=server, mod__canonical_name="jei"
    ).exists()


@pytest.mark.django_db
def test_accept_all_mixed_paths_applies_everything():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Исходное имя", "Новое имя"),
            ("mods.list", "add", None, {"name": "jei", "version": "12.0.0"}),
            ("wipe.next", "add", None, "2026-03-01"),
        ],
        fingerprint=hashlib.sha256(b"accept-all-mixed").hexdigest(),
    )

    result = decide_proposal(
        admin, proposal.pk, 1, ["name", "mods.list", "wipe.next"]
    )

    assert result.decision_type == ModerationDecision.DecisionType.ACCEPTED
    server.refresh_from_db()
    assert server.name == "Новое имя"
    assert ServerMod.objects.filter(
        server=server, mod__canonical_name="jei"
    ).exists()
    wipe = WipeEvent.objects.get(server=server)
    assert wipe.status == WipeEvent.Status.ANNOUNCED
    assert wipe.announced_for.date().isoformat() == "2026-03-01"
