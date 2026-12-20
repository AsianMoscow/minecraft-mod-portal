import json

import pytest
from django.core.exceptions import ValidationError

from apps.audit.models import MAX_METADATA_BYTES, AuditEvent
from apps.audit.recorder import CONTRACT_VERSION, REDACTED, AuditRecorder, EventId, record_event


@pytest.mark.django_db
def test_recorder_contract_namespace_and_event_id():
    event_id = AuditRecorder.record_event(
        "system",
        "server.created",
        "catalog.Server",
        "42",
        "req-1",
        metadata_safe={"source": "test"},
    )

    assert CONTRACT_VERSION == "v1"
    assert AuditRecorder.version == "v1"
    assert isinstance(event_id, int)
    assert AuditRecorder.record_event is record_event
    assert event_id == AuditEvent.objects.get().pk


@pytest.mark.django_db
def test_system_event_is_stored_with_all_fields():
    event_id = AuditRecorder.record_event(
        " system ",
        "server.created",
        "catalog.Server",
        "42",
        " req-1 ",
        before_hash="before",
        after_hash="after",
        metadata_safe={"source": "test"},
    )

    stored = AuditEvent.objects.get(pk=event_id)
    assert stored.actor_type == AuditEvent.ActorType.SYSTEM
    assert stored.actor_id is None
    assert stored.verb == "server.created"
    assert stored.target_type == "catalog.Server"
    assert stored.target_id == "42"
    assert stored.request_id == "req-1"
    assert stored.job_id is None
    assert stored.before_hash == "before"
    assert stored.after_hash == "after"
    assert stored.metadata_redacted == {"source": "test"}
    assert isinstance(event_id, int)


@pytest.mark.django_db
def test_user_event_stores_actor_id():
    event_id = record_event(
        7,
        "server.updated",
        "catalog.Server",
        "42",
        "req-2",
        metadata_safe={"changed": ["name"]},
    )

    stored = AuditEvent.objects.get(pk=event_id)
    assert stored.actor_type == AuditEvent.ActorType.USER
    assert stored.actor_id == 7
    assert stored.metadata_redacted == {"changed": ["name"]}
    assert type(event_id) is int
    assert EventId.__name__ == "EventId"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "actor",
    [None, True, False, 0, -1, "42", "admin", "user", "", 1.5, object()],
)
def test_invalid_actor_is_rejected_without_writing(actor):
    with pytest.raises(ValidationError):
        AuditRecorder.record_event(
            actor,
            "server.created",
            "catalog.Server",
            "42",
            "req-1",
            metadata_safe={},
        )

    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["verb", "target_type", "target_id", "request_id"])
def test_required_string_fields_reject_blank_without_writing(field):
    kwargs = {
        "actor_id_or_system": "system",
        "verb": "server.created",
        "target_type": "catalog.Server",
        "target_id": "42",
        "request_id": "req-1",
        "metadata_safe": {},
    }
    kwargs[field] = "   "

    with pytest.raises(ValidationError):
        AuditRecorder.record_event(**kwargs)

    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
def test_metadata_secrets_are_redacted_recursively_and_input_is_not_mutated():
    metadata = {
        "source": "crawler",
        "headers": {
            "Authorization": "Bearer top-secret",
            "Cookie": "sessionid=abc",
            "Set-Cookie": "csrftoken=xyz",
        },
        "password": "plain-password",
        "nested": {
            "apiKey": "key-123",
            "token": {"value": "nested-token"},
            "safe": "kept",
            "items": [{"accessToken": "list-token", "name": "mod"}],
        },
        "secret_value": "hidden",
        "count": 3,
    }
    original = json.loads(json.dumps(metadata))

    event_id = AuditRecorder.record_event(
        "system",
        "server.updated",
        "catalog.Server",
        "42",
        "req-1",
        metadata_safe=metadata,
    )

    stored = AuditEvent.objects.get(pk=event_id)
    saved = stored.metadata_redacted
    assert saved["source"] == "crawler"
    assert saved["count"] == 3
    assert saved["password"] == REDACTED
    assert saved["secret_value"] == REDACTED
    assert saved["headers"] == {
        "Authorization": REDACTED,
        "Cookie": REDACTED,
        "Set-Cookie": REDACTED,
    }
    assert saved["nested"] == {
        "apiKey": REDACTED,
        "token": REDACTED,
        "safe": "kept",
        "items": [{"accessToken": REDACTED, "name": "mod"}],
    }
    assert metadata == original
    serialized = json.dumps(saved, ensure_ascii=False)
    for secret in (
        "top-secret",
        "sessionid=abc",
        "csrftoken=xyz",
        "plain-password",
        "key-123",
        "nested-token",
        "list-token",
        "hidden",
    ):
        assert secret not in serialized


