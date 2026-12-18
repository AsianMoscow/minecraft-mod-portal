import hashlib

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

from apps.audit.models import AuditEvent
from apps.catalog.models import Server
from apps.crawler.models import CrawlRun, CrawlSource
from apps.moderation.models import ChangeProposal, FieldDiff, ManualFieldLock, ModerationDecision
from apps.moderation.service import lock_field

ADMIN_QUEUE_URL = "/control/moderation/"


def make_user(*, role="user", username="actor"):
    User = get_user_model()
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="strong-password-123",
        role=role,
    )


def make_server(**overrides):
    data = {
        "slug": "ui-server",
        "name": "Сервер для модерации",
        "edition": "java",
        "minecraft_version": "1.20.1",
        "description": "Описание",
        "visibility": "published",
        "version": 1,
    }
    data.update(overrides)
    return Server.objects.create(**data)


def make_proposal(server, diffs, *, fingerprint="b" * 64, base_version=1, source_run=None):
    proposal = ChangeProposal.objects.create(
        server=server,
        base_version=base_version,
        fingerprint=fingerprint,
        source_run=source_run,
    )
    for position, (path, change_type, before, after) in enumerate(diffs):
        FieldDiff.objects.create(
            proposal=proposal,
            field_path=path,
            change_type=change_type,
            before_value=before,
            after_value=after,
            position=position,
        )
    return proposal


@pytest.fixture
def admin(db):
    return make_user(role="admin", username="admin")


@pytest.fixture
def player(db):
    return make_user(username="player")


@pytest.mark.django_db
def test_queue_and_detail_show_proposal_diff_source_and_history(admin):
    server = make_server()
    source = CrawlSource.objects.create(
        server=server,
        url="https://example.com/server-page",
        is_approved=True,
    )
    run = CrawlRun.objects.create(source=source)
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Старое имя", "Новое имя"),
            ("description", "replace", "Старое описание", "Новое описание"),
        ],
        source_run=run,
    )
    client = Client()
    client.force_login(admin)

    response = client.get(ADMIN_QUEUE_URL)
    assert response.status_code == 200
    html = response.content.decode()
    assert "Очередь" in html
    assert "Сервер для модерации" in html
    assert f"/control/moderation/proposals/{proposal.pk}/" in html
    assert "https://example.com/server-page" in html
    assert 'aria-current="page"' in html

    detail = client.get(reverse("moderation:proposal-detail", args=[proposal.pk]))
    assert detail.status_code == 200
    detail_html = detail.content.decode()
    assert "Старое имя" in detail_html
    assert "Новое имя" in detail_html
    assert "Старое описание" in detail_html
    assert "Новое описание" in detail_html
    assert "https://example.com/server-page" in detail_html
    assert "name" in detail_html
    assert "description" in detail_html
    assert "История решений" in detail_html
    assert "Решений по предложению пока нет." in detail_html
    assert "<script" not in detail_html


@pytest.mark.django_db
def test_ui_is_admin_only_and_get_only_for_list_and_detail(admin, player):
    server = make_server()
    proposal = make_proposal(server, [("name", "replace", "А", "Б")])
    detail_url = reverse("moderation:proposal-detail", args=[proposal.pk])
    decide_url = reverse("moderation:proposal-decide", args=[proposal.pk])
    for actor in (None, player):
        client = Client()
        if actor is not None:
            client.force_login(actor)
        assert client.get(ADMIN_QUEUE_URL).status_code == 403
        assert client.get(detail_url).status_code == 403
        assert client.post(decide_url, {}).status_code == 403

    client = Client()
    client.force_login(admin)
    assert client.post(ADMIN_QUEUE_URL).status_code == 405
    assert client.post(detail_url).status_code == 405
    assert client.get(decide_url).status_code == 405


