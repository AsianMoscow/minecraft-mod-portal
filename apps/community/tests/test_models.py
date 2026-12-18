import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Server
from apps.community.models import Comment, ModerationState, Report, Review


def make_user(username="user", *, role="user", is_active=True):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
        role=role,
        is_active=is_active,
    )


def make_server(slug="community-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.PUBLISHED,
    )


@pytest.mark.django_db
def test_review_defaults_pending_and_normalizes_body():
    user = make_user()
    server = make_server()
    review = Review.objects.create(
        server=server,
        user=user,
        rating=5,
        body="  Отличный сервер\x00\r\nСоветую  ",
    )
    review.refresh_from_db()

    assert review.moderation_state == ModerationState.PENDING
    assert review.moderation_state == "pending"
    assert review.body == "Отличный сервер\nСоветую"
    assert review.created_at is not None
    assert review.updated_at is not None
    assert review.is_owned_by(user)
    assert not review.is_owned_by(make_user("other"))
    review.assert_can_edit(user)


@pytest.mark.django_db
@pytest.mark.parametrize("rating", [0, 6, -1])
def test_review_rating_out_of_range_rejected(rating):
    review = Review(server=make_server(), user=make_user(), rating=rating, body="Текст")
    with pytest.raises(ValidationError, match="rating"):
        review.full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize("body", ["", "   \n\t", "x" * 4001])
def test_review_invalid_body_rejected(body):
    review = Review(server=make_server(), user=make_user(), rating=4, body=body)
    with pytest.raises(ValidationError, match="body"):
        review.full_clean()


@pytest.mark.django_db
def test_review_duplicate_policy_one_per_user_and_server():
    first_user = make_user("first")
    second_user = make_user("second")
    first_server = make_server("first")
    second_server = make_server("second")
    Review.objects.create(server=first_server, user=first_user, rating=4, body="Первый")

    with pytest.raises(IntegrityError), transaction.atomic():
        Review.objects.create(server=first_server, user=first_user, rating=5, body="Повтор")

    Review.objects.create(server=first_server, user=second_user, rating=5, body="Другой")
    Review.objects.create(server=second_server, user=first_user, rating=3, body="Другой сервер")
    assert Review.objects.count() == 3


@pytest.mark.django_db
def test_review_owner_and_server_fields_are_immutable():
    user = make_user()
    other = make_user("other")
    server = make_server()
    other_server = make_server("other-server")
    review = Review.objects.create(server=server, user=user, rating=4, body="Текст")

    review.body = "Обновлённый текст"
    review.save()
    review.refresh_from_db()
    assert review.body == "Обновлённый текст"

    review.user = other
    with pytest.raises(ValidationError, match="Автора и сервер"):
        review.save()
    review.refresh_from_db()
    assert review.user_id == user.pk
    review.user = user
    review.server = other_server
    with pytest.raises(ValidationError, match="Автора и сервер"):
        review.save()


@pytest.mark.django_db
def test_review_foreign_edit_denied():
    owner = make_user("owner")
    stranger = make_user("stranger")
    inactive = make_user("inactive", is_active=False)
    review = Review.objects.create(
        server=make_server(), user=owner, rating=5, body="Текст"
    )
    with pytest.raises(PermissionDenied):
        review.assert_can_edit(stranger)
    with pytest.raises(PermissionDenied):
        review.assert_can_edit(inactive)
    with pytest.raises(PermissionDenied):
        review.assert_can_edit(None)


@pytest.mark.django_db
def test_review_rejects_unknown_moderation_state():
    review = Review(
        server=make_server(),
        user=make_user(),
        rating=5,
        body="Текст",
        moderation_state="published",
    )
    with pytest.raises(ValidationError, match="moderation_state"):
        review.full_clean()


@pytest.mark.django_db
def test_comment_defaults_and_parent_validation():
    user = make_user()
    root = Comment.objects.create(article_id=10, user=user, body="  Корень  ")
    assert root.moderation_state == "pending"
    assert root.body == "Корень"
    assert root.is_owned_by(user)
    with pytest.raises(PermissionDenied):
        root.assert_can_edit(make_user("other"))

    child = Comment.objects.create(article_id=10, user=user, parent=root, body="Ответ")
    assert child.parent_id == root.pk
    assert list(root.replies.all()) == [child]

    wrong_article = Comment(article_id=11, user=user, parent=root, body="Чужой")
    with pytest.raises(ValidationError, match="parent"):
        wrong_article.full_clean()

    self_parent = Comment(article_id=10, user=user, parent=root, body="Я")
    self_parent.pk = root.pk
    with pytest.raises(ValidationError, match="parent"):
        self_parent.full_clean()

    missing_parent = Comment(article_id=10, user=user, parent_id=999999, body="Нет")
    with pytest.raises(ValidationError, match="parent"):
        missing_parent.full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize("article_id", [0, -1])
