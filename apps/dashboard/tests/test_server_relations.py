import pytest
from django.test import Client

from apps.audit.models import AuditEvent
from apps.catalog.models import (
    GameFeature,
    MediaAsset,
    Modpack,
    Server,
    ServerLink,
    ServerMod,
    WipeEvent,
)
from apps.dashboard.tests.test_control_layout import users  # noqa: F401


def _server():
    return Server.objects.create(
        slug="relations-server", name="Relations", edition=Server.Edition.JAVA,
        visibility=Server.Visibility.PUBLISHED,
    )


@pytest.mark.django_db
def test_admin_can_edit_all_relation_types_with_audit(users):  # noqa: F811
    admin, _ = users
    server = _server()
    client = Client()
    client.force_login(admin)
    url = f"/control/servers/{server.pk}/edit/"
    posts = [
        {"relation_action": "add_mod", "name": "JEI", "version": "1.0"},
        {
            "relation_action": "add_wipe",
            "status": "occurred",
            "date": "2026-10-17T07:10",
            "note": "Осенний",
        },
        {"relation_action": "add_feature", "key": "PvP", "value": "Да"},
        {
            "relation_action": "add_link",
            "link_type": "website",
            "url": "https://loliland.ru/ru/",
            "is_official": "1",
        },
        {
            "relation_action": "add_media",
            "media_type": "image",
            "url": "https://loliland.ru/a.png",
            "attribution": "LoliLand",
        },
        {
            "relation_action": "add_modpack",
            "name": "Pack",
            "loader": "forge",
            "version": "1.7.10",
            "download_url": "",
        },
    ]
    for payload in posts:
        server.refresh_from_db()
        payload["expected_server_version"] = server.version
        response = client.post(url, payload)
        assert response.status_code == 302, payload
    server.refresh_from_db()
    assert server.version == 7
    assert ServerMod.objects.filter(server=server, mod__canonical_name="jei").exists()
    assert WipeEvent.objects.filter(server=server, status="occurred").exists()
    assert GameFeature.objects.filter(server=server, key="pvp").exists()
    assert ServerLink.objects.filter(server=server, is_official=True).exists()
    assert MediaAsset.objects.filter(server=server, media_type="image").exists()
    assert Modpack.objects.filter(server=server, loader="forge").exists()
    assert AuditEvent.objects.filter(
        verb="server.relations.changed.v1", target_id=str(server.pk)
    ).count() == 6


@pytest.mark.django_db
def test_relation_edit_validation_guest_and_csrf(users):  # noqa: F811
    admin, user = users
    server = _server()
    guest = Client()
    guest.force_login(user)
    assert guest.post(
        f"/control/servers/{server.pk}/edit/",
        {"relation_action": "add_feature", "key": "x", "value": "y", "expected_server_version": 1},
    ).status_code == 403
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(admin)
    assert csrf_client.post(
        f"/control/servers/{server.pk}/edit/",
        {"relation_action": "add_feature", "key": "x", "value": "y", "expected_server_version": 1},
    ).status_code == 403
    admin_client = Client()
    admin_client.force_login(admin)
    bad = admin_client.post(
        f"/control/servers/{server.pk}/edit/",
        {
            "relation_action": "add_link",
            "link_type": "website",
            "url": "javascript:alert(1)",
            "expected_server_version": 1,
        },
    )
    assert bad.status_code == 400
    server.refresh_from_db()
    assert server.version == 1
    assert not ServerLink.objects.filter(server=server).exists()
