import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.db import IntegrityError

from apps.accounts.permissions import has_permission


@pytest.mark.django_db
def test_create_user_hashes_password_and_defaults():
    user = get_user_model().objects.create_user(
        username="player",
        email="player@example.com",
        password="strong-password-123",
    )
    assert user.pk is not None
    assert user.check_password("strong-password-123")
    assert user.password != "strong-password-123"
    assert user.is_active is True
    assert user.is_staff is False
    assert user.is_superuser is False
    assert user.role == "user"


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["create_superuser", "acreate_superuser"])
def test_create_superuser_has_admin_flags(method):
    create = getattr(get_user_model().objects, method)
    user = (async_to_sync(create) if method.startswith("a") else create)(
        username="admin",
        email="admin@example.com",
        password="strong-password-123",
    )
    assert user.is_staff is True
    assert user.is_superuser is True
    assert user.role == "admin"
    assert has_permission(user, "catalog.manage")


@pytest.mark.parametrize("method", ["create_superuser", "acreate_superuser"])
def test_conflicting_role_before_db(method):
    create = getattr(get_user_model().objects, method)
    with pytest.raises(ValueError, match="role=admin"):
        (async_to_sync(create) if method.startswith("a") else create)(
            "conflict", email="conflict@example.com", role="user"
        )


@pytest.mark.django_db
def test_staff_without_catalog_access():
    staff = get_user_model().objects.create_user("staff", "staff@example.com", is_staff=True)
    assert not has_permission(staff, "catalog.manage")


@pytest.mark.django_db
def test_email_is_unique():
    users = get_user_model().objects
    users.create_user(username="first", email="same@example.com", password="strong-password-123")
    with pytest.raises(IntegrityError):
        users.create_user(
            username="second",
            email="same@example.com",
            password="strong-password-123",
        )


@pytest.mark.parametrize(
    "method", ["create_user", "acreate_user", "create_superuser", "acreate_superuser"]
)
@pytest.mark.parametrize("kwargs", [{}, {"email": ""}, {"email": "   "}])
def test_missing_email_rejected_before_db(method, kwargs):
    create = getattr(get_user_model().objects, method)
    with pytest.raises(ValueError, match="Email"):
        (async_to_sync(create) if method.startswith("a") else create)("noemail", **kwargs)


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["acreate_user", "acreate_superuser"])
def test_async_email_saved(method):
    users = get_user_model().objects
    user = async_to_sync(getattr(users, method))("valid", email="valid@EXAMPLE.COM")
    assert users.get(pk=user.pk).email == "valid@example.com"


def test_auth_user_model_is_accounts_user(settings):
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert get_user_model().__name__ == "User"
