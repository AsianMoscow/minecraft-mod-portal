from datetime import UTC, datetime, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.template import Context, Template
from django.test import override_settings

from apps.accounts.models import User
from apps.catalog.models import Server
from apps.community.models import Comment, ModerationState, Report, Review
from apps.community.services import (
    DuplicateReview,
    NotFound,
    RateLimited,
    RatingSummary,
    ReviewsService,
    add_review,
    list_approved_reviews,
    rating_summary,
    report_content,
    update_review,
)

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def make_user(username="user", *, role="user", is_active=True):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
        role=role,
        is_active=is_active,
    )


def make_server(slug="community-server", *, visibility=Server.Visibility.PUBLISHED):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=visibility,
    )


@pytest.mark.django_db
@pytest.mark.parametrize("actor", [None, "guest"])
def test_add_review_requires_authenticated_active_user(actor):
    server = make_server()
    with pytest.raises(PermissionDenied):
        add_review(actor, server.pk, 5, "Текст")


@pytest.mark.django_db
def test_add_review_rejects_inactive_user_and_guest_user_object():
    class Guest:
        is_authenticated = False
        is_active = True
        pk = None

    server = make_server()
    inactive = make_user("inactive", is_active=False)
    with pytest.raises(PermissionDenied):
        add_review(inactive, server.pk, 5, "Текст")
    with pytest.raises(PermissionDenied):
        add_review(Guest(), server.pk, 5, "Текст")


@pytest.mark.django_db
def test_add_review_creates_pending_and_normalizes_text():
    user = make_user()
    server = make_server()

    info = add_review(user, server.pk, 5, "  Хороший сервер\x00\r\nСоветую  ", now=NOW)

    assert info.moderation_state == "pending"
    assert info.moderation_state_label == "Ожидает проверки"
    assert info.body == "Хороший сервер\nСоветую"
    assert info.author_username == "user"
    assert info.created_at == NOW
    assert info.updated_at == NOW
    review = Review.objects.get(pk=info.id)
    assert review.moderation_state == ModerationState.PENDING
    assert rating_summary(server.pk) == RatingSummary(average=None, count=0)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "rating",
    [0, 6, -1, True, "5", None],
)
def test_add_review_validates_rating(rating):
    with pytest.raises(ValidationError, match="rating"):
        add_review(make_user(), make_server().pk, rating, "Текст")


@pytest.mark.django_db
def test_add_review_validates_text_and_requires_published_server():
    user = make_user()
    with pytest.raises(ValidationError, match="body"):
        add_review(user, make_server().pk, 4, "   ")
    hidden = make_server("hidden", visibility=Server.Visibility.HIDDEN)
    archived = make_server("archived", visibility=Server.Visibility.ARCHIVED)
    for server in (hidden, archived):
        with pytest.raises(NotFound):
            add_review(user, server.pk, 4, "Текст")
    with pytest.raises(NotFound):
        add_review(user, 999999, 4, "Текст")
    with pytest.raises(ValidationError, match="server_id"):
        add_review(user, "1", 4, "Текст")


@pytest.mark.django_db
def test_duplicate_review_policy_returns_existing_id_without_second_row():
    user = make_user()
    server = make_server()
    first = add_review(user, server.pk, 4, "Первый", now=NOW)

    with pytest.raises(DuplicateReview) as exc_info:
        add_review(user, server.pk, 5, "Повтор", now=NOW + timedelta(minutes=1))

    assert exc_info.value.review_id == first.id
    assert Review.objects.count() == 1


@pytest.mark.django_db
def test_update_review_resets_moderation_to_pending_and_checks_ownership():
    owner = make_user("owner")
    stranger = make_user("stranger")
    server = make_server()
    review = Review.objects.create(
        server=server,
        user=owner,
        rating=5,
        body="Старый",
        moderation_state=ModerationState.APPROVED,
    )

    with pytest.raises(PermissionDenied):
        update_review(stranger, review.pk, 1, "Чужой")
    with pytest.raises(PermissionDenied):
        update_review(None, review.pk, 1, "Гость")
    with pytest.raises(NotFound):
        update_review(owner, 999999, 1, "Нет")

    info = update_review(
        owner,
        review.pk,
        3,
        "  Новый текст  ",
        now=NOW,
    )
    assert info.rating == 3
    assert info.body == "Новый текст"
    assert info.moderation_state == "pending"
    assert info.updated_at == NOW
    review.refresh_from_db()
    assert review.moderation_state == ModerationState.PENDING
    assert review.created_at != NOW
    assert rating_summary(server.pk).count == 0


@pytest.mark.django_db
@override_settings(
    COMMUNITY_REVIEW_RATE_LIMIT=2,
    COMMUNITY_REVIEW_RATE_WINDOW_SECONDS=3600,
)
def test_review_rate_limit_blocks_burst_and_recovers_after_window():
    user = make_user()
    servers = [make_server(f"rate-{index}") for index in range(3)]

    add_review(user, servers[0].pk, 4, "Первый", now=NOW)
    add_review(user, servers[1].pk, 4, "Второй", now=NOW + timedelta(seconds=10))

    with pytest.raises(RateLimited) as exc_info:
        add_review(user, servers[2].pk, 4, "Третий", now=NOW + timedelta(seconds=20))
    assert exc_info.value.retry_after_seconds > 0

    add_review(user, servers[2].pk, 4, "Третий", now=NOW + timedelta(hours=1, seconds=1))
    assert Review.objects.filter(user=user).count() == 3


