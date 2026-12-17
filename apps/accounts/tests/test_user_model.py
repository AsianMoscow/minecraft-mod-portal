import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError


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
def test_create_superuser_has_admin_flags():
    user = get_user_model().objects.create_superuser(
        username="admin",
        email="admin@example.com",
        password="strong-password-123",
    )
    assert user.is_staff is True
    assert user.is_superuser is True
    assert user.role == "admin"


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


def test_create_user_without_email_raises():
    with pytest.raises(ValueError, match="Email"):
        get_user_model().objects.create_user(
            username="noemail",
            email="",
            password="strong-password-123",
        )


def test_auth_user_model_is_accounts_user(settings):
    assert settings.AUTH_USER_MODEL == "accounts.User"
    assert get_user_model().__name__ == "User"
