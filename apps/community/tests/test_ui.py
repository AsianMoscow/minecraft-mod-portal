from datetime import timedelta

import pytest
from django.test import Client, override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Server
from apps.community.models import ModerationState, Report, Review


def make_user(username="user", *, role="user", is_active=True):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
        role=role,
        is_active=is_active,
    )


def make_server(slug="community-ui", *, visibility=Server.Visibility.PUBLISHED):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=visibility,
    )


def make_review(server, user, *, rating=5, body="Отличный сервер", state=ModerationState.APPROVED):
    review = Review.objects.create(server=server, user=user, rating=rating, body=body)
    if state != ModerationState.PENDING:
        Review.objects.filter(pk=review.pk).update(moderation_state=state)
        review.refresh_from_db()
    return review


@pytest.mark.django_db
def test_public_reviews_show_only_approved_and_escape_html(client):
    server = make_server()
    approved_user = make_user("approved")
    pending_user = make_user("pending")
    rejected_user = make_user("rejected")
    make_review(server, approved_user, rating=4, body='<script>alert("x")</script>')
    make_review(
        server,
        pending_user,
        rating=1,
        body="Скрытый ожидающий",
        state=ModerationState.PENDING,
    )
    make_review(
        server,
        rejected_user,
        rating=1,
        body="Скрытый отклонённый",
        state=ModerationState.REJECTED,
    )

    response = client.get("/servers/community-ui/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Средняя оценка:" in body
    assert "<strong>4,0</strong> из 5" in body
    assert "отзывов: <strong>1</strong>" in body
    assert "approved" in body
    assert "Оценка: <strong>4 из 5</strong>" in body
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in body
    assert '<script>alert("x")</script>' not in body
    assert "Скрытый ожидающий" not in body
    assert "Скрытый отклонённый" not in body


@pytest.mark.django_db
def test_pending_and_rejected_reviews_do_not_contribute_to_rating(client):
    server = make_server()
    make_review(server, make_user("pending"), rating=1, state=ModerationState.PENDING)
    make_review(server, make_user("rejected"), rating=1, state=ModerationState.REJECTED)

    response = client.get("/servers/community-ui/")
    body = response.content.decode()

    assert "Отзывов пока нет." in body
    assert "Средняя оценка:" not in body
    assert "Опубликованных отзывов пока нет." in body


@pytest.mark.django_db
def test_own_review_status_and_edit_form_are_shown(client):
    user = make_user("owner")
    server = make_server()
    make_review(server, user, rating=3, body="Мой отзыв", state=ModerationState.PENDING)
    client.force_login(user)

    response = client.get("/servers/community-ui/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Изменить свой отзыв" in body
    assert "Ожидает проверки" in body
    assert "Мой отзыв" in body
    assert 'value="3" selected' in body
    assert "Отправить отзыв" not in body
    assert "Пожаловаться на отзыв" not in body  # свой отзыв не published


@pytest.mark.django_db
def test_authenticated_user_sees_review_and_report_forms_with_labels(client):
    server = make_server()
    reviewer = make_user("reviewer")
    viewer = make_user("viewer")
    make_review(server, reviewer, rating=5, body="Хороший сервер")
    client.force_login(viewer)

    response = client.get("/servers/community-ui/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Оставить отзыв" in body
    assert "Отправить отзыв" in body
    assert 'for="review-rating"' in body
    assert 'for="review-body"' in body
    assert "Пожаловаться на отзыв" in body
    assert 'for="report-reason-' in body
    assert "Хороший сервер" in body


@pytest.mark.django_db
def test_guest_post_review_is_forbidden(client):
    server = make_server()

    response = client.post(
        "/servers/community-ui/reviews/",
        {"rating": "5", "body": "Гостевой отзыв"},
    )

    assert response.status_code == 403
    assert Review.objects.count() == 0
    assert server.pk


@pytest.mark.django_db
def test_inactive_user_post_review_is_forbidden(client):
    server = make_server()
    inactive = make_user("inactive", is_active=False)
    client.force_login(inactive)

    response = client.post(
        "/servers/community-ui/reviews/",
        {"rating": "5", "body": "Отзыв"},
    )

    assert response.status_code == 403
    assert Review.objects.count() == 0
    assert server.pk


@pytest.mark.django_db
def test_authorized_user_can_create_and_edit_own_review(client):
    user = make_user()
    server = make_server()
    client.force_login(user)

    response = client.post(
        "/servers/community-ui/reviews/",
        {"rating": "5", "body": "  Первый отзыв  "},
        follow=True,
    )

    assert response.status_code == 200
    assert "Отзыв отправлен на модерацию." in response.content.decode()
    review = Review.objects.get(server=server, user=user)
    assert review.rating == 5
    assert review.body == "Первый отзыв"
    assert review.moderation_state == ModerationState.PENDING

    Review.objects.filter(pk=review.pk).update(moderation_state=ModerationState.APPROVED)
    response = client.post(
        "/servers/community-ui/reviews/",
        {"rating": "4", "body": "Исправленный отзыв"},
        follow=True,
    )

    assert response.status_code == 200
    assert "Изменения сохранены: отзыв снова отправлен на модерацию." in response.content.decode()
    review.refresh_from_db()
    assert review.rating == 4
    assert review.body == "Исправленный отзыв"
    assert review.moderation_state == ModerationState.PENDING
    assert Review.objects.filter(server=server, user=user).count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        {"rating": "0", "body": "Текст"},
        {"rating": "6", "body": "Текст"},
        {"rating": "abc", "body": "Текст"},
        {"rating": "5", "body": "   "},
        {"rating": "5", "body": "x" * 4001},
    ],
)
def test_invalid_review_form_returns_400_and_keeps_no_record(client, payload):
    user = make_user()
    make_server()
    client.force_login(user)

    response = client.post("/servers/community-ui/reviews/", payload)

    assert response.status_code == 400
    body = response.content.decode()
    assert 'role="alert"' in body
    assert Review.objects.count() == 0


@pytest.mark.django_db
@override_settings(COMMUNITY_REVIEW_RATE_LIMIT=1, COMMUNITY_REVIEW_RATE_WINDOW_SECONDS=3600)
def test_review_rate_limit_returns_429_with_retry_after(client):
    user = make_user()
    first_server = make_server("first")
    second_server = make_server("second")
    client.force_login(user)
    Review.objects.create(server=first_server, user=user, rating=5, body="Первый")

    response = client.post(
        "/servers/second/reviews/",
        {"rating": "4", "body": "Второй"},
    )

    assert response.status_code == 429
    assert int(response["Retry-After"]) >= 1
    assert "Слишком часто" in response.content.decode()
    assert not Review.objects.filter(server=second_server).exists()


@pytest.mark.django_db
def test_guest_post_report_is_forbidden(client):
    user = make_user("author")
    server = make_server()
    review = make_review(server, user)

    response = client.post(
        "/servers/community-ui/reports/",
        {"target_type": "review", "target_id": str(review.pk), "reason": "Спам"},
    )

    assert response.status_code == 403
    assert Report.objects.count() == 0


@pytest.mark.django_db
def test_authorized_user_can_report_approved_review(client):
    author = make_user("author")
    reporter = make_user("reporter")
    server = make_server()
    review = make_review(server, author, body="Спорный отзыв")
    client.force_login(reporter)

    response = client.post(
        "/servers/community-ui/reports/",
        {"target_type": "review", "target_id": str(review.pk), "reason": "  Оскорбление  "},
        follow=True,
    )

    assert response.status_code == 200
    assert "Жалоба отправлена на рассмотрение." in response.content.decode()
    report = Report.objects.get()
    assert report.reporter == reporter
    assert report.target_type == "review"
    assert report.target_id == review.pk
    assert report.reason == "Оскорбление"
    assert report.status == "open"


@pytest.mark.django_db
def test_report_requires_reason_and_review_of_this_server(client):
    author = make_user("author")
    reporter = make_user("reporter")
    server = make_server("server-a")
    other_server = make_server("server-b")
    own_review = make_review(server, author)
    foreign_review = make_review(other_server, author)
    client.force_login(reporter)

    empty_reason = client.post(
        "/servers/server-a/reports/",
        {"target_type": "review", "target_id": str(own_review.pk), "reason": "   "},
    )
    foreign = client.post(
        "/servers/server-a/reports/",
        {"target_type": "review", "target_id": str(foreign_review.pk), "reason": "Спам"},
    )
    bad_target = client.post(
        "/servers/server-a/reports/",
        {"target_type": "comment", "target_id": "1", "reason": "Спам"},
    )

    assert empty_reason.status_code == 400
    assert foreign.status_code == 400
    assert bad_target.status_code == 400
    assert Report.objects.count() == 0


@pytest.mark.django_db
@override_settings(COMMUNITY_REPORT_RATE_LIMIT=1, COMMUNITY_REPORT_RATE_WINDOW_SECONDS=3600)
def test_report_rate_limit_returns_429(client):
    author = make_user("author")
    reporter = make_user("reporter")
    server = make_server()
    first = make_review(server, author, body="Первый")
    second = make_review(server, make_user("second-author"), body="Второй")
    Report.objects.create(
        reporter=reporter,
        target_type="review",
        target_id=first.pk,
        reason="Первая жалоба",
    )
    client.force_login(reporter)

    response = client.post(
        "/servers/community-ui/reports/",
        {"target_type": "review", "target_id": str(second.pk), "reason": "Вторая"},
    )

    assert response.status_code == 429
    assert int(response["Retry-After"]) >= 1
    assert Report.objects.count() == 1


@pytest.mark.django_db
def test_csrf_required_for_review_and_report_posts():
    user = make_user()
    author = make_user("author")
    server = make_server()
    review = make_review(server, author, body="Хороший отзыв")
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(user)

    review_response = csrf_client.post(
        "/servers/community-ui/reviews/",
        {"rating": "5", "body": "Без токена"},
    )
    report_response = csrf_client.post(
        "/servers/community-ui/reports/",
        {"target_type": "review", "target_id": str(review.pk), "reason": "Без токена"},
    )

    assert review_response.status_code == 403
    assert report_response.status_code == 403
    assert Review.objects.filter(user=user).count() == 0
    assert Report.objects.count() == 0


@pytest.mark.django_db
def test_reviews_pagination_and_invalid_page_error(client):
    server = make_server()
    base_time = timezone.now() - timedelta(days=1)
    for index in range(21):
        author = make_user(f"author{index}")
        review = make_review(server, author, body=f"Отзыв {index}")
        Review.objects.filter(pk=review.pk).update(created_at=base_time + timedelta(minutes=index))

    first_page = client.get("/servers/community-ui/")
    second_page = client.get("/servers/community-ui/?reviews_page=2")
    invalid_page = client.get("/servers/community-ui/?reviews_page=abc")

    assert first_page.status_code == 200
    first_body = first_page.content.decode()
    assert "Отзыв 20" in first_body
    assert "Отзыв 0" not in first_body
    assert "Страница 1 из 2" in first_body
    assert 'aria-label="Навигация по отзывам"' in first_body
    assert second_page.status_code == 200
    second_body = second_page.content.decode()
    assert "Отзыв 0" in second_body
    assert "Страница 2 из 2" in second_body
    assert invalid_page.status_code == 200
    assert "Страница отзывов: укажите целое положительное число." in invalid_page.content.decode()


@pytest.mark.django_db
def test_reviews_page_has_accessibility_structure_and_no_scripts(client):
    user = make_user()
    server = make_server()
    make_review(server, make_user("author"), body="Текст")
    client.force_login(user)

    response = client.get("/servers/community-ui/")
    body = response.content.decode()

    assert response.status_code == 200
    assert 'aria-labelledby="soobshchestvo-title"' in body
    assert "review-form-title" in body
    assert 'aria-labelledby="review-form-title"' in body
    assert "<script" not in body.lower()
    assert "onclick=" not in body.lower()
