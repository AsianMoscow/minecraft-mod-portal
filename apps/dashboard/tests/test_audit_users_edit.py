from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client

from apps.audit.models import AuditEvent
from apps.audit.recorder import AuditRecorder
from apps.catalog.models import Server
from apps.community.models import Report, Review
from apps.dashboard.tests.test_control_layout import users  # noqa: F401


def make_server(slug="edit-server", *, visibility=Server.Visibility.HIDDEN, version=1):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        minecraft_version="1.21.1",
        description="Старое описание",
        visibility=visibility,
        version=version,
    )


@pytest.mark.django_db
def test_users_page_is_admin_only_read_only(users):  # noqa: F811
    admin, user = users
    admin_client = Client()
    admin_client.force_login(admin)
    response = admin_client.get("/control/users/")
    body = response.content.decode()
    assert response.status_code == 200
    assert "player@example.com" in body
    assert "admin@example.com" in body
    assert admin_client.post("/control/users/").status_code == 405
    user_client = Client()
    user_client.force_login(user)
    assert user_client.get("/control/users/").status_code == 403


@pytest.mark.django_db
def test_community_page_lists_pending_reviews_and_open_reports(users):  # noqa: F811
    admin, user = users
    server = make_server(visibility=Server.Visibility.PUBLISHED)
    review = Review.objects.create(server=server, user=user, rating=4, body="Ожидает проверки")
    Report.objects.create(
        reporter=admin,
        target_type="review",
        target_id=review.pk,
        reason="Проверить содержание",
    )
    client = Client()
    client.force_login(admin)
    response = client.get("/control/community/")
    body = response.content.decode()
    assert response.status_code == 200
    assert "Ожидает проверки" in body
    assert "Проверить содержание" in body
    assert client.post("/control/community/").status_code == 405
    user_client = Client()
    user_client.force_login(user)
    assert user_client.get("/control/community/").status_code == 403


@pytest.mark.django_db
def test_audit_list_filters_pagination_detail_and_permissions(users):  # noqa: F811
    admin, user = users
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    for index in range(21):
        AuditRecorder.record_event(
            1,
            "server.updated.v1" if index == 20 else f"verb.{index}",
            "server",
            str(index + 1),
            f"req-{index}",
        )
    AuditEvent.objects.filter(verb="server.updated.v1").update(created_at=now)
    AuditEvent.objects.filter(verb="verb.0").update(created_at=now - timedelta(hours=1))

    client = Client()
    client.force_login(admin)
    response = client.get("/control/audit/")
    assert response.status_code == 200
    assert "server.updated.v1" in response.content.decode()
    filtered = client.get("/control/audit/?verb=server.updated.v1&target_type=server&target_id=21")
    assert filtered.status_code == 200
    body = filtered.content.decode()
    assert "server.updated.v1" in body
    assert "verb.0" not in body
    ranged = client.get("/control/audit/?date_from=2026-12-17T11:30:00&date_to=2026-12-17T12:30:00")
    assert ranged.status_code == 200
    page_two = client.get("/control/audit/?page=2")
    assert page_two.status_code == 200
    assert "Страница 2" in page_two.content.decode()
    invalid = client.get("/control/audit/?actor_id=bad&date_from=bad")
    assert invalid.status_code == 200
    assert "role=\"alert\"" in invalid.content.decode()

    event = AuditEvent.objects.get(verb="server.updated.v1")
    detail = client.get(f"/control/audit/{event.pk}/")
    assert detail.status_code == 200
    assert "server.updated.v1" in detail.content.decode()
    assert client.get("/control/audit/999999/").status_code == 404
    assert client.post("/control/audit/").status_code == 405

    user_client = Client()
    user_client.force_login(user)
    assert user_client.get("/control/audit/").status_code == 403
    assert user_client.get(f"/control/audit/{event.pk}/").status_code == 403


@pytest.mark.django_db
def test_server_list_and_edit_get_admin_only(users):  # noqa: F811
    admin, user = users
    server = make_server()
    client = Client()
    client.force_login(admin)
    listing = client.get("/control/servers/")
    assert listing.status_code == 200
    assert server.name in listing.content.decode()
    denied_method = client.post("/control/servers/")
    assert denied_method.status_code == 405
    assert denied_method.headers["Allow"] == "GET"
    edit = client.get(f"/control/servers/{server.pk}/edit/")
    body = edit.content.decode()
    assert edit.status_code == 200
    assert 'name="expected_server_version"' in body
    assert 'name="name"' in body
    assert 'name="csrfmiddlewaretoken"' in body
    user_client = Client()
    user_client.force_login(user)
    for visitor in (Client(), user_client):
        response = visitor.get("/control/servers/")
        assert response.status_code == 403
        assert server.name not in response.content.decode()
        assert server.slug not in response.content.decode()
    assert user_client.get(f"/control/servers/{server.pk}/edit/").status_code == 403


@pytest.mark.django_db
def test_server_edit_updates_writes_audit_and_handles_conflict(users):  # noqa: F811
    admin, user = users
    server = make_server()
    client = Client()
    client.force_login(admin)
    payload = {
        "expected_server_version": "1",
        "slug": "edit-server",
        "name": "Новое имя",
        "edition": "java",
        "minecraft_version": "1.21.1",
        "description": "Новое описание",
        "logo": "",
        "visibility": "published",
    }
    response = client.post(f"/control/servers/{server.pk}/edit/", payload)
    assert response.status_code == 302
    server.refresh_from_db()
    assert server.name == "Новое имя"
    assert server.version == 2
    assert server.visibility == Server.Visibility.PUBLISHED
    event = AuditEvent.objects.get(
        verb="server.updated.v1",
        target_type="server",
        target_id=str(server.pk),
    )
    assert event.actor_id == admin.pk
    assert event.metadata_redacted["changed_fields"] == [
        "description",
        "name",
        "visibility",
    ]

    server.refresh_from_db()
    conflict_payload = dict(payload, expected_server_version="1", name="Устаревшая правка")
    conflict = client.post(f"/control/servers/{server.pk}/edit/", conflict_payload)
    assert conflict.status_code == 409
    assert "версия" in conflict.content.decode().lower()
    server.refresh_from_db()
    assert server.name == "Новое имя"

    invalid = client.post(
        f"/control/servers/{server.pk}/edit/",
        dict(payload, expected_server_version="2", edition="invalid"),
    )
    assert invalid.status_code == 400
    assert "role=\"alert\"" in invalid.content.decode()

    user_client = Client()
    user_client.force_login(user)
    assert user_client.post(f"/control/servers/{server.pk}/edit/", payload).status_code == 403


@pytest.mark.django_db
def test_server_edit_requires_csrf(users):  # noqa: F811
    admin, _ = users
    server = make_server()
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    response = client.post(
        f"/control/servers/{server.pk}/edit/",
        {
            "expected_server_version": "1",
            "slug": "edit-server",
            "name": "Без токена",
            "edition": "java",
            "minecraft_version": "1.21.1",
            "description": "",
            "logo": "",
            "visibility": "hidden",
        },
    )
    assert response.status_code == 403
    server.refresh_from_db()
    assert server.name == "Сервер edit-server"
