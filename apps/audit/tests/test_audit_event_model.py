import json

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client
from django.utils import timezone

from apps.audit.models import MAX_METADATA_BYTES, AuditEvent


def event_data(**overrides):
    data = {
        "verb": "server.created",
        "target_type": "catalog.Server",
        "target_id": "42",
        "metadata_redacted": {"source": "test"},
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_system_event_created_and_read_with_defaults():
    event = AuditEvent.objects.create(**event_data())

    stored = AuditEvent.objects.get(pk=event.pk)
    assert stored.actor_type == AuditEvent.ActorType.SYSTEM
    assert stored.actor_id is None
    assert stored.verb == "server.created"
    assert stored.target_type == "catalog.Server"
    assert stored.target_id == "42"
    assert stored.request_id is None
    assert stored.job_id is None
    assert stored.before_hash is None
    assert stored.after_hash is None
    assert stored.metadata_redacted == {"source": "test"}
    assert stored.created_at is not None
    assert timezone.is_aware(stored.created_at)


@pytest.mark.django_db
def test_user_event_with_optional_fields_is_readable():
    event = AuditEvent.objects.create(
        actor_type=AuditEvent.ActorType.USER,
        actor_id=7,
        verb="server.updated",
        target_type="catalog.Server",
        target_id="42",
        request_id="req-1",
        job_id="job-2",
        before_hash="a" * 64,
        after_hash="b" * 64,
        metadata_redacted={"changed": ["name"]},
    )

    stored = AuditEvent.objects.get(pk=event.pk)
    assert stored.actor_type == "user"
    assert stored.actor_id == 7
    assert stored.request_id == "req-1"
    assert stored.job_id == "job-2"
    assert stored.before_hash == "a" * 64
    assert stored.after_hash == "b" * 64
    assert stored.metadata_redacted == {"changed": ["name"]}


@pytest.mark.django_db
def test_optional_strings_are_trimmed_and_empty_become_null():
    event = AuditEvent.objects.create(
        **event_data(
            verb="  server.updated  ",
            request_id="  ",
            job_id=" job-1 ",
            before_hash="",
            after_hash=" hash ",
        )
    )
    stored = AuditEvent.objects.get(pk=event.pk)
    assert stored.verb == "server.updated"
    assert stored.request_id is None
    assert stored.job_id == "job-1"
    assert stored.before_hash is None
    assert stored.after_hash == "hash"


@pytest.mark.django_db
def test_events_are_ordered_newest_first():
    first = AuditEvent.objects.create(**event_data(verb="first"))
    second = AuditEvent.objects.create(**event_data(verb="second"))

    assert list(AuditEvent.objects.values_list("pk", flat=True)) == [second.pk, first.pk]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "overrides",
    [
        {"actor_type": "user", "actor_id": None},
        {"actor_type": "system", "actor_id": 5},
    ],
)
def test_actor_consistency_is_checked_by_validation(overrides):
    event = AuditEvent(**event_data(**overrides))

    with pytest.raises(ValidationError):
        event.full_clean()
    with pytest.raises(ValidationError):
        event.save()
    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
def test_actor_consistency_is_enforced_by_database():
    event = AuditEvent.objects.create(**event_data())

    with pytest.raises(IntegrityError), transaction.atomic():
        AuditEvent.objects.filter(pk=event.pk).update(actor_type="user", actor_id=None)

    assert AuditEvent.objects.get(pk=event.pk).actor_type == "system"


@pytest.mark.django_db
def test_invalid_actor_type_is_rejected_by_validation_and_database():
    with pytest.raises(ValidationError):
        AuditEvent.objects.create(**event_data(actor_type="robot"))

    event = AuditEvent.objects.create(**event_data())
    with pytest.raises(IntegrityError), transaction.atomic():
        AuditEvent.objects.filter(pk=event.pk).update(actor_type="robot")
    assert AuditEvent.objects.get(pk=event.pk).actor_type == "system"


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["verb", "target_type", "target_id"])
def test_required_text_fields_reject_blank_and_enforce_database_check(field):
    with pytest.raises(ValidationError):
        AuditEvent.objects.create(**event_data(**{field: "   "}))

    event = AuditEvent.objects.create(**event_data())
    with pytest.raises(IntegrityError), transaction.atomic():
        AuditEvent.objects.filter(pk=event.pk).update(**{field: ""})
    assert AuditEvent.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("metadata", [None, [], "text", {"bad": {1, 2}}])
def test_metadata_must_be_json_object(metadata):
    event = AuditEvent(**event_data(metadata_redacted=metadata))
    if metadata is None:
        # None нормализуется в пустой объект.
        event.save()
        assert AuditEvent.objects.get(pk=event.pk).metadata_redacted == {}
        return
    with pytest.raises(ValidationError):
        event.full_clean()
    with pytest.raises(ValidationError):
        event.save()


@pytest.mark.django_db
def test_metadata_size_limit_is_enforced():
    payload = {"text": "x" * MAX_METADATA_BYTES}
    event = AuditEvent(**event_data(metadata_redacted=payload))
    with pytest.raises(ValidationError, match="превышает"):
        event.full_clean()
    assert AuditEvent.objects.count() == 0

    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    assert len(encoded.encode("utf-8")) > MAX_METADATA_BYTES


@pytest.mark.django_db
def test_event_cannot_be_updated_or_deleted_through_model():
    event = AuditEvent.objects.create(**event_data())

    event.verb = "tampered"
    with pytest.raises(RuntimeError, match="неизменяемо"):
        event.save()
    with pytest.raises(RuntimeError, match="неизменяемо"):
        event.delete()

    stored = AuditEvent.objects.get(pk=event.pk)
    assert stored.verb == "server.created"


@pytest.mark.django_db
def test_audit_event_is_not_registered_in_admin_ui():
    assert not admin.site.is_registered(AuditEvent)

    User = get_user_model()
    superuser = User.objects.create_superuser(
        username="root",
        email="root@example.com",
        password="strong-password-123",
    )
    client = Client()
    client.force_login(superuser)
    response = client.get("/django-admin/audit/auditevent/")
    assert response.status_code == 404
