"""Модели сообщества: отзывы, комментарии и жалобы.

Политика публикации на старте — премодерация: новые отзывы и комментарии
создаются в состоянии ``pending`` и не считаются опубликованными до решения
администратора. Для отзыва действует правило «один отзыв пользователя на
сервер» (уникальная пара server/user); изменение собственного отзыва
сохраняет запись, но сбрасывает состояние на ``pending`` через сервис T-039.
"""

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

MAX_REVIEW_BODY_LENGTH = 4000
MAX_COMMENT_BODY_LENGTH = 4000
MAX_REPORT_REASON_LENGTH = 1000


class ModerationState(models.TextChoices):
    PENDING = "pending", "Ожидает проверки"
    APPROVED = "approved", "Опубликовано"
    REJECTED = "rejected", "Отклонено"
    HIDDEN = "hidden", "Скрыто"


def _clean_user_text(value, *, field: str, max_length: int, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError({field: "Ожидается строка."})
    cleaned = value.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if required and not cleaned:
        raise ValidationError({field: "Текст не может быть пустым."})
    if len(cleaned) > max_length:
        raise ValidationError({field: f"Текст длиннее {max_length} символов."})
    return cleaned


def _actor_is_active_owner(actor, owner_id: int) -> bool:
    return bool(
        actor is not None
        and getattr(actor, "is_authenticated", False)
        and getattr(actor, "is_active", False)
        and getattr(actor, "pk", None) == owner_id
    )


class Review(models.Model):
    """Отзыв пользователя о сервере; один отзыв на пару пользователь-сервер."""

    server = models.ForeignKey(
        "catalog.Server",
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="автор",
        on_delete=models.CASCADE,
        related_name="reviews",
    )
    rating = models.PositiveSmallIntegerField("оценка")
    body = models.TextField("текст отзыва")
    moderation_state = models.CharField(
        "состояние модерации",
        max_length=16,
        choices=ModerationState.choices,
        default=ModerationState.PENDING,
    )
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "отзыв"
        verbose_name_plural = "отзывы"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("server", "user"),
                name="community_review_one_per_user_server",
            ),
            models.CheckConstraint(
                condition=Q(rating__gte=1, rating__lte=5),
                name="community_review_rating_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    moderation_state__in=[
                        "pending",
                        "approved",
                        "rejected",
                        "hidden",
                    ]
                ),
                name="community_review_state_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("server", "moderation_state", "-created_at"),
                name="comm_review_server_state_idx",
            ),
            models.Index(
                fields=("moderation_state", "-created_at"),
                name="comm_review_state_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Review {self.pk} server={self.server_id} user={self.user_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = type(self).objects.filter(pk=self.pk).values("server_id", "user_id").first()
            if old is not None and (
                old["server_id"] != self.server_id or old["user_id"] != self.user_id
            ):
                raise ValidationError("Автора и сервер отзыва менять нельзя.")
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        if not isinstance(self.rating, int) or isinstance(self.rating, bool) or not (
            1 <= self.rating <= 5
        ):
            raise ValidationError({"rating": "Оценка должна быть целым числом от 1 до 5."})
        self.body = _clean_user_text(
            self.body,
            field="body",
            max_length=MAX_REVIEW_BODY_LENGTH,
        )
        if self.moderation_state not in ModerationState.values:
            raise ValidationError({"moderation_state": "Неизвестное состояние модерации."})

    def is_owned_by(self, actor) -> bool:
        return _actor_is_active_owner(actor, self.user_id)

    def assert_can_edit(self, actor) -> None:
        if not self.is_owned_by(actor):
            raise PermissionDenied("Изменять можно только собственный отзыв.")


class Comment(models.Model):
    """Комментарий пользователя к статье; новые комментарии ждут модерации."""

    article_id = models.PositiveBigIntegerField("ID статьи")
    parent = models.ForeignKey(
        "self",
        verbose_name="родительский комментарий",
        on_delete=models.CASCADE,
        related_name="replies",
        null=True,
        blank=True,
        default=None,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="автор",
        on_delete=models.CASCADE,
        related_name="comments",
    )
    body = models.TextField("текст комментария")
    moderation_state = models.CharField(
        "состояние модерации",
        max_length=16,
        choices=ModerationState.choices,
        default=ModerationState.PENDING,
    )
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "комментарий"
        verbose_name_plural = "комментарии"
        ordering = ("created_at", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(moderation_state__in=["pending", "approved", "rejected", "hidden"]),
                name="community_comment_state_valid",
            ),
            models.CheckConstraint(
                condition=Q(article_id__gte=1),
                name="community_comment_article_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=("article_id", "moderation_state", "created_at"),
                name="comm_comment_article_state_idx",
            ),
            models.Index(
                fields=("moderation_state", "created_at"),
                name="comm_comment_state_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Comment {self.pk} user={self.user_id} article={self.article_id}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("article_id", "user_id", "parent_id")
                .first()
            )
            if old is not None and (
                old["article_id"] != self.article_id
                or old["user_id"] != self.user_id
                or old["parent_id"] != self.parent_id
            ):
                raise ValidationError("Автора, статью и родителя комментария менять нельзя.")
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        if (
            not isinstance(self.article_id, int)
            or isinstance(self.article_id, bool)
            or self.article_id < 1
        ):
            raise ValidationError({"article_id": "ID статьи должен быть положительным."})
        self.body = _clean_user_text(
            self.body,
            field="body",
            max_length=MAX_COMMENT_BODY_LENGTH,
        )
        if self.moderation_state not in ModerationState.values:
            raise ValidationError({"moderation_state": "Неизвестное состояние модерации."})
        if self.parent_id is not None:
            if self.pk is not None and self.parent_id == self.pk:
                raise ValidationError(
                    {"parent": "Комментарий не может быть родителем самому себе."}
                )
            parent = Comment.objects.filter(pk=self.parent_id).values("id", "article_id").first()
            if parent is None:
                raise ValidationError({"parent": "Родительский комментарий не найден."})
            if parent["article_id"] != self.article_id:
                raise ValidationError(
                    {"parent": "Родительский комментарий должен относиться к той же статье."}
                )

    def is_owned_by(self, actor) -> bool:
        return _actor_is_active_owner(actor, self.user_id)

    def assert_can_edit(self, actor) -> None:
        if not self.is_owned_by(actor):
            raise PermissionDenied("Изменять можно только собственный комментарий.")


class Report(models.Model):
    """Жалоба на отзыв или комментарий; открытые дубли одним автором запрещены."""

    class TargetType(models.TextChoices):
        REVIEW = "review", "Отзыв"
        COMMENT = "comment", "Комментарий"

    class Status(models.TextChoices):
        OPEN = "open", "Открыта"
        REVIEWED = "reviewed", "Рассмотрена"
        DISMISSED = "dismissed", "Отклонена"

    TARGET_MODELS = {
        TargetType.REVIEW: "community.Review",
        TargetType.COMMENT: "community.Comment",
    }

    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="заявитель",
        on_delete=models.CASCADE,
        related_name="reports",
    )
    target_type = models.CharField("тип цели", max_length=16, choices=TargetType.choices)
    target_id = models.PositiveBigIntegerField("ID цели")
    reason = models.TextField("причина")
    status = models.CharField(
        "статус",
        max_length=16,
        choices=Status.choices,
        default=Status.OPEN,
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="проверяющий",
        on_delete=models.SET_NULL,
        related_name="reviewed_reports",
        null=True,
        blank=True,
        default=None,
    )
    reviewed_at = models.DateTimeField("рассмотрена", null=True, blank=True, default=None)
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "жалоба"
        verbose_name_plural = "жалобы"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(target_type__in=["review", "comment"]),
                name="community_report_target_type_valid",
            ),
            models.CheckConstraint(
                condition=Q(target_id__gte=1),
                name="community_report_target_positive",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["open", "reviewed", "dismissed"]),
                name="community_report_status_valid",
            ),
            models.UniqueConstraint(
                fields=("reporter", "target_type", "target_id"),
                condition=Q(status="open"),
                name="community_report_unique_open_target",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="open", reviewer__isnull=True, reviewed_at__isnull=True)
                    | Q(
                        status__in=["reviewed", "dismissed"],
                        reviewer__isnull=False,
                        reviewed_at__isnull=False,
                    )
                ),
                name="community_report_review_consistency",
            ),
        ]
        indexes = [
            models.Index(
                fields=("status", "-created_at"),
                name="comm_report_status_time_idx",
            ),
            models.Index(
                fields=("target_type", "target_id", "-created_at"),
                name="comm_report_target_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Report {self.pk} {self.target_type}:{self.target_id} status={self.status}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            old = (
                type(self)
                .objects.filter(pk=self.pk)
                .values("reporter_id", "target_type", "target_id")
                .first()
            )
            if old is not None and (
                old["reporter_id"] != self.reporter_id
                or old["target_type"] != self.target_type
                or old["target_id"] != self.target_id
            ):
                raise ValidationError("Заявителя и цель жалобы менять нельзя.")
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        if self.target_type not in self.TargetType.values:
            raise ValidationError({"target_type": "Неизвестный тип цели жалобы."})
        if (
            not isinstance(self.target_id, int)
            or isinstance(self.target_id, bool)
            or self.target_id < 1
        ):
            raise ValidationError({"target_id": "ID цели должен быть положительным."})
        self.reason = _clean_user_text(
            self.reason,
            field="reason",
            max_length=MAX_REPORT_REASON_LENGTH,
        )
        if self.status not in self.Status.values:
            raise ValidationError({"status": "Неизвестный статус жалобы."})
        if self.status == self.Status.OPEN:
            self.reviewer = None
            self.reviewed_at = None
        else:
            if self.reviewer_id is None:
                raise ValidationError({"reviewer": "Для закрытой жалобы нужен проверяющий."})
            if self.reviewed_at is None:
                self.reviewed_at = timezone.now()

    def is_reported_by(self, actor) -> bool:
        return _actor_is_active_owner(actor, self.reporter_id)
