import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection

from apps.audit.models import AuditEvent
from apps.audit.recorder import AuditRecorder
from apps.catalog import editor
from apps.catalog.editor import (
    Conflict,
    ServerEditor,
    UpdatedServer,
    archive_server,
    create_server,
    update_server,
)
from apps.catalog.models import (
    Endpoint,
    GameFeature,
    MediaAsset,
    Mod,
    Modpack,
    Server,
    ServerLink,
    ServerMod,
    WipeEvent,
)
from apps.catalog.reader import (
    NotFound,
    ServerFilters,
    ServerSummary,
    get_endpoint,
    get_public_version,
    get_server,
    list_servers,
)


def make_user(*, role="user", is_active=True, is_staff=False, username="actor"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
        is_active=is_active,
        is_staff=is_staff,
    )


def payload(**overrides):
    data = {
        "slug": "archive-server",
        "name": "Сервер для архива",
        "edition": "java",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_archive_server_contract_and_audit():
    admin = make_user(role="admin", username="archive-admin")
    created = create_server(admin.pk, payload(visibility="published"))
    server = Server.objects.get(pk=created.id)
    Modpack.objects.create(server=server, name="Fabric pack", loader="Fabric")
    WipeEvent.objects.create(
        server=server,
        wipe_type="map",
        occurred_at=datetime(2026, 12, 1, tzinfo=UTC),
        status=WipeEvent.Status.OCCURRED,
    )
    ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://example.com/",
        is_official=True,
    )

    result = archive_server(
        admin.pk,
        created.id,
        1,
        request_id="req-archive-1",
    )

    assert ServerEditor.version == "v1"
    assert ServerEditor.archive_server is archive_server
    assert isinstance(result, UpdatedServer)
    assert result.version == 2
    assert result.server == ServerSummary(
        id=created.id,
        slug="archive-server",
        name="Сервер для архива",
        edition="java",
        minecraft_version=None,
        loader="Fabric",
        status_display_fields=None,
        last_wipe=datetime(2026, 12, 1, tzinfo=UTC),
        website_url="https://example.com/",
    )
    server = Server.objects.get(pk=created.id)
    assert server.visibility == Server.Visibility.ARCHIVED
    assert server.version == 2
    with pytest.raises(NotFound):
        get_server(server.pk)
    with pytest.raises(NotFound):
        get_endpoint(server.pk)
    with pytest.raises(NotFound):
        get_public_version(server.pk)
    assert list(list_servers(ServerFilters()).items) == []

    event = AuditEvent.objects.get(verb="server.archived.v1")
    assert event.actor_type == AuditEvent.ActorType.USER
    assert event.actor_id == admin.pk
    assert event.target_type == "server"
    assert event.target_id == str(server.pk)
    assert event.request_id == "req-archive-1"
    assert event.metadata_redacted == {
        "slug": "archive-server",
        "name": "Сервер для архива",
        "edition": "java",
        "visibility": "archived",
        "version": 2,
    }


@pytest.mark.django_db
def test_archive_server_preserves_record_and_all_relations():
    admin = make_user(role="admin", username="relations-admin")
    created = create_server(admin.pk, payload(visibility="published"))
    server = Server.objects.get(pk=created.id)
    modpack = Modpack.objects.create(server=server, name="Pack", loader="Forge")
    mod = Mod.objects.create(canonical_name="sodium")
    server_mod = ServerMod.objects.create(
        server=server,
        modpack=modpack,
        mod=mod,
        mod_version="0.5.11",
    )
    endpoint = Endpoint.objects.create(
        server=server,
        hostname="Play.Example.COM.",
        port=25565,
        edition="java",
        is_primary=True,
    )
    wipe = WipeEvent.objects.create(
        server=server,
        wipe_type="economy",
        announced_for=datetime(2027, 1, 10, tzinfo=UTC),
        status=WipeEvent.Status.ANNOUNCED,
    )
    feature = GameFeature.objects.create(server=server, key="PvP", value="on")
    link = ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://example.com/",
    )
    media = MediaAsset.objects.create(
        server=server,
        media_type=MediaAsset.MediaType.IMAGE,
        file_or_external_url="https://example.com/image.png",
    )

    result = archive_server(admin.pk, created.id, 1)

    assert result.version == 2
    assert Server.objects.filter(pk=server.pk).exists()
    assert list(server.endpoints.all()) == [endpoint]
    assert list(server.modpacks.all()) == [modpack]
    assert list(server.server_mods.all()) == [server_mod]
    assert list(server.wipe_events.all()) == [wipe]
    assert list(server.game_features.all()) == [feature]
    assert list(server.links.all()) == [link]
    assert list(server.media_assets.all()) == [media]
    assert Mod.objects.filter(pk=mod.pk).exists()
    with pytest.raises(NotFound):
        get_server(server.pk)


@pytest.mark.django_db
def test_archive_hidden_server_is_allowed_for_admin():
    admin = make_user(role="admin", username="hidden-admin")
    created = create_server(admin.pk, payload())

    result = archive_server(admin.pk, created.id, 1)

    assert result.version == 2
    assert result.server.id == created.id
    server = Server.objects.get(pk=created.id)
    assert server.visibility == Server.Visibility.ARCHIVED
    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 1