@pytest.mark.django_db
def test_rating_summary_counts_only_approved_reviews():
    server = make_server()
    users = [make_user(f"rating-{index}") for index in range(5)]
    Review.objects.create(
        server=server,
        user=users[0],
        rating=5,
        body="A",
        moderation_state=ModerationState.APPROVED,
    )
    Review.objects.create(
        server=server,
        user=users[1],
        rating=4,
        body="B",
        moderation_state=ModerationState.APPROVED,
    )
    for index, state in enumerate(
        (
            ModerationState.PENDING,
            ModerationState.REJECTED,
            ModerationState.HIDDEN,
        ),
        start=2,
    ):
        Review.objects.create(
            server=server,
            user=users[index],
            rating=1,
            body="C",
            moderation_state=state,
        )

    summary = rating_summary(server.pk)
    assert summary.average == 4.5
    assert summary.count == 2
    assert ReviewsService.rating_summary(server.pk) == summary


@pytest.mark.django_db
def test_rating_summary_empty_is_none_not_zero():
    server = make_server()
    summary = rating_summary(server.pk)
    assert summary.average is None
    assert summary.count == 0


@pytest.mark.django_db
def test_list_approved_reviews_filters_paginates_and_orders():
    server = make_server()
    users = [make_user(f"list-{index}") for index in range(4)]
    for index, user in enumerate(users):
        state = ModerationState.APPROVED if index < 3 else ModerationState.PENDING
        review = Review.objects.create(
            server=server,
            user=user,
            rating=5 - index,
            body=f"Body {index} <script>alert(1)</script>",
            moderation_state=state,
        )
        Review.objects.filter(pk=review.pk).update(
            created_at=NOW - timedelta(minutes=index),
            updated_at=NOW - timedelta(minutes=index),
        )

    first = list_approved_reviews(server.pk, 1, page_size=2)
    assert first.total == 3
    assert first.total_pages == 2
    assert first.has_next is True
    assert first.has_previous is False
    assert [item.user_id for item in first.items] == [users[0].pk, users[1].pk]
    assert first.rating.average == 4.0
    assert first.rating.count == 3

    second = list_approved_reviews(server.pk, 2, page_size=2)
    assert second.has_next is False
    assert second.has_previous is True
    assert [item.user_id for item in second.items] == [users[2].pk]

    with pytest.raises(ValidationError, match="page"):
        list_approved_reviews(server.pk, 0)
    with pytest.raises(ValidationError, match="page_size"):
        list_approved_reviews(server.pk, 1, page_size=51)


@pytest.mark.django_db
def test_list_approved_reviews_hidden_server_not_found():
    server = make_server(visibility=Server.Visibility.HIDDEN)
    with pytest.raises(NotFound):
        list_approved_reviews(server.pk, 1)


@pytest.mark.django_db
def test_review_text_is_escaped_by_template_engine():
    user = make_user()
    server = make_server()
    payload = '<script>alert("x")</script> & "quote"'
    info = add_review(user, server.pk, 4, payload, now=NOW)

    rendered = Template("{{ body }}").render(Context({"body": info.body}))

    assert info.body == payload
    assert "<script>" not in rendered
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; &quot;quote&quot;" in rendered


@pytest.mark.django_db
def test_report_content_requires_user_existing_target_and_creates_open_report():
    reporter = make_user("reporter")
    owner = make_user("owner")
    server = make_server()
    review = Review.objects.create(
        server=server,
        user=owner,
        rating=5,
        body="Текст",
        moderation_state=ModerationState.APPROVED,
    )

    with pytest.raises(PermissionDenied):
        report_content(None, "review", review.pk, "Спам")
    with pytest.raises(NotFound):
        report_content(reporter, "review", 999999, "Спам")
    with pytest.raises(NotFound):
        report_content(reporter, "comment", 999999, "Спам")
    with pytest.raises(ValidationError, match="target_type"):
        report_content(reporter, "server", review.pk, "Спам")
    with pytest.raises(ValidationError, match="reason"):
        report_content(reporter, "review", review.pk, "  ")

    info = report_content(reporter, "review", review.pk, "  Оскорбление  ", now=NOW)
    assert info.status == "open"
    assert info.target_type == "review"
    assert info.target_id == review.pk
    assert info.reason == "Оскорбление"
    assert info.created_at == NOW
    assert info.reviewer_id is None
    assert info.reviewed_at is None
    assert Report.objects.count() == 1


@pytest.mark.django_db
def test_report_comment_target_and_duplicate_open_report_is_idempotent():
    reporter = make_user("reporter")
    author = make_user("author")
    comment = Comment.objects.create(article_id=7, user=author, body="Комментарий")

    first = report_content(reporter, "comment", comment.pk, "Причина", now=NOW)
    second = report_content(reporter, "comment", comment.pk, "Другая причина", now=NOW)

    assert second.id == first.id
    assert Report.objects.count() == 1
    assert Report.objects.get(pk=first.id).reason == "Причина"


@pytest.mark.django_db
@override_settings(
    COMMUNITY_REPORT_RATE_LIMIT=1,
    COMMUNITY_REPORT_RATE_WINDOW_SECONDS=600,
)
def test_report_rate_limit_blocks_burst():
    reporter = make_user("reporter")
    author = make_user("author")
    reviews = [
        Review.objects.create(
            server=make_server(f"report-{index}"),
            user=author,
            rating=5,
            body="Текст",
            moderation_state=ModerationState.APPROVED,
        )
        for index in range(2)
    ]

    report_content(reporter, "review", reviews[0].pk, "Причина", now=NOW)
    with pytest.raises(RateLimited) as exc_info:
        report_content(reporter, "review", reviews[1].pk, "Причина", now=NOW + timedelta(seconds=5))
    assert exc_info.value.retry_after_seconds > 0
    report_content(
        reporter,
        "review",
        reviews[1].pk,
        "Причина",
        now=NOW + timedelta(seconds=601),
    )
    assert Report.objects.count() == 2