@pytest.mark.django_db
def test_accept_all_via_post_updates_server_and_redirects_to_detail(admin):
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Сервер для модерации", "Принятое имя"),
            ("description", "replace", "Описание", "Принятое описание"),
        ],
        fingerprint=hashlib.sha256(b"ui-accept").hexdigest(),
    )
    client = Client()
    client.force_login(admin)
    response = client.post(
        reverse("moderation:proposal-decide", args=[proposal.pk]),
        {
            "action": "accept",
            "expected_server_version": "1",
            "accepted_paths": ["name", "description"],
            "decision_note": "Проверено администратором",
        },
        follow=True,
    )
    assert response.status_code == 200
    assert response.redirect_chain[-1][0] == reverse(
        "moderation:proposal-detail", args=[proposal.pk]
    )
    html = response.content.decode()
    assert "Решение сохранено: Принято." in html
    assert "Проверено администратором" in html
    server.refresh_from_db()
    assert server.name == "Принятое имя"
    assert server.description == "Принятое описание"
    assert server.version == 2
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.ACCEPTED
    assert proposal.reviewer_id == admin.pk
    decision = ModerationDecision.objects.get(proposal=proposal)
    assert decision.decision_type == "accepted"
    assert decision.accepted_paths == ["description", "name"]
    assert AuditEvent.objects.filter(verb="server.updated.v1").exists()


@pytest.mark.django_db
def test_reject_via_post_leaves_server_unchanged(admin):
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Сервер для модерации", "Отклонённое имя")],
        fingerprint=hashlib.sha256(b"ui-reject").hexdigest(),
    )
    client = Client()
    client.force_login(admin)
    response = client.post(
        reverse("moderation:proposal-decide", args=[proposal.pk]),
        {
            "action": "reject",
            "expected_server_version": "1",
            "accepted_paths": ["name"],
            "decision_note": "Не подтверждено",
        },
        follow=True,
    )
    assert response.status_code == 200
    assert "Решение сохранено: Отклонено." in response.content.decode()
    server.refresh_from_db()
    assert server.name == "Сервер для модерации"
    assert server.version == 1
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.REJECTED
    decision = ModerationDecision.objects.get(proposal=proposal)
    assert decision.decision_type == "rejected"
    assert decision.accepted_paths == []
    assert decision.resulting_server_version == 1
    assert decision.reason == "Не подтверждено"
    assert not AuditEvent.objects.filter(verb="server.updated.v1").exists()


@pytest.mark.django_db
def test_partial_accept_via_post_applies_only_selected_fields(admin):
    server = make_server()
    proposal = make_proposal(
        server,
        [
            ("name", "replace", "Сервер для модерации", "Частично принятое имя"),
            ("description", "replace", "Описание", "Непринятое описание"),
        ],
        fingerprint=hashlib.sha256(b"ui-partial").hexdigest(),
    )
    client = Client()
    client.force_login(admin)
    response = client.post(
        reverse("moderation:proposal-decide", args=[proposal.pk]),
        {
            "action": "accept",
            "expected_server_version": "1",
            "accepted_paths": ["name"],
        },
        follow=True,
    )
    assert response.status_code == 200
    assert "Решение сохранено: Принято частично." in response.content.decode()
    server.refresh_from_db()
    assert server.name == "Частично принятое имя"
    assert server.description == "Описание"
    assert server.version == 2
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PARTIALLY_ACCEPTED
    decision = ModerationDecision.objects.get(proposal=proposal)
    assert decision.decision_type == "partially_accepted"
    assert decision.accepted_paths == ["name"]


@pytest.mark.django_db
def test_locked_field_returns_conflict_and_does_not_change_data(admin):
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Сервер для модерации", "Новое имя")],
        fingerprint=hashlib.sha256(b"ui-locked").hexdigest(),
    )
    lock_field(admin, server.pk, "name", "Ручная блокировка")
    client = Client()
    client.force_login(admin)
    detail_url = reverse("moderation:proposal-detail", args=[proposal.pk])
    locked_list = client.get(detail_url).content.decode()
    assert "Заблокировано вручную" in locked_list
    response = client.post(
        reverse("moderation:proposal-decide", args=[proposal.pk]),
        {
            "action": "accept",
            "expected_server_version": "1",
            "accepted_paths": ["name"],
        },
    )
    assert response.status_code == 409
    html = response.content.decode()
    assert "Поля заблокированы вручную: name" in html
    server.refresh_from_db()
    assert server.name == "Сервер для модерации"
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()
    assert ManualFieldLock.objects.filter(server=server, field_path="name").exists()


