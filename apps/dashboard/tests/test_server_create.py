import pytest
from django.test import Client

from apps.audit.models import AuditEvent
from apps.catalog.models import Server
from apps.dashboard.tests.test_control_layout import users  # noqa: F401


@pytest.mark.django_db
def test_admin_can_create_hidden_server_with_audit(users):  # noqa: F811
    admin, user = users
    client = Client()
    client.force_login(admin)
    get = client.get("/control/servers/new/")
    assert get.status_code == 200
    response = client.post(
        "/control/servers/new/",
        {"slug": "new-server", "name": "Новый сервер", "edition": "java", "visibility": "hidden"},
    )
    assert response.status_code == 302
    server = Server.objects.get(slug="new-server")
    assert server.visibility == Server.Visibility.HIDDEN
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.created.v1", target_id=str(server.pk)).exists()
    denied = Client()
    denied.force_login(user)
    assert denied.get("/control/servers/new/").status_code == 403
    denied_post = denied.post(
        "/control/servers/new/", {"slug": "bad", "name": "Bad", "edition": "java"}
    )
    assert denied_post.status_code == 403
    assert not Server.objects.filter(slug="bad").exists()


@pytest.mark.django_db
def test_create_form_returns_400_for_duplicate_slug(users):  # noqa: F811
    admin, _ = users
    Server.objects.create(slug="dup", name="Dup", edition=Server.Edition.JAVA)
    client = Client()
    client.force_login(admin)
    response = client.post(
        "/control/servers/new/",
        {"slug": "dup", "name": "Dup 2", "edition": "java", "visibility": "hidden"},
    )
    assert response.status_code == 400
    assert Server.objects.filter(slug="dup").count() == 1
