"""Сервисы сообщества ``community.Reviews.v1``.

Публичные операции проверяют права на backend, требуют активного
пользователя, не позволяют менять чужой контент и возвращают типизированные
DTO. Политика публикации на старте — премодерация: новый отзыв создаётся в
состоянии ``pending``, а редактирование собственного отзыва сбрасывает
состояние на ``pending``. В рейтинг попадают только ``approved``-отзывы.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count
from django.utils import timezone

from apps.accounts.permissions import get_public_profile
from apps.catalog.reader import NotFound as CatalogNotFound
from apps.catalog.reader import ServerReader
from apps.community.models import ModerationState, Report, Review

CONTRACT_VERSION = "v1"
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 50
DEFAULT_REVIEW_RATE_LIMIT = 5
DEFAULT_REVIEW_RATE_WINDOW_SECONDS = 3600
DEFAULT_REPORT_RATE_LIMIT = 10
DEFAULT_REPORT_RATE_WINDOW_SECONDS = 3600


class NotFound(LookupError):
    """Запись сообщества или опубликованный сервер не найдены."""


class DuplicateReview(Exception):
    """Пользователь уже оставлял отзыв этому серверу."""

    def __init__(self, review_id: int) -> None:
        self.review_id = review_id
        super().__init__("Отзыв пользователя об этом сервере уже существует.")


class RateLimited(Exception):
    """Слишком много действий за период; повторите позже."""

    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__("Слишком много действий. Попробуйте позже.")


@dataclass(frozen=True, slots=True)
class ReviewInfo:
    id: int
    server_id: int
    user_id: int
    author_username: str | None
    rating: int
    body: str
    moderation_state: str
    moderation_state_label: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RatingSummary:
    average: float | None
    count: int


@dataclass(frozen=True, slots=True)
class ReviewPage:
    items: tuple[ReviewInfo, ...]
    page: int
    page_size: int
    total: int
    total_pages: int
    has_previous: bool
    has_next: bool
    rating: RatingSummary


@dataclass(frozen=True, slots=True)
class ReportInfo:
    id: int
    reporter_id: int
    target_type: str
    target_id: int
    reason: str
    status: str
    reviewer_id: int | None
    reviewed_at: datetime | None
    created_at: datetime


def _require_active_user(actor: object) -> Any:
    if not (
        actor is not None
        and getattr(actor, "is_authenticated", False)
        and getattr(actor, "is_active", False)
        and getattr(actor, "pk", None)
    ):
        raise PermissionDenied("Требуется вход активного пользователя.")
    return actor


def _validate_positive_int(value: object, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValidationError({field: "Ожидается положительное целое число."})
    return value


def _validate_page(value: object, field: str, *, maximum: int | None = None) -> int:
    result = _validate_positive_int(value, field)
    if maximum is not None and result > maximum:
        raise ValidationError({field: f"Значение не должно превышать {maximum}."})
    return result


def _resolve_now(now: datetime | None) -> datetime:
    if now is None:
        return timezone.now()
    if not isinstance(now, datetime) or timezone.is_naive(now):
        raise ValidationError({"now": "Ожидается timezone-aware datetime."})
    return now


def _require_published_server(server_id: object) -> int:
    server_id = _validate_positive_int(server_id, "server_id")
    try:
        ServerReader.get_server(server_id)
    except CatalogNotFound as exc:
        raise NotFound("Опубликованный сервер не найден.") from exc
    return server_id


def _to_review_info(review: Review) -> ReviewInfo:
    profile = get_public_profile(review.user_id)
    return ReviewInfo(
        id=review.pk,
        server_id=review.server_id,
        user_id=review.user_id,
        author_username=profile.username if profile is not None else None,
        rating=review.rating,
        body=review.body,
        moderation_state=review.moderation_state,
        moderation_state_label=review.get_moderation_state_display(),
        created_at=review.created_at,
        updated_at=review.updated_at,
    )


def _to_report_info(report: Report) -> ReportInfo:
    return ReportInfo(
        id=report.pk,
        reporter_id=report.reporter_id,
        target_type=report.target_type,
        target_id=report.target_id,
        reason=report.reason,
        status=report.status,
        reviewer_id=report.reviewer_id,
        reviewed_at=report.reviewed_at,
        created_at=report.created_at,
    )


def _check_rate_limit(
    *,
    model: type[Review] | type[Report],
    actor_id: int,
    now: datetime,
    limit_setting: str,
    window_setting: str,
    default_limit: int,
    default_window: int,
) -> None:
    limit = max(1, int(getattr(settings, limit_setting, default_limit)))
    window_seconds = max(1, int(getattr(settings, window_setting, default_window)))
    window_start = now - timedelta(seconds=window_seconds)
    if model is Review:
        queryset = Review.objects.filter(user_id=actor_id, created_at__gte=window_start)
    else:
        queryset = Report.objects.filter(reporter_id=actor_id, created_at__gte=window_start)
    count = queryset.count()
    if count < limit:
        return
    oldest = queryset.order_by("created_at").values_list("created_at", flat=True).first()
    if oldest is None:
        retry_after = window_seconds
    else:
        retry_after = int(
            (oldest + timedelta(seconds=window_seconds) - now).total_seconds()
        )
        if retry_after < 1:
            retry_after = 1
    raise RateLimited(retry_after)


def add_review(
    actor: object,
    server_id: object,
    rating: object,
    text: object,
    *,
    now: datetime | None = None,
) -> ReviewInfo:
    """Создать новый отзыв в состоянии ``pending``.

    Требуется активный пользователь и опубликованный сервер. Один отзыв на
    пару ``(server, user)``; повтор даёт ``DuplicateReview``. Слишком частые
    отзывы ограничиваются настройками сообщества и дают ``RateLimited``.
    """
    actor = _require_active_user(actor)
    current_time = _resolve_now(now)
    server_id = _require_published_server(server_id)

    existing = Review.objects.filter(server_id=server_id, user_id=actor.pk).first()
    if existing is not None:
        raise DuplicateReview(existing.pk)

    _check_rate_limit(
        model=Review,
        actor_id=actor.pk,
        now=current_time,
        limit_setting="COMMUNITY_REVIEW_RATE_LIMIT",
        window_setting="COMMUNITY_REVIEW_RATE_WINDOW_SECONDS",
        default_limit=DEFAULT_REVIEW_RATE_LIMIT,
        default_window=DEFAULT_REVIEW_RATE_WINDOW_SECONDS,
    )

    review = Review(
        server_id=server_id,
        user=actor,
        rating=rating,
        body=text,
        moderation_state=ModerationState.PENDING,
    )
    try:
        with transaction.atomic():
            review.save()
    except IntegrityError as exc:
        existing = Review.objects.filter(server_id=server_id, user_id=actor.pk).first()
        if existing is not None:
            raise DuplicateReview(existing.pk) from exc
        raise
    Review.objects.filter(pk=review.pk).update(
        created_at=current_time,
        updated_at=current_time,
    )
    review.refresh_from_db()
    return _to_review_info(review)


def update_review(
    actor: object,
    review_id: object,
    rating: object,
    text: object,
    *,
    now: datetime | None = None,
) -> ReviewInfo:
    """Изменить собственный отзыв; состояние модерации сбрасывается в pending."""
    _require_active_user(actor)
    current_time = _resolve_now(now)
    review_id = _validate_positive_int(review_id, "review_id")
    review = Review.objects.filter(pk=review_id).first()
    if review is None:
        raise NotFound("Отзыв не найден.")
    review.assert_can_edit(actor)
    review.rating = rating
    review.body = text
    review.moderation_state = ModerationState.PENDING
    review.save()
    Review.objects.filter(pk=review.pk).update(updated_at=current_time)
    review.refresh_from_db()
    return _to_review_info(review)


def get_review_for_user(actor: object, server_id: object) -> ReviewInfo | None:
    """Вернуть собственный отзыв пользователя о сервере (любой статус).

    Для гостя или неактивного пользователя возвращает ``None``; сервер должен
    быть опубликованным.
    """
    server_id = _require_published_server(server_id)
    if not (
        actor is not None
        and getattr(actor, "is_authenticated", False)
        and getattr(actor, "is_active", False)
        and getattr(actor, "pk", None)
    ):
        return None
    review = Review.objects.filter(server_id=server_id, user_id=actor.pk).first()
    return _to_review_info(review) if review is not None else None


def rating_summary(server_id: object) -> RatingSummary:
    """Агрегат только по опубликованным (``approved``) отзывам сервера."""
    server_id = _require_published_server(server_id)
    aggregate = Review.objects.filter(
        server_id=server_id,
        moderation_state=ModerationState.APPROVED,
    ).aggregate(average=Avg("rating"), count=Count("pk"))
    count = int(aggregate["count"] or 0)
    if count == 0 or aggregate["average"] is None:
        return RatingSummary(average=None, count=0)
    return RatingSummary(average=round(float(aggregate["average"]), 2), count=count)


def list_approved_reviews(
    server_id: object,
    page: object = 1,
    *,
    page_size: object = DEFAULT_PAGE_SIZE,
) -> ReviewPage:
    """Вернуть страницу только опубликованных отзывов опубликованного сервера."""
    server_id = _require_published_server(server_id)
    page_number = _validate_positive_int(page, "page")
    size = _validate_page(page_size, "page_size", maximum=MAX_PAGE_SIZE)

    queryset = Review.objects.filter(
        server_id=server_id,
        moderation_state=ModerationState.APPROVED,
    )
    total = queryset.count()
    total_pages = (total + size - 1) // size if total else 0
    offset = (page_number - 1) * size
    reviews = list(queryset.order_by("-created_at", "-pk")[offset : offset + size])
    return ReviewPage(
        items=tuple(_to_review_info(review) for review in reviews),
        page=page_number,
        page_size=size,
        total=total,
        total_pages=total_pages,
        has_previous=page_number > 1 and total_pages > 0,
        has_next=page_number < total_pages,
        rating=rating_summary(server_id),
    )


def report_content(
    actor: object,
    target_type: object,
    target_id: object,
    reason: object,
    *,
    now: datetime | None = None,
) -> ReportInfo:
    """Создать жалобу на отзыв или комментарий.

    Повторная открытая жалоба того же заявителя на ту же цель идемпотентно
    возвращает существующую запись. Слишком частые жалобы ограничиваются.
    """
    actor = _require_active_user(actor)
    current_time = _resolve_now(now)
    if not isinstance(target_type, str) or target_type not in Report.TargetType.values:
        raise ValidationError({"target_type": "Неизвестный тип цели жалобы."})
    target_id = _validate_positive_int(target_id, "target_id")

    exists = (
        Review.objects.filter(pk=target_id).exists()
        if target_type == Report.TargetType.REVIEW
        else _comment_exists(target_id)
    )
    if not exists:
        raise NotFound("Цель жалобы не найдена.")

    existing = Report.objects.filter(
        reporter_id=actor.pk,
        target_type=target_type,
        target_id=target_id,
        status=Report.Status.OPEN,
    ).first()
    if existing is not None:
        return _to_report_info(existing)

    _check_rate_limit(
        model=Report,
        actor_id=actor.pk,
        now=current_time,
        limit_setting="COMMUNITY_REPORT_RATE_LIMIT",
        window_setting="COMMUNITY_REPORT_RATE_WINDOW_SECONDS",
        default_limit=DEFAULT_REPORT_RATE_LIMIT,
        default_window=DEFAULT_REPORT_RATE_WINDOW_SECONDS,
    )

    report = Report(
        reporter=actor,
        target_type=target_type,
        target_id=target_id,
        reason=reason,
        status=Report.Status.OPEN,
    )
    try:
        with transaction.atomic():
            report.save()
    except IntegrityError:
        existing = Report.objects.filter(
            reporter_id=actor.pk,
            target_type=target_type,
            target_id=target_id,
            status=Report.Status.OPEN,
        ).first()
        if existing is not None:
            return _to_report_info(existing)
        raise
    Report.objects.filter(pk=report.pk).update(
        created_at=current_time,
        updated_at=current_time,
    )
    report.refresh_from_db()
    return _to_report_info(report)


def _comment_exists(comment_id: int) -> bool:
    from apps.community.models import Comment

    return Comment.objects.filter(pk=comment_id).exists()


class ReviewsService:
    """Пространство имён контракта ``community.Reviews.v1``."""

    version = CONTRACT_VERSION
    add_review = staticmethod(add_review)
    update_review = staticmethod(update_review)
    list_approved_reviews = staticmethod(list_approved_reviews)
    get_review_for_user = staticmethod(get_review_for_user)
    rating_summary = staticmethod(rating_summary)
    report_content = staticmethod(report_content)