def test_comment_article_id_must_be_positive(article_id):
    comment = Comment(article_id=article_id, user=make_user(), body="Текст")
    with pytest.raises(ValidationError, match="article_id"):
        comment.full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize("body", ["", "   ", "x" * 4001])
def test_comment_invalid_body_rejected(body):
    comment = Comment(article_id=1, user=make_user(), body=body)
    with pytest.raises(ValidationError, match="body"):
        comment.full_clean()


@pytest.mark.django_db
def test_comment_owner_article_parent_immutable_and_state_validation():
    user = make_user()
    root = Comment.objects.create(article_id=5, user=user, body="Корень")
    child = Comment.objects.create(article_id=5, user=user, parent=root, body="Ответ")

    child.parent = None
    with pytest.raises(ValidationError, match="Автора, статью и родителя"):
        child.save()
    child.parent = root
    child.article_id = 6
    with pytest.raises(ValidationError, match="Автора, статью и родителя"):
        child.save()
    child.article_id = 5
    child.user = make_user("other")
    with pytest.raises(ValidationError, match="Автора, статью и родителя"):
        child.save()
    child.user = user
    child.moderation_state = "deleted"
    with pytest.raises(ValidationError, match="moderation_state"):
        child.full_clean()


@pytest.mark.django_db
def test_report_defaults_open_and_duplicate_open_policy():
    reporter = make_user("reporter")
    other_reporter = make_user("other-reporter")
    report = Report.objects.create(
        reporter=reporter,
        target_type=Report.TargetType.REVIEW,
        target_id=42,
        reason="  Оскорбление  ",
    )
    assert report.status == Report.Status.OPEN
    assert report.reason == "Оскорбление"
    assert report.reviewer_id is None
    assert report.reviewed_at is None
    assert report.is_reported_by(reporter)
    assert not report.is_reported_by(other_reporter)

    with pytest.raises(IntegrityError), transaction.atomic():
        Report.objects.create(
            reporter=reporter,
            target_type=Report.TargetType.REVIEW,
            target_id=42,
            reason="Повтор",
        )
    Report.objects.create(
        reporter=other_reporter,
        target_type=Report.TargetType.REVIEW,
        target_id=42,
        reason="Другой заявитель",
    )
    Report.objects.create(
        reporter=reporter,
        target_type=Report.TargetType.COMMENT,
        target_id=42,
        reason="Другой тип цели",
    )
    assert Report.objects.count() == 3


@pytest.mark.django_db
def test_report_reviewed_state_requires_reviewer_and_allows_new_open_report():
    reporter = make_user("reporter")
    admin = make_user("admin", role="admin")
    first = Report.objects.create(
        reporter=reporter,
        target_type=Report.TargetType.COMMENT,
        target_id=7,
        reason="Спам",
    )
    first.status = Report.Status.REVIEWED
    first.reviewer = admin
    first.reviewed_at = timezone.now()
    first.save()
    first.refresh_from_db()
    assert first.status == "reviewed"
    assert first.reviewer_id == admin.pk

    second = Report.objects.create(
        reporter=reporter,
        target_type=Report.TargetType.COMMENT,
        target_id=7,
        reason="Новая жалоба после решения",
    )
    assert second.status == "open"

    broken = Report(
        reporter=reporter,
        target_type=Report.TargetType.COMMENT,
        target_id=8,
        reason="Без проверяющего",
        status=Report.Status.DISMISSED,
    )
    with pytest.raises(ValidationError, match="reviewer"):
        broken.full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize("target_type", ["server", "", "REVIEW"])
def test_report_invalid_target_type_rejected(target_type):
    report = Report(
        reporter=make_user(),
        target_type=target_type,
        target_id=1,
        reason="Причина",
    )
    with pytest.raises(ValidationError, match="target_type"):
        report.full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize("target_id", [0, -5])
def test_report_target_id_must_be_positive(target_id):
    report = Report(
        reporter=make_user(),
        target_type=Report.TargetType.REVIEW,
        target_id=target_id,
        reason="Причина",
    )
    with pytest.raises(ValidationError, match="target_id"):
        report.full_clean()


@pytest.mark.django_db
@pytest.mark.parametrize("reason", ["", "  ", "x" * 1001])
def test_report_invalid_reason_rejected(reason):
    report = Report(
        reporter=make_user(),
        target_type=Report.TargetType.REVIEW,
        target_id=1,
        reason=reason,
    )
    with pytest.raises(ValidationError, match="reason"):
        report.full_clean()


@pytest.mark.django_db
def test_report_reporter_and_target_immutable():
    report = Report.objects.create(
        reporter=make_user("reporter"),
        target_type=Report.TargetType.REVIEW,
        target_id=1,
        reason="Причина",
    )
    report.reporter = make_user("other")
    with pytest.raises(ValidationError, match="Заявителя и цель"):
        report.save()
    report.reporter_id = report.reporter_id  # no-op для читаемости
    report.refresh_from_db()
    report.target_id = 2
    with pytest.raises(ValidationError, match="Заявителя и цель"):
        report.save()
