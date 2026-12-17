from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class ChangeProposal(models.Model):
    """Предложение изменить карточку сервера на основании фактов веб-паука."""

    class Status(models.TextChoices):
        PENDING = "pending", "Ожидает решения"
        ACCEPTED = "accepted", "Принято"
        PARTIALLY_ACCEPTED = "partially_accepted", "Принято частично"
        REJECTED = "rejected", "Отклонено"
        CONFLICTED = "conflicted", "Конфликт версии"

    ALLOWED_TRANSITIONS = {
        Status.PENDING: frozenset(
            {
                Status.ACCEPTED,
                Status.PARTIALLY_ACCEPTED,
                Status.REJECTED,
                Status.CONFLICTED,
            }
        ),
        Status.CONFLICTED: frozenset(
            {
                Status.PENDING,
                Status.ACCEPTED,
                Status.PARTIALLY_ACCEPTED,
                Status.REJECTED,
            }
        ),
    }

    server = models.ForeignKey(
        "catalog.Server",
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="change_proposals",
    )
    source_run = models.ForeignKey(
        "crawler.CrawlRun",
        verbose_name="запуск обхода",
        on_delete=models.SET_NULL,
        related_name="change_proposals",
        null=True,
        blank=True,
        default=None,
    )
    base_version = models.PositiveIntegerField("версия сервера при подготовке")
    fingerprint = models.CharField("отпечаток предложения", max_length=64)
    status = models.CharField(
        "статус",
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING,
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="проверяющий",
        on_delete=models.SET_NULL,
        related_name="reviewed_change_proposals",
        null=True,
        blank=True,
        default=None,
    )
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "предложение изменения"
        verbose_name_plural = "предложения изменений"
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("fingerprint",),
                name="moderation_proposal_unique_fingerprint",
            ),
            models.CheckConstraint(
                condition=Q(
                    status__in=[
                        "pending",
                        "accepted",
                        "partially_accepted",
                        "rejected",
                        "conflicted",
                    ]
                ),
                name="moderation_proposal_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(base_version__gte=1),
                name="moderation_proposal_base_version_positive",
            ),
            models.CheckConstraint(
                condition=~Q(fingerprint=""),
                name="moderation_proposal_fingerprint_not_empty",
            ),
        ]
        indexes = [
            models.Index(
                fields=("server", "status", "-created_at"),
                name="mod_prop_server_status_idx",
            ),
            models.Index(
                fields=("status", "-created_at"),
                name="mod_prop_status_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Proposal {self.pk} server={self.server_id} status={self.status}"

    def save(self, *args, **kwargs):
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        self.fingerprint = (self.fingerprint or "").strip().lower()
        if self.base_version is None or self.base_version < 1:
            raise ValidationError(
                {"base_version": "Версия сервера при подготовке должна быть положительной."}
            )
        if len(self.fingerprint) != 64 or any(
            ch not in "0123456789abcdef" for ch in self.fingerprint
        ):
            raise ValidationError(
                {"fingerprint": "Отпечаток должен быть SHA-256 в шестнадцатеричном виде."}
            )
        if self.status not in self.Status.values:
            raise ValidationError({"status": "Неизвестный статус предложения."})

    def transition_to(self, new_status: str, *, reviewer=None) -> None:
        if new_status not in self.Status.values:
            raise ValidationError({"status": "Неизвестный статус предложения."})
        if new_status == self.status:
            return
        allowed = self.ALLOWED_TRANSITIONS.get(self.status, frozenset())
        if new_status not in allowed:
            raise ValidationError(
                {"status": f"Переход {self.status} → {new_status} недопустим."}
            )
        self.status = new_status
        if reviewer is not None:
            self.reviewer = reviewer
        self.save()


class FieldDiff(models.Model):
    """Одно изменение поля/server_mod в предложении."""

    class ChangeType(models.TextChoices):
        ADD = "add", "Добавление"
        REMOVE = "remove", "Удаление"
        REPLACE = "replace", "Замена"

    proposal = models.ForeignKey(
        ChangeProposal,
        verbose_name="предложение",
        on_delete=models.CASCADE,
        related_name="diffs",
    )
    field_path = models.CharField("путь поля", max_length=200)
    change_type = models.CharField(
        "тип изменения",
        max_length=16,
        choices=ChangeType.choices,
    )
    before_value = models.JSONField("было", null=True, blank=True, default=None)
    after_value = models.JSONField("стало", null=True, blank=True, default=None)
    accepted = models.BooleanField("принято", null=True, blank=True, default=None)
    position = models.PositiveIntegerField("порядок", default=0)
    created_at = models.DateTimeField("создано", auto_now_add=True)

    class Meta:
        verbose_name = "изменение поля"
        verbose_name_plural = "изменения полей"
        ordering = ("proposal_id", "position", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("proposal", "position"),
                name="moderation_diff_unique_position",
            ),
            models.CheckConstraint(
                condition=~Q(field_path=""),
                name="moderation_diff_field_path_not_empty",
            ),
            models.CheckConstraint(
                condition=Q(change_type__in=["add", "remove", "replace"]),
                name="moderation_diff_change_type_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(change_type="add", before_value__isnull=True, after_value__isnull=False)
                    | Q(change_type="remove", before_value__isnull=False, after_value__isnull=True)
                    | Q(
                        change_type="replace",
                        before_value__isnull=False,
                        after_value__isnull=False,
                    )
                ),
                name="moderation_diff_values_match_change_type",
            ),
        ]
        indexes = [
            models.Index(
                fields=("proposal", "position"),
                name="mod_diff_proposal_order_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.proposal_id}: {self.change_type} {self.field_path}"

    def save(self, *args, **kwargs):
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        self.field_path = (self.field_path or "").strip()
        if not self.field_path:
            raise ValidationError({"field_path": "Путь поля не может быть пустым."})
        if self.change_type not in self.ChangeType.values:
            raise ValidationError({"change_type": "Неизвестный тип изменения."})
        if self.change_type == self.ChangeType.ADD:
            if self.before_value is not None or self.after_value is None:
                raise ValidationError(
                    {
                        "change_type": (
                            "Для добавления before_value должен быть None, after_value — задан."
                        )
                    }
                )
        elif self.change_type == self.ChangeType.REMOVE:
            if self.before_value is None or self.after_value is not None:
                raise ValidationError(
                    {
                        "change_type": (
                            "Для удаления before_value должен быть задан, after_value — None."
                        )
                    }
                )
        elif self.before_value is None or self.after_value is None:
            raise ValidationError(
                {"change_type": "Для замены должны быть заданы before_value и after_value."}
            )


class ModerationDecision(models.Model):
    """Решение администратора по предложению; запись хранится для истории."""

    class DecisionType(models.TextChoices):
        ACCEPTED = "accepted", "Принять"
        PARTIALLY_ACCEPTED = "partially_accepted", "Принять частично"
        REJECTED = "rejected", "Отклонить"

    proposal = models.ForeignKey(
        ChangeProposal,
        verbose_name="предложение",
        on_delete=models.PROTECT,
        related_name="decisions",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="проверяющий",
        on_delete=models.PROTECT,
        related_name="moderation_decisions",
    )
    decision_type = models.CharField(
        "тип решения",
        max_length=24,
        choices=DecisionType.choices,
    )
    accepted_paths = models.JSONField("принятые пути", default=list, blank=True)
    reason = models.TextField("причина", blank=True, default="")
    resulting_server_version = models.PositiveIntegerField(
        "версия сервера после решения",
        null=True,
        blank=True,
        default=None,
    )
    decided_at = models.DateTimeField("решено", default=timezone.now)

    class Meta:
        verbose_name = "решение по предложению"
        verbose_name_plural = "решения по предложениям"
        ordering = ("-decided_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    decision_type__in=[
                        "accepted",
                        "partially_accepted",
                        "rejected",
                    ]
                ),
                name="moderation_decision_type_valid",
            ),
        ]
        indexes = [
            models.Index(
                fields=("proposal", "-decided_at"),
                name="mod_dec_proposal_time_idx",
            ),
            models.Index(
                fields=("reviewer", "-decided_at"),
                name="mod_dec_reviewer_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Decision {self.pk} proposal={self.proposal_id} {self.decision_type}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Запись решения неизменяема.")
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def delete(self, *args, **kwargs):
        raise ValidationError("Запись решения нельзя удалить.")

    def _normalize_and_validate(self) -> None:
        self.reason = (self.reason or "").strip()
        if self.decision_type not in self.DecisionType.values:
            raise ValidationError({"decision_type": "Неизвестный тип решения."})
        paths = self.accepted_paths
        if not isinstance(paths, list):
            raise ValidationError({"accepted_paths": "Ожидается список путей."})
        normalized = []
        for path in paths:
            if not isinstance(path, str) or not path.strip():
                raise ValidationError(
                    {"accepted_paths": "Все пути должны быть непустыми строками."}
                )
            value = path.strip()
            if value in normalized:
                raise ValidationError({"accepted_paths": "Пути не должны повторяться."})
            normalized.append(value)
        if self.decision_type == self.DecisionType.REJECTED and normalized:
            raise ValidationError(
                {"accepted_paths": "При отклонении список принятых путей должен быть пуст."}
            )
        if self.decision_type in (
            self.DecisionType.ACCEPTED,
            self.DecisionType.PARTIALLY_ACCEPTED,
        ) and not normalized:
            raise ValidationError(
                {"accepted_paths": "Для принятия нужен хотя бы один принятый путь."}
            )
        self.accepted_paths = normalized
        if self.resulting_server_version is not None and self.resulting_server_version < 1:
            raise ValidationError(
                {"resulting_server_version": "Версия сервера должна быть положительной."}
            )


class ManualFieldLock(models.Model):
    """Ручная блокировка отдельного поля сервера от изменений предложений."""

    server = models.ForeignKey(
        "catalog.Server",
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="manual_field_locks",
    )
    field_path = models.CharField("путь поля", max_length=100)
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="заблокировал",
        on_delete=models.PROTECT,
        related_name="locked_manual_fields",
    )
    reason = models.TextField("причина", blank=True, default="")
    created_at = models.DateTimeField("создано", auto_now_add=True)

    class Meta:
        verbose_name = "ручная блокировка поля"
        verbose_name_plural = "ручные блокировки полей"
        ordering = ("server_id", "field_path", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("server", "field_path"),
                name="moderation_field_lock_unique_server_path",
            ),
            models.CheckConstraint(
                condition=~Q(field_path=""),
                name="moderation_field_lock_path_not_empty",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}:{self.field_path} locked_by={self.locked_by_id}"

    def save(self, *args, **kwargs):
        self.field_path = (self.field_path or "").strip()
        self.reason = (self.reason or "").strip()
        if not self.field_path:
            raise ValidationError({"field_path": "Путь поля не может быть пустым."})
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self.field_path = (self.field_path or "").strip()
        self.reason = (self.reason or "").strip()
        if not self.field_path:
            raise ValidationError({"field_path": "Путь поля не может быть пустым."})
        super().clean()
