from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError

from apps.audit.models import AuditEvent
from apps.audit.recorder import REDACTED, AuditRecorder
from apps.catalog import editor
from apps.catalog.editor import CONTRACT_VERSION, ServerEditor, create_server
from apps.catalog.models import Server
from apps.catalog.reader import ServerSummary, get_server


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
        "slug": "new-server",
        "name": "Новый сервер",
        "edition": "java",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_editor_contract_namespace_and_create_defaults():
    admin = make_user(role="admin", username="admin")

    summary = ServerEditor.create_server(
        admin.pk,
        payload(minecraft_version=" 1.21.1 "),
        request_id="req-create-1",
    )

    assert CONTRACT_VERSION == "v1"
    assert ServerEditor.version == "v1"
    assert ServerEditor.create_server is create_server
    assert summary == ServerSummary(
        id=summary.id,
        slug="new-server",
        name="Новый сервер",
        edition="java",
        minecraft_version="1.21.1",
        loader=None,
        status_display_fields=None,
        last_wipe=None,
        website_url=None,
    )
    server = Server.objects.get(pk=summary.id)
    assert server.visibility == Server.Visibility.HIDDEN
    assert server.version == 1

    event = AuditEvent.objects.get()
    assert event.actor_type == AuditEvent.ActorType.USER
    assert event.actor_id == admin.pk
    assert event.verb == "server.created.v1"
    assert event.target_type == "server"
    assert event.target_id == str(server.pk)
    assert event.request_id == "req-create-1"
    assert event.metadata_redacted == {
        "slug": "new-server",
        "name": "Новый сервер",
        "edition": "java",
        "visibility": "hidden",
    }
    assert REDACTED not in str(event.metadata_redacted)


@pytest.mark.django_db
def test_admin_can_create_published_server_and_reader_returns_it():
    admin = make_user(role="admin", username="publisher")

    summary = create_server(
        admin.pk,
        payload(
            slug="public-server",
            name="Публичный",
            edition="bedrock",
            visibility="published",
            description="  Описание  ",
            logo="  https://example.com/logo.png ",
        ),
    )

    server = Server.objects.get(pk=summary.id)
    assert server.visibility == Server.Visibility.PUBLISHED
    assert server.description == "Описание"
    assert server.logo == "https://example.com/logo.png"
    assert get_server(server.pk) == summary


@pytest.mark.django_db
def test_generated_request_id_is_unique_and_not_empty():
    admin = make_user(role="admin", username="requester")

    first = create_server(admin.pk, payload(slug="first", name="Первый"))
    second = create_server(admin.pk, payload(slug="second", name="Второй"))

    request_ids = list(AuditEvent.objects.order_by("pk").values_list("request_id", flat=True))
    assert len(request_ids) == 2
    assert all(value and value.startswith("catalog.create_server:") for value in request_ids)
    assert len(set(request_ids)) == 2
    assert first.id != second.id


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
def test_guest_and_invalid_actor_are_rejected_without_writes(actor_factory):
    with pytest.raises(PermissionDenied):
        create_server(actor_factory(), payload())

    assert Server.objects.count() == 0
    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "is_active", "username"),
    [
        ("user", True, "regular"),
        ("admin", False, "inactive-admin"),
        ("user", False, "inactive-user"),
    ],
)
def test_non_admin_or_inactive_actor_are_rejected_without_writes(role, is_active, username):
    actor = make_user(role=role, is_active=is_active, username=username)

    with pytest.raises(PermissionDenied):
        create_server(actor.pk, payload())

    assert Server.objects.count() == 0
    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
def test_staff_flag_without_admin_role_cannot_create():
    User = get_user_model()
    staff = User.objects.create_user(
        username="staff",
        email="staff@example.com",
        password="strong-password-123",
        role="user",
        is_staff=True,
    )

    with pytest.raises(PermissionDenied):
        create_server(staff.pk, payload())

    assert Server.objects.count() == 0
    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad_payload",
    [
        None,
        [],
        "payload",
        {},
        payload(unknown_field="x"),
        payload(version=99),
        payload(slug=123),
        payload(slug="   "),
        payload(name="   "),
        payload(edition="unknown"),
        payload(visibility="unknown"),
        payload(slug="Bad Slug!"),
        payload(name="x" * 151),
    ],
)
def test_invalid_payload_is_rejected_without_writes(bad_payload):
    admin = make_user(role="admin", username="validator")

    with pytest.raises(ValidationError):
        create_server(admin.pk, bad_payload)

    assert Server.objects.count() == 0
    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
def test_duplicate_slug_is_rejected_without_extra_event():
    admin = make_user(role="admin", username="duplicator")
    create_server(admin.pk, payload(slug="same-slug", name="Первый"))

    with pytest.raises(ValidationError):
        create_server(admin.pk, payload(slug="same-slug", name="Второй"))

    assert Server.objects.count() == 1
    assert AuditEvent.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("error", [RuntimeError("audit down"), ValidationError("bad audit")])
def test_audit_failure_rolls_back_server_creation(error, monkeypatch):
    admin = make_user(role="admin", username="rollback-admin")
    calls = []

    def fail(*args, **kwargs):
        calls.append((args, kwargs))
        raise error

    monkeypatch.setattr(editor.AuditRecorder, "record_event", fail)

    with pytest.raises(type(error)):
        create_server(admin.pk, payload(slug="must-rollback", name="Откат"))

    assert len(calls) == 1
    assert Server.objects.count() == 0
    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
def test_audit_failure_does_not_leave_duplicate_slug_taken(monkeypatch):
    admin = make_user(role="admin", username="retry-admin")
    original = AuditRecorder.record_event

    def fail_once(*args, **kwargs):
        monkeypatch.setattr(editor.AuditRecorder, "record_event", original)
        raise RuntimeError("audit down")

    monkeypatch.setattr(editor.AuditRecorder, "record_event", fail_once)

    with pytest.raises(RuntimeError):
        create_server(admin.pk, payload(slug="retry-slug", name="Попытка"))

    summary = create_server(admin.pk, payload(slug="retry-slug", name="Повтор"))
    assert Server.objects.filter(pk=summary.id, slug="retry-slug").exists()
    assert AuditEvent.objects.count() == 1
