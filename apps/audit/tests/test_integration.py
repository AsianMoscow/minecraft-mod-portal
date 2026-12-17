import pytest
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.backup.exporter import request_export
from apps.catalog.editor import (
    Conflict,
    archive_server,
    create_server,
    update_server,
)
from apps.catalog.models import Server
from apps.moderation.models import ChangeProposal, FieldDiff
from apps.moderation.service import decide_proposal


def make_admin(username="audit-admin"):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role="admin",
    )


def server_payload(slug="audit-integration"):
    return {
        "slug": slug,
        "name": "Сервер аудита",
        "edition": "java",
        "minecraft_version": "1.21.1",
        "description": "Интеграционный тест",
        "logo": "",
        "visibility": "published",
    }


@pytest.mark.django_db
def test_catalog_actions_write_one_audit_event_each_and_conflict_writes_none():
    admin = make_admin()
    summary = create_server(admin.pk, server_payload(), request_id="int-create")
    server_id = summary.id

    created = AuditEvent.objects.get(verb="server.created.v1", target_id=str(server_id))
    assert created.actor_type == "user"
    assert created.actor_id == admin.pk
    assert created.target_type == "server"
    assert created.created_at is not None

    updated = update_server(
        admin.pk,
        server_id,
        1,
        {"name": "Новое имя"},
        request_id="int-update",
    )
    assert updated.version == 2
    event = AuditEvent.objects.get(verb="server.updated.v1", target_id=str(server_id))
    assert event.actor_id == admin.pk
    assert event.metadata_redacted["changed_fields"] == ["name"]

    with pytest.raises(Conflict):
        update_server(
            admin.pk,
            server_id,
            1,
            {"name": "Устаревшее имя"},
            request_id="int-conflict",
        )
    assert AuditEvent.objects.count() == 2

    archive_server(admin.pk, server_id, 2, request_id="int-archive")
    server = Server.objects.get(pk=server_id)
    assert server.visibility == Server.Visibility.ARCHIVED
    assert server.version == 3
    archive_event = AuditEvent.objects.get(
        verb="server.archived.v1", target_id=str(server_id)
    )
    assert archive_event.actor_id == admin.pk
    assert AuditEvent.objects.count() == 3


def make_pending_proposal(server, fingerprint_char):
    proposal = ChangeProposal.objects.create(
        server=server,
        base_version=server.version,
        fingerprint=fingerprint_char * 64,
    )
    FieldDiff.objects.create(
        proposal=proposal,
        field_path="name",
        change_type="replace",
        before_value="Старое имя",
        after_value="Новое имя",
        position=0,
    )
    return proposal


@pytest.mark.django_db
def test_moderation_accept_writes_one_event_and_reject_writes_none():
    admin = make_admin("moderation-admin")
    server = Server.objects.create(
        slug="moderation-audit",
        name="Старое имя",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.PUBLISHED,
    )
    proposal = make_pending_proposal(server, "a")

    result = decide_proposal(
        admin.pk,
        proposal.pk,
        server.version,
        ["name"],
        "Принято",
    )
    assert result.decision_type == "accepted"
    events = AuditEvent.objects.filter(
        verb="server.updated.v1",
        target_type="server",
        target_id=str(server.pk),
    )
    assert events.count() == 1
    event = events.get()
    assert event.actor_id == admin.pk
    assert event.metadata_redacted["proposal_id"] == proposal.pk
    assert event.metadata_redacted["decision_id"] == result.decision_id

    rejected_server = Server.objects.create(
        slug="moderation-rejected-audit",
        name="Прежнее имя",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.PUBLISHED,
    )
    rejected_proposal = make_pending_proposal(rejected_server, "b")
    rejected = decide_proposal(
        admin.pk,
        rejected_proposal.pk,
        rejected_server.version,
        [],
        "Отклонено",
    )
    assert rejected.decision_type == "rejected"
    assert not AuditEvent.objects.filter(target_id=str(rejected_server.pk)).exists()
    rejection_events = AuditEvent.objects.filter(
        verb="moderation.decision.rejected.v1",
        target_type="change_proposal",
        target_id=str(rejected_proposal.pk),
    )
    assert rejection_events.count() == 1
    rejection_event = rejection_events.get()
    assert rejection_event.actor_id == admin.pk
    assert rejection_event.metadata_redacted["decision_id"] == rejected.decision_id
    assert rejection_event.metadata_redacted["proposal_id"] == rejected_proposal.pk


@pytest.mark.django_db
def test_backup_request_writes_one_event_and_duplicate_active_writes_none():
    admin = make_admin("backup-admin")
    enqueued = []

    job = request_export(admin, enqueue=enqueued.append)
    assert job.created is True
    assert enqueued == [job.id]
    events = AuditEvent.objects.filter(
        verb="backup.requested.v1",
        target_type="backup_job",
        target_id=str(job.id),
    )
    assert events.count() == 1
    event = events.get()
    assert event.actor_id == admin.pk
    assert event.metadata_redacted == {
        "status": "queued",
        "requester_id": admin.pk,
    }

    duplicate = request_export(admin, enqueue=enqueued.append)
    assert duplicate.id == job.id
    assert duplicate.created is False
    assert enqueued == [job.id]
    assert AuditEvent.objects.filter(verb="backup.requested.v1").count() == 1


@pytest.mark.django_db
def test_failed_validation_writes_no_audit_event():
    admin = make_admin("validation-admin")
    with pytest.raises(ValidationError):
        create_server(admin.pk, server_payload(slug="invalid") | {"edition": "bad"})
    assert AuditEvent.objects.count() == 0