@pytest.mark.django_db
@pytest.mark.parametrize("metadata", [None, {}, {"source": "test"}])
def test_empty_and_none_metadata_are_supported(metadata):
    event_id = AuditRecorder.record_event(
        "system",
        "server.updated",
        "catalog.Server",
        "42",
        "req-1",
        metadata_safe=metadata,
    )

    expected = {} if metadata is None else metadata
    assert AuditEvent.objects.get(pk=event_id).metadata_redacted == expected


@pytest.mark.django_db
@pytest.mark.parametrize("metadata", [["bad"], "text", 42, {"bad": {1, 2}}, {1: "x"}])
def test_invalid_metadata_is_rejected_without_writing(metadata):
    with pytest.raises(ValidationError):
        AuditRecorder.record_event(
            "system",
            "server.updated",
            "catalog.Server",
            "42",
            "req-1",
            metadata_safe=metadata,
        )

    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
def test_metadata_size_limit_is_enforced_without_writing():
    with pytest.raises(ValidationError, match="превышает"):
        AuditRecorder.record_event(
            "system",
            "server.updated",
            "catalog.Server",
            "42",
            "req-1",
            metadata_safe={"text": "x" * MAX_METADATA_BYTES},
        )

    assert AuditEvent.objects.count() == 0


@pytest.mark.django_db
def test_repeated_request_returns_existing_event_without_duplicate():
    first = AuditRecorder.record_event(
        "system",
        "server.updated",
        "catalog.Server",
        "42",
        "req-idem",
        metadata_safe={"version": 1},
    )
    second = AuditRecorder.record_event(
        "system",
        "server.updated",
        "catalog.Server",
        "42",
        " req-idem ",
        metadata_safe={"version": 2},
    )

    assert second == first
    assert AuditEvent.objects.count() == 1
    assert AuditEvent.objects.get(pk=first).metadata_redacted == {"version": 1}


@pytest.mark.django_db
def test_repeated_job_key_returns_existing_event_without_duplicate():
    first = AuditRecorder.record_event(
        7,
        "backup.ready.v1",
        "backup_job",
        "9",
        "req-job",
        job_id="job-9",
    )
    second = AuditRecorder.record_event(
        7,
        "backup.ready.v1",
        "backup_job",
        "9",
        "req-job",
        job_id=" job-9 ",
    )

    assert second == first
    assert AuditEvent.objects.count() == 1
    assert AuditEvent.objects.get(pk=first).job_id == "job-9"


@pytest.mark.django_db
def test_different_operation_or_target_same_request_is_not_deduplicated():
    first = AuditRecorder.record_event("system", "server.created", "server", "1", "req-shared")
    second = AuditRecorder.record_event("system", "server.created", "server", "2", "req-shared")
    third = AuditRecorder.record_event("system", "server.updated", "server", "1", "req-shared")

    assert len({first, second, third}) == 3
    assert AuditEvent.objects.count() == 3


@pytest.mark.django_db
def test_blank_job_id_is_equivalent_to_absent():
    first = AuditRecorder.record_event("system", "server.updated", "server", "1", "req-blank")
    second = AuditRecorder.record_event(
        "system", "server.updated", "server", "1", "req-blank", job_id="   "
    )

    assert second == first
    assert AuditEvent.objects.count() == 1
    assert AuditEvent.objects.get(pk=first).job_id is None


@pytest.mark.django_db
@pytest.mark.parametrize("job_id", [123, ["job"], {"id": 1}])
def test_invalid_job_id_is_rejected_without_writing(job_id):
    with pytest.raises(ValidationError):
        AuditRecorder.record_event(
            "system", "server.updated", "server", "1", "req-job-invalid", job_id=job_id
        )

    assert AuditEvent.objects.count() == 0