@pytest.mark.django_db
def test_generated_archive_request_ids_are_unique():
    admin = make_user(role="admin", username="archive-requester")
    created = create_server(admin.pk, payload())

    archive_server(admin.pk, created.id, 1)
    archived = Server.objects.get(pk=created.id)
    archived.visibility = Server.Visibility.PUBLISHED
    archived.save()
    archive_server(admin.pk, created.id, 2)

    request_ids = list(
        AuditEvent.objects.filter(verb="server.archived.v1")
        .order_by("pk")
        .values_list("request_id", flat=True)
    )
    assert len(request_ids) == 2
    assert all(
        value and value.startswith("catalog.archive_server:") for value in request_ids
    )
    assert len(set(request_ids)) == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    "actor_factory",
    [
        lambda: None,
        lambda: SimpleNamespace(is_authenticated=False, is_active=False, role=None),
        lambda: True,
        lambda: 0,
        lambda: 999999,
        lambda: "admin",
    ],
)
def test_archive_guest_and_invalid_actor_are_rejected_without_writes(actor_factory):
    admin = make_user(role="admin", username="setter")
    created = create_server(admin.pk, payload(visibility="published"))

    with pytest.raises(PermissionDenied):
        archive_server(actor_factory(), created.id, 1)

    server = Server.objects.get(pk=created.id)
    assert server.visibility == Server.Visibility.PUBLISHED
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "is_active", "is_staff", "username"),
    [
        ("user", True, False, "regular-archiver"),
        ("admin", False, False, "inactive-archiver"),
        ("user", False, False, "inactive-regular-archiver"),
        ("user", True, True, "staff-regular-archiver"),
    ],
)
def test_archive_non_admin_or_inactive_actor_are_rejected(
    role, is_active, is_staff, username
):
    actor = make_user(
        role=role,
        is_active=is_active,
        is_staff=is_staff,
        username=username,
    )
    admin = make_user(role="admin", username="owner-admin")
    created = create_server(admin.pk, payload(visibility="published"))

    with pytest.raises(PermissionDenied):
        archive_server(actor.pk, created.id, 1)

    server = Server.objects.get(pk=created.id)
    assert server.visibility == Server.Visibility.PUBLISHED
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("server_id", "expected_version"),
    [
        (True, 1),
        ("1", 1),
        (0, 1),
        (None, 1),
        (1, True),
        (1, "1"),
        (1, 0),
        (1, None),
    ],
)
def test_archive_invalid_arguments_are_rejected(server_id, expected_version):
    admin = make_user(role="admin", username="invalid-args-admin")
    created = create_server(admin.pk, payload(visibility="published"))

    with pytest.raises(ValidationError):
        archive_server(admin.pk, server_id, expected_version)

    server = Server.objects.get(pk=created.id)
    assert server.visibility == Server.Visibility.PUBLISHED
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 0


@pytest.mark.django_db
def test_archive_missing_server_raises_not_found():
    admin = make_user(role="admin", username="missing-admin")

    with pytest.raises(NotFound):
        archive_server(admin.pk, 999999, 1)

    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 0


@pytest.mark.django_db
def test_archive_stale_version_conficts_without_change_or_event():
    admin = make_user(role="admin", username="stale-admin")
    created = create_server(admin.pk, payload(visibility="published"))
    update_server(admin.pk, created.id, 1, {"name": "Версия два"})

    with pytest.raises(Conflict) as exc_info:
        archive_server(admin.pk, created.id, 1)

    assert exc_info.value.expected_version == 1
    assert exc_info.value.current_version == 2
    server = Server.objects.get(pk=created.id)
    assert server.name == "Версия два"
    assert server.visibility == Server.Visibility.PUBLISHED
    assert server.version == 2
    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "error",
    [RuntimeError("audit down"), ValidationError("bad audit")],
)
def test_audit_failure_rolls_back_archive(error, monkeypatch):
    admin = make_user(role="admin", username="rollback-archiver")
    created = create_server(admin.pk, payload(visibility="published"))
    server = Server.objects.get(pk=created.id)
    endpoint = Endpoint.objects.create(
        server=server,
        hostname="play.example.com",
        port=25565,
        edition="java",
    )

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(editor.AuditRecorder, "record_event", fail)

    with pytest.raises(type(error)):
        archive_server(admin.pk, created.id, 1)

    server = Server.objects.get(pk=created.id)
    assert server.visibility == Server.Visibility.PUBLISHED
    assert server.version == 1
    assert Endpoint.objects.filter(pk=endpoint.pk).exists()
    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 0


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_archives_one_success_one_conflict():
    admin = make_user(role="admin", username="concurrent-archiver")
    created = create_server(admin.pk, payload(visibility="published"))
    server = Server.objects.get(pk=created.id)
    Endpoint.objects.create(
        server=server,
        hostname="play.example.com",
        port=25565,
        edition="java",
    )

    barrier = threading.Barrier(2)
    results: list[tuple[object, ...]] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            result = archive_server(admin.pk, created.id, 1)
            with lock:
                results.append(("success", result.version))
        except Conflict as exc:
            with lock:
                results.append(
                    ("conflict", exc.expected_version, exc.current_version)
                )
        except Exception as exc:  # pragma: no cover - диагностика неожиданного сбоя
            with lock:
                results.append(("error", type(exc).__name__, str(exc)))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert all(not thread.is_alive() for thread in threads)
    assert not [item for item in results if item[0] == "error"]
    assert sorted(item[0] for item in results) == ["conflict", "success"]
    success = next(item for item in results if item[0] == "success")
    conflict = next(item for item in results if item[0] == "conflict")
    assert success[1] == 2
    assert conflict[1:] == (1, 2)

    server = Server.objects.get(pk=created.id)
    assert server.visibility == Server.Visibility.ARCHIVED
    assert server.version == 2
    assert server.endpoints.count() == 1
    assert AuditEvent.objects.filter(verb="server.archived.v1").count() == 1


def test_audit_recorder_import_contract_unchanged():
    assert AuditRecorder.version == "v1"