@pytest.mark.django_db
def test_stale_version_returns_conflict_and_allows_retry_with_current_version(admin):
    server = make_server(version=3)
    proposal = make_proposal(
        server,
        [("name", "replace", "Сервер для модерации", "Новое имя")],
        fingerprint=hashlib.sha256(b"ui-conflict").hexdigest(),
    )
    client = Client()
    client.force_login(admin)
    detail_url = reverse("moderation:proposal-detail", args=[proposal.pk])
    detail = client.get(detail_url)
    assert detail.status_code == 200
    html = detail.content.decode()
    assert "Версия карточки сервера изменилась" in html
    assert 'name="expected_server_version" value="3"' in html
    response = client.post(
        reverse("moderation:proposal-decide", args=[proposal.pk]),
        {
            "action": "accept",
            "expected_server_version": "2",
            "accepted_paths": ["name"],
        },
    )
    assert response.status_code == 409
    assert "Конфликт версий сервера" in response.content.decode()
    server.refresh_from_db()
    assert server.version == 3
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()


@pytest.mark.django_db
def test_invalid_form_submissions_return_400_without_changes(admin):
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Сервер для модерации", "Новое имя")],
        fingerprint=hashlib.sha256(b"ui-validation").hexdigest(),
    )
    url = reverse("moderation:proposal-decide", args=[proposal.pk])
    client = Client()
    client.force_login(admin)
    cases = [
        {"action": "accept", "expected_server_version": "1"},
        {"action": "accept", "expected_server_version": "x", "accepted_paths": ["name"]},
        {"action": "other", "expected_server_version": "1", "accepted_paths": ["name"]},
        {"action": "accept", "expected_server_version": "1", "accepted_paths": ["unknown"]},
    ]
    for data in cases:
        response = client.post(url, data)
        assert response.status_code == 400
    server.refresh_from_db()
    assert server.name == "Сервер для модерации"
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING
    assert not ModerationDecision.objects.filter(proposal=proposal).exists()
    assert client.get(reverse("moderation:proposal-detail", args=[999999])).status_code == 404
    assert client.post(reverse("moderation:proposal-decide", args=[999999]), {}).status_code == 404


@pytest.mark.django_db
def test_csrf_is_enforced_for_decision_post(admin):
    server = make_server()
    proposal = make_proposal(
        server,
        [("name", "replace", "Сервер для модерации", "Новое имя")],
        fingerprint=hashlib.sha256(b"ui-csrf").hexdigest(),
    )
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin)
    response = client.post(
        reverse("moderation:proposal-decide", args=[proposal.pk]),
        {
            "action": "accept",
            "expected_server_version": "1",
            "accepted_paths": ["name"],
        },
    )
    assert response.status_code == 403
    proposal.refresh_from_db()
    assert proposal.status == ChangeProposal.Status.PENDING


@pytest.mark.django_db
def test_untrusted_text_is_escaped_in_queue_and_detail(admin):
    server = make_server(name="<script>alert(1)</script>")
    proposal = make_proposal(
        server,
        [
            ("description", "replace", "<b>было</b>", '<img src=x onerror="alert(2)">'),
        ],
        fingerprint=hashlib.sha256(b"ui-xss").hexdigest(),
    )
    client = Client()
    client.force_login(admin)
    for url in (
        ADMIN_QUEUE_URL,
        reverse("moderation:proposal-detail", args=[proposal.pk]),
    ):
        html = client.get(url).content.decode()
        assert "<script>alert(1)</script>" not in html
        assert "<img src=x onerror=" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
