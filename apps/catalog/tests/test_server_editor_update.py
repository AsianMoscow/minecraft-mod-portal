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
    create_server,
    update_server,
)
from apps.catalog.models import (
    Modpack,
    Server,
    ServerLink,
    WipeEvent,
)
from apps.catalog.reader import NotFound, ServerSummary, get_server


def make_user(*, role="user", is_active=True, username="actor"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
        is_active=is_active,
    )


def payload(**overrides):
    data = {
        "slug": "update-server",
        "name": "Исходный сервер",
        "edition": "java",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_update_server_contract_and_audit():
    admin = make_user(role="admin", username="update-admin")
    created = create_server(
        admin.pk,
        payload(visibility="published", minecraft_version="1.20.1"),
    )

    result = update_server(
        admin.pk,
        created.id,
        1,
        {
            "name": "  Новое имя  ",
            "minecraft_version": " 1.21.1 ",
            "description": "  Описание  ",
        },
        request_id="req-update-1",
    )

    assert ServerEditor.version == "v1"
    assert ServerEditor.update_server is update_server
    assert isinstance(result, UpdatedServer)
    assert result.version == 2
    assert result.server == ServerSummary(
        id=created.id,
        slug="update-server",
        name="Новое имя",
        edition="java",
        minecraft_version="1.21.1",
        loader=None,
        status_display_fields=None,
        last_wipe=None,
        website_url=None,
    )
    server = Server.objects.get(pk=created.id)
    assert server.name == "Новое имя"
    assert server.description == "Описание"
    assert server.version == 2
    assert get_server(server.pk) == result.server

    event = AuditEvent.objects.get(verb="server.updated.v1")
    assert event.actor_type == AuditEvent.ActorType.USER
    assert event.actor_id == admin.pk
    assert event.target_type == "server"
    assert event.target_id == str(server.pk)
    assert event.request_id == "req-update-1"
    assert event.metadata_redacted == {
        "changed_fields": ["description", "minecraft_version", "name"],
        "slug": "update-server",
        "name": "Новое имя",
        "edition": "java",
        "visibility": "published",
        "version": 2,
    }


@pytest.mark.django_db
def test_update_server_returns_related_reader_fields_and_hides_archived():
    admin = make_user(role="admin", username="related-admin")
    created = create_server(admin.pk, payload(visibility="published"))
    server = Server.objects.get(pk=created.id)
    Modpack.objects.create(
        server=server,
        name="Fabric pack",
        loader="Fabric",
        download_url="https://example.com/pack.zip",
    )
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

    result = update_server(admin.pk, created.id, 1, {"visibility": "archived"})

    assert result.version == 2
    assert result.server.loader == "Fabric"
    assert result.server.last_wipe == datetime(2026, 12, 1, tzinfo=UTC)
    assert result.server.website_url == "https://example.com/"
    with pytest.raises(NotFound):
        get_server(created.id)


@pytest.mark.django_db
def test_generated_update_request_ids_are_unique():
    admin = make_user(role="admin", username="update-requester")
    created = create_server(admin.pk, payload())

    update_server(admin.pk, created.id, 1, {"name": "Первый"})
    update_server(admin.pk, created.id, 2, {"name": "Второй"})

    request_ids = list(
        AuditEvent.objects.filter(verb="server.updated.v1")
        .order_by("pk")
        .values_list("request_id", flat=True)
    )
    assert len(request_ids) == 2
    assert all(value and value.startswith("catalog.update_server:") for value in request_ids)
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
def test_update_guest_and_invalid_actor_are_rejected_without_writes(actor_factory):
    admin = make_user(role="admin", username="setter")
    created = create_server(admin.pk, payload())

    with pytest.raises(PermissionDenied):
        update_server(actor_factory(), created.id, 1, {"name": "Взлом"})

    server = Server.objects.get(pk=created.id)
    assert server.name == "Исходный сервер"
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "is_active", "username"),
    [
        ("user", True, "regular-updater"),
        ("admin", False, "inactive-updater"),
        ("user", False, "inactive-regular-updater"),
    ],
)
def test_update_non_admin_or_inactive_actor_are_rejected(role, is_active, username):
    actor = make_user(role=role, is_active=is_active, username=username)
    admin = make_user(role="admin", username="owner-admin")
    created = create_server(admin.pk, payload())

    with pytest.raises(PermissionDenied):
        update_server(actor.pk, created.id, 1, {"name": "Нельзя"})

    server = Server.objects.get(pk=created.id)
    assert server.name == "Исходный сервер"
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 0


