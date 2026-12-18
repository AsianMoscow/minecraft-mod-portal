"""Read-only сводка сообщества для административной панели."""

from __future__ import annotations

from dataclasses import dataclass

from apps.community.models import ModerationState, Report, Review


@dataclass(frozen=True, slots=True)
class PendingReviewInfo:
    id: int
    server_id: int
    server_name: str
    user_id: int
    username: str
    rating: int
    body: str
    created_at: object


@dataclass(frozen=True, slots=True)
class OpenReportInfo:
    id: int
    reporter_id: int
    target_type: str
    target_id: int
    reason: str
    created_at: object


@dataclass(frozen=True, slots=True)
class CommunityOverview:
    pending_reviews: tuple[PendingReviewInfo, ...]
    open_reports: tuple[OpenReportInfo, ...]


def overview() -> CommunityOverview:
    """Вернуть только ожидающие модерации отзывы и открытые жалобы."""
    reviews = (
        Review.objects.filter(moderation_state=ModerationState.PENDING)
        .select_related("server", "user")
        .order_by("created_at", "pk")[:50]
    )
    reports = Report.objects.filter(status=Report.Status.OPEN).order_by(
        "created_at", "pk"
    )[:50]
    return CommunityOverview(
        pending_reviews=tuple(
            PendingReviewInfo(
                id=review.pk,
                server_id=review.server_id,
                server_name=review.server.name,
                user_id=review.user_id,
                username=review.user.username,
                rating=review.rating,
                body=review.body,
                created_at=review.created_at,
            )
            for review in reviews
        ),
        open_reports=tuple(
            OpenReportInfo(
                id=report.pk,
                reporter_id=report.reporter_id,
                target_type=report.target_type,
                target_id=report.target_id,
                reason=report.reason,
                created_at=report.created_at,
            )
            for report in reports
        ),
    )
