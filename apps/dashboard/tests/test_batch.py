import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse

from apps.audit.models import AuditEvent
from apps.catalog.models import Server
from apps.dashboard.batch import ConfirmationRequired, batch_proposals
from apps.moderation.models import ChangeProposal, FieldDiff, ManualFieldLock


def make_user(username="admin", role="admin"):
    return get_user_model().objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
        role=role,
    )


def make_server(slug="batch-server", *, visibility=Server.Visibility.PUBLISHED, version=1):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=visibility,
        version=version,
    )


def make_proposal(
    server,
    *,
    fingerprint,
    base_version=None,
    field="name",
    before="Старое",
    after="Новое",
    status=ChangeProposal.Status.PENDING,
):
    proposal = ChangeProposal.objects.create(
        server=server,
        base_version=server.version if base_version is None else base_version,
        fingerprint=fingerprint,
        status=status,
    )
    FieldDiff.objects.create(
        proposal=proposal,
        field_path=field,
        change_type="replace",
        before_value=before,
        after_value=after,
        position=0,
    )
    return proposal


@pytest.mark.django_db
def test_dry_run_previews_without_writes_and_confirm_required():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(server, fingerprint="a" * 64)

    preview = batch_proposals(admin, [proposal.pk], "accept", dry_run=True)
    assert preview.succeeded == 1
    assert preview.results[0].status == "would_accept"
    assert preview.dry_run is True
    assert AuditEvent.objects.count() == 0
    server.refresh_from_db()
    assert server.name == "Сервер batch-server"
    assert server.version == 1

    with pytest.raises(ConfirmationRequired):
        batch_proposals(admin, [proposal.pk], "accept", dry_run=False)
    assert AuditEvent.objects.count() == 0
    server.refresh_from_db()
    assert server.version == 1


@pytest.mark.django_db
def test_batch_accept_partial_failure_and_audit():
    admin = make_user()
    server = make_server()
    valid = make_proposal(server, fingerprint="b" * 64, after="Новое имя")
    # второй proposes stale base version after first mutation; make stale explicitly
    stale_server = make_server("stale", version=2)
    stale = make_proposal(
        stale_server, fingerprint="c" * 64, base_version=1, after="Другое"
    )

    result = batch_proposals(
        admin, [valid.pk, stale.pk], "accept", dry_run=False, confirm=True, note="пакетно"
    )

    assert result.succeeded == 1
    assert result.failed == 1
    statuses = {item.proposal_id: item for item in result.results}
    assert statuses[valid.pk].status == "accepted"
    assert statuses[stale.pk].error_code == "stale_version"
    server.refresh_from_db()
    assert server.name == "Новое имя"
    assert server.version == 2
    stale_server.refresh_from_db()
    assert stale_server.name == "Сервер stale"
    event = AuditEvent.objects.get(verb="moderation.batch_decided.v1")
    assert event.actor_id == admin.pk
    assert event.metadata_redacted["batch_id"] == result.batch_id
    assert event.metadata_redacted["succeeded"] == 1
    assert event.metadata_redacted["failed"] == 1


@pytest.mark.django_db
def test_batch_reject_and_terminal_status_failure():
    admin = make_user()
    server = make_server()
    proposal = make_proposal(server, fingerprint="d" * 64)
    result = batch_proposals(admin, [proposal.pk], "reject", dry_run=False, confirm=True)
    assert result.succeeded == 1
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.REJECTED
    server.refresh_from_db()
    assert server.version == 1

    preview = batch_proposals(admin, [proposal.pk], "reject", dry_run=True)
    assert preview.results[0].error_code == "terminal_status"


@pytest.mark.django_db
def test_batch_blocks_visibility_publish_and_locked_fields():
    admin = make_user()
    server = make_server(visibility=Server.Visibility.HIDDEN)
    publish = make_proposal(
        server,
        fingerprint="e" * 64,
        field="visibility",
        before="hidden",
        after="published",
    )
    locked_proposal = make_proposal(
        make_server("locked"), fingerprint="f" * 64, after="Заблокировано"
    )
    ManualFieldLock.objects.create(
        server=locked_proposal.server, field_path="name", locked_by=admin
    )

    result = batch_proposals(
        admin, [publish.pk, locked_proposal.pk], "accept", dry_run=False, confirm=True
    )
    assert result.succeeded == 0
    by_id = {item.proposal_id: item for item in result.results}
    assert by_id[publish.pk].error_code == "visibility_requires_individual_review"
    assert by_id[locked_proposal.pk].error_code == "field_locked"
    server.refresh_from_db()
    assert server.visibility == Server.Visibility.HIDDEN


@pytest.mark.django_db
def test_batch_permissions_ids_and_action_validation():
    admin = make_user()
    user = make_user("user", role="user")
    server = make_server()
    proposal = make_proposal(server, fingerprint="1" * 64)
    with pytest.raises(PermissionDenied):
        batch_proposals(user, [proposal.pk], "accept")
    with pytest.raises(ValidationError):
        batch_proposals(admin, [], "accept")
    with pytest.raises(ValidationError):
        batch_proposals(admin, ["bad"], "accept")
    with pytest.raises(ValidationError):
        batch_proposals(admin, [proposal.pk], "publish")
    result = batch_proposals(admin, [proposal.pk, proposal.pk], "accept", dry_run=True)
    assert len(result.results) == 1


@pytest.mark.django_db
def test_batch_ui_admin_only_preview_and_confirm():
    admin = make_user()
    user = make_user("user", role="user")
    server = make_server()
    proposal = make_proposal(server, fingerprint="2" * 64, after="Через UI")
    user_client = Client()
    user_client.force_login(user)
    assert user_client.get(reverse("dashboard:batch")).status_code == 403

    client = Client()
    client.force_login(admin)
    page = client.get(reverse("dashboard:batch"))
    assert page.status_code == 200
    assert "Предпросмотр (dry-run)" in page.content.decode()

    preview = client.post(
        reverse("dashboard:batch"),
        {"mode": "preview", "proposal_ids": [str(proposal.pk)], "action": "accept"},
    )
    assert preview.status_code == 200
    assert "Результат предпросмотра" in preview.content.decode()
    server.refresh_from_db()
    assert server.version == 1
    assert AuditEvent.objects.count() == 0

    no_confirm = client.post(
        reverse("dashboard:batch"),
        {"mode": "confirm", "proposal_ids": [str(proposal.pk)], "action": "accept"},
    )
    assert no_confirm.status_code == 400
    server.refresh_from_db()
    assert server.version == 1

    confirm = client.post(
        reverse("dashboard:batch"),
        {
            "mode": "confirm",
            "proposal_ids": [str(proposal.pk)],
            "action": "accept",
            "confirm": "1",
        },
    )
    assert confirm.status_code == 200
    assert "Результат выполнения" in confirm.content.decode()
    server.refresh_from_db()
    assert server.name == "Через UI"
    assert AuditEvent.objects.filter(verb="moderation.batch_decided.v1").count() == 1