@pytest.mark.django_db
def test_update_staff_flag_without_admin_role_is_rejected():
    User = get_user_model()
    staff = User.objects.create_user(
        username="staff-updater",
        email="staff-updater@example.com",
        password="strong-password-123",
        role="user",
        is_staff=True,
    )
    admin = make_user(role="admin", username="staff-owner")
    created = create_server(admin.pk, payload())

    with pytest.raises(PermissionDenied):
        update_server(staff.pk, created.id, 1, {"name": "Нельзя"})

    assert Server.objects.get(pk=created.id).name == "Исходный сервер"


@pytest.mark.django_db
@pytest.mark.parametrize("server_id", [None, True, 0, -1, "1", 1.5])
def test_update_invalid_server_id_is_rejected(server_id):
    admin = make_user(role="admin", username="bad-id")
    created = create_server(admin.pk, payload())

    with pytest.raises(ValidationError):
        update_server(admin.pk, server_id, 1, {"name": "Нельзя"})

    assert Server.objects.get(pk=created.id).version == 1


@pytest.mark.django_db
def test_update_missing_server_raises_not_found():
    admin = make_user(role="admin", username="missing-admin")

    with pytest.raises(NotFound):
        update_server(admin.pk, 999999, 1, {"name": "Нет сервера"})

    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("expected_version", [None, True, False, 0, -1, "1", 1.5])
def test_update_invalid_expected_version_is_rejected(expected_version):
    admin = make_user(role="admin", username="bad-version")
    created = create_server(admin.pk, payload())

    with pytest.raises(ValidationError):
        update_server(admin.pk, created.id, expected_version, {"name": "Нельзя"})

    assert Server.objects.get(pk=created.id).version == 1
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_patch",
    [
        None,
        [],
        "patch",
        {},
        {"unknown_field": "x"},
        {"version": 99},
        {"slug": 123},
        {"name": "   "},
        {"slug": "   "},
        {"edition": "unknown"},
        {"visibility": "unknown"},
        {"slug": "Bad Slug!"},
        {"name": "x" * 151},
    ],
)
def test_update_invalid_patch_is_rejected_without_writes(bad_patch):
    admin = make_user(role="admin", username="bad-patch")
    created = create_server(admin.pk, payload())

    with pytest.raises(ValidationError):
        update_server(admin.pk, created.id, 1, bad_patch)

    server = Server.objects.get(pk=created.id)
    assert server.name == "Исходный сервер"
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 0


@pytest.mark.django_db
def test_update_duplicate_slug_is_rejected_without_version_increment():
    admin = make_user(role="admin", username="slug-owner")
    first = create_server(admin.pk, payload(slug="first-update"))
    second = create_server(admin.pk, payload(slug="second-update"))

    with pytest.raises(ValidationError):
        update_server(admin.pk, second.id, 1, {"slug": "first-update"})

    assert Server.objects.get(pk=second.id).slug == "second-update"
    assert Server.objects.get(pk=second.id).version == 1
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 0
    assert first.slug == "first-update"


@pytest.mark.django_db
def test_stale_version_raises_conflict_without_writes():
    admin = make_user(role="admin", username="stale-admin")
    created = create_server(admin.pk, payload())
    update_server(admin.pk, created.id, 1, {"name": "Версия два"})

    with pytest.raises(Conflict) as exc_info:
        update_server(admin.pk, created.id, 1, {"name": "Устаревшая запись"})

    assert exc_info.value.expected_version == 1
    assert exc_info.value.current_version == 2
    server = Server.objects.get(pk=created.id)
    assert server.name == "Версия два"
    assert server.version == 2
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("error", [RuntimeError("audit down"), ValidationError("bad audit")])
def test_audit_failure_rolls_back_update(error, monkeypatch):
    admin = make_user(role="admin", username="rollback-updater")
    created = create_server(admin.pk, payload())

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(editor.AuditRecorder, "record_event", fail)

    with pytest.raises(type(error)):
        update_server(admin.pk, created.id, 1, {"name": "Откат", "slug": "rolled-back"})

    server = Server.objects.get(pk=created.id)
    assert server.name == "Исходный сервер"
    assert server.slug == "update-server"
    assert server.version == 1
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 0


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_updates_one_success_one_conflict():
    admin = make_user(role="admin", username="concurrent-admin")
    created = create_server(admin.pk, payload())

    barrier = threading.Barrier(2)
    results: list[tuple[object, ...]] = []
    lock = threading.Lock()

    def worker(suffix: str) -> None:
        try:
            barrier.wait(timeout=10)
            result = update_server(
                admin.pk,
                created.id,
                1,
                {"name": f"Параллельный {suffix}"},
            )
            with lock:
                results.append(("success", result.version, result.server.name))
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

    threads = [
        threading.Thread(target=worker, args=("A",)),
        threading.Thread(target=worker, args=("B",)),
    ]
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
    assert server.version == 2
    assert server.name == success[2]
    assert AuditEvent.objects.filter(verb="server.updated.v1").count() == 1


def test_audit_recorder_import_contract_unchanged():
    assert AuditRecorder.version == "v1"
