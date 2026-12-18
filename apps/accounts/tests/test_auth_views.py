import pytest
from django.contrib.auth import get_user_model
from django.test import Client


@pytest.fixture
def client():
    return Client()


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(
        username="player",
        email="player@example.com",
        password="strong-password-123",
    )


def test_home_is_public_and_links_login(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "/login/" in response.content.decode()


@pytest.mark.django_db
def test_login_page_has_csrf_token(client):
    response = client.get("/login/")
    assert response.status_code == 200
    assert "csrfmiddlewaretoken" in response.content.decode()


@pytest.mark.django_db
def test_login_with_valid_credentials_redirects_home(client, user):
    response = client.post(
        "/login/",
        {"username": "player", "password": "strong-password-123"},
    )
    assert response.status_code == 302
    assert response["Location"] == "/"
    assert client.session["_auth_user_id"] == str(user.pk)


@pytest.mark.django_db
def test_login_with_invalid_credentials_does_not_authenticate(client, user):
    response = client.post(
        "/login/",
        {"username": "player", "password": "wrong-password"},
    )
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session
    assert "Не удалось войти" in response.content.decode()


@pytest.mark.django_db
def test_logout_requires_post_and_clears_session(client, user):
    client.force_login(user)
    assert client.get("/logout/").status_code == 405
    response = client.post("/logout/")
    assert response.status_code == 302
    assert response["Location"] == "/login/"
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_authenticated_user_sees_username_on_home(client, user):
    client.force_login(user)
    response = client.get("/")
    assert response.status_code == 200
    assert "player" in response.content.decode()


@pytest.mark.django_db
def test_login_post_without_csrf_token_is_rejected(user):
    csrf_client = Client(enforce_csrf_checks=True)
    response = csrf_client.post(
        "/login/",
        {"username": "player", "password": "strong-password-123"},
    )
    assert response.status_code == 403
    assert "_auth_user_id" not in csrf_client.session


@pytest.mark.django_db
def test_logout_post_without_csrf_token_is_rejected(user):
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(user)
    response = csrf_client.post("/logout/")
    assert response.status_code == 403
    assert csrf_client.session["_auth_user_id"] == str(user.pk)


@pytest.mark.django_db
def test_login_with_csrf_token_succeeds(user):
    csrf_client = Client(enforce_csrf_checks=True)
    page = csrf_client.get("/login/")
    token = page.cookies["csrftoken"].value
    response = csrf_client.post(
        "/login/",
        {
            "username": "player",
            "password": "strong-password-123",
            "csrfmiddlewaretoken": token,
        },
    )
    assert response.status_code == 302
    assert csrf_client.session["_auth_user_id"] == str(user.pk)
