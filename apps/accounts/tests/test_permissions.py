from dataclasses import asdict
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import Client, override_settings

from apps.accounts.permissions import (
    get_public_profile,
    has_permission,
    require_permission,
)


def _actor(role="user", *, authenticated=True, active=True):
    return SimpleNamespace(
        is_authenticated=authenticated,
        is_active=active,
        role=role,
    )


def test_user_role_cannot_manage_catalog():
    assert has_permission(_actor("user"), "catalog.manage") is False


def test_admin_role_can_manage_catalog():
    assert has_permission(_actor("admin"), "catalog.manage") is True


def test_anonymous_inactive_and_unknown_permission_are_denied():
    assert has_permission(_actor("admin", authenticated=False), "catalog.manage") is False
    assert has_permission(_actor("admin", active=False), "catalog.manage") is False
    assert has_permission(_actor("admin"), "unknown.permission") is False


@pytest.mark.parametrize(
    "permission",
    ["catalog.manage", "moderation.decide", "backup.export"],
)
def test_admin_only_permissions_deny_user_and_allow_admin(permission):
    assert has_permission(_actor("user"), permission) is False
    assert has_permission(_actor("admin"), permission) is True


def test_profile_view_self_allowed_for_user_and_admin():
    assert has_permission(_actor("user"), "profile.view_self") is True
    assert has_permission(_actor("admin"), "profile.view_self") is True


@pytest.mark.parametrize("role", ["user", "admin", "unknown"])
@pytest.mark.parametrize("permission", [
    "catalog.manage", "moderation.decide", "backup.export", "profile.view_self",
    "unknown.permission",
])
def test_denied_actors(role, permission):
    assert not has_permission(_actor(role, active=False), permission)
    assert not has_permission(_actor(role, authenticated=False), permission)
    if role == "unknown" or permission == "unknown.permission":
        assert not has_permission(_actor(role), permission)


def test_require_permission_raises_for_user():
    with pytest.raises(PermissionDenied):
        require_permission(_actor("user"), "catalog.manage")
    assert require_permission(_actor("admin"), "catalog.manage") is True


@override_settings(ROOT_URLCONF="apps.accounts.tests.urls")
@pytest.mark.django_db
def test_http_permission_matrix_user_403_admin_200():
    User = get_user_model()
    user = User.objects.create_user(
        username="player", email="player@example.com", password="strong-password-123"
    )
    admin = User.objects.create_user(
        username="admin",
        email="admin@example.com",
        password="strong-password-123",
        role="admin",
    )
    client = Client()
    assert client.get("/manage/").status_code == 403
    assert client.post("/manage/").status_code == 403
    client.force_login(user)
    assert client.get("/manage/").status_code == 403
    assert client.post("/manage/").status_code == 403
    client.force_login(admin)
    assert client.get("/manage/").status_code == 200
    assert client.post("/manage/").status_code == 200


@pytest.mark.django_db
def test_public_profile_excludes_private_fields():
    user = get_user_model().objects.create_user(
        username="player",
        email="player@example.com",
        password="strong-password-123",
        is_staff=True,
    )
    profile = get_public_profile(user.pk)
    assert profile is not None
    data = asdict(profile)
    assert set(data) == {"id", "username", "date_joined"}
    assert "player@example.com" not in str(data)
    assert "password" not in data


@pytest.mark.django_db
def test_public_profile_returns_none_for_missing_or_inactive():
    user = get_user_model().objects.create_user(
        username="blocked",
        email="blocked@example.com",
        password="strong-password-123",
        is_active=False,
    )
    assert get_public_profile(user.pk) is None
    assert get_public_profile(999999) is None
