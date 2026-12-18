import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse


@pytest.fixture
def users(db):
    User = get_user_model()
    admin = User.objects.create_user(
        username="admin",
        email="admin@example.com",
        password="strong-password-123",
        role="admin",
    )
    user = User.objects.create_user(
        username="player",
        email="player@example.com",
        password="strong-password-123",
    )
    return admin, user


@pytest.mark.django_db
def test_admin_gets_control_layout_with_accessible_sidebar(users):
    admin, _ = users
    client = Client()
    client.force_login(admin)
    response = client.get("/control/")
    assert response.status_code == 200
    html = response.content.decode()
    assert '<html lang="ru">' in html
    assert 'name="viewport"' in html
    assert 'class="skip-link"' in html
    assert 'aria-label="Разделы администрирования"' in html
    assert 'aria-current="page"' in html
    assert "Администратор: <strong>admin</strong>" in html
    assert 'href="/control/"' in html
    assert 'href="/control/moderation/"' in html
    assert 'action="/logout/"' in html
    assert "<script" not in html
    assert "grid-template-columns: 1fr" in html


@pytest.mark.django_db
def test_non_admin_and_anonymous_are_forbidden(users):
    _, user = users
    client = Client()
    for actor in (None, user):
        if actor is not None:
            client.force_login(actor)
        assert client.get("/control/").status_code == 403
        assert client.get("/control/moderation/").status_code == 403
        assert client.post("/control/").status_code in (403, 405)


@pytest.mark.django_db
def test_control_home_rejects_post_for_admin(users):
    admin, _ = users
    client = Client()
    client.force_login(admin)
    assert client.post("/control/").status_code == 405


@pytest.mark.django_db
def test_all_nav_sections_are_admin_only_and_have_active_state(users):
    admin, user = users
    admin_client = Client()
    admin_client.force_login(admin)
    user_client = Client()
    user_client.force_login(user)
    url = reverse("dashboard:crawler")
    response = admin_client.get(url)
    assert response.status_code == 200
    html = response.content.decode()
    assert "<h1>Источники веб-паука</h1>" in html
    form = html.split('<h1>Источники веб-паука</h1>', 1)[1].split("</form>", 1)[0]
    assert '<form method="post">' in form
    assert 'id="source-url" name="url"' in form
    assert 'name="csrfmiddlewaretoken"' in form
    assert f'href="{url}" aria-current="page"' in html
    assert user_client.get(url).status_code == 403
    for key in ["servers", "community", "audit", "users"]:
        url = reverse(f"dashboard:{key}")
        response = admin_client.get(url)
        assert response.status_code == 200
        assert user_client.get(url).status_code == 403
    backup_url = reverse("dashboard:backup")
    backup_response = admin_client.get(backup_url)
    assert backup_response.status_code == 200
    backup_html = backup_response.content.decode()
    assert "Резервные копии" in backup_html
    assert f'href="{backup_url}" aria-current="page"' in backup_html
    assert user_client.get(backup_url).status_code == 403
    moderation_url = reverse("moderation:proposal-list")
    moderation_response = admin_client.get(moderation_url)
    assert moderation_response.status_code == 200
    assert f'href="{moderation_url}" aria-current="page"' in moderation_response.content.decode()
    assert user_client.get(moderation_url).status_code == 403


@pytest.mark.django_db
def test_unknown_section_is_not_found_for_admin(users):
    admin, _ = users
    client = Client()
    client.force_login(admin)
    assert client.get("/control/unknown/").status_code == 404


def test_control_route_permissions_methods_and_csrf(users):
    admin, user = users
    guest = Client()
    player = Client()
    player.force_login(user)
    manager = Client()
    manager.force_login(admin)
    csrf_manager = Client(enforce_csrf_checks=True)
    csrf_manager.force_login(admin)

    # Несуществующий ID: доступ и метод проверяются до поиска объекта.
    routes = {
        "GET": [
            "dashboard:home", "dashboard:servers", "dashboard:community",
            "dashboard:audit", "dashboard:users", "backup:status",
            "moderation:proposal-list", "dashboard:audit-detail", "backup:download",
            "moderation:proposal-detail", "crawler:source-status", "crawler:run-status",
        ],
        "GET, POST": [
            "dashboard:batch", "dashboard:server-create", "dashboard:server-edit",
            "dashboard:crawler",
        ],
        "POST": ["backup:export", "moderation:proposal-decide", "crawler:manual-refresh"],
    }
    detail_routes = {
        "dashboard:audit-detail", "backup:download", "moderation:proposal-detail",
        "crawler:source-status", "crawler:run-status", "dashboard:server-edit",
        "moderation:proposal-decide", "crawler:manual-refresh",
    }
    for allowed, names in routes.items():
        for name in names:
            args = [999999] if name in detail_routes else []
            url = reverse(name, args=args)
            for client in (guest, player):
                assert client.get(url).status_code == 403, name
                assert client.post(url).status_code == 403, name
            if "GET" in allowed:
                assert manager.get(url).status_code == (404 if args else 200), name
            if "POST" in allowed:
                assert csrf_manager.post(url).status_code == 403, name
            invalid = {"GET": manager.post, "POST": manager.get, "GET, POST": manager.put}
            response = invalid[allowed](url)
            assert response.status_code == 405, name
            assert response.headers["Allow"] == allowed, name
