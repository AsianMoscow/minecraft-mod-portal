import json

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

MAX_METADATA_BYTES = 4096


class AuditEvent(models.Model):
    """Неизменяемое событие журнала аудита.

    Модуль не импортирует бизнес-модели: актор и цель хранятся как нейтральные
    идентификаторы. Запись события возможна только при создании; изменение и
    удаление существующей записи через модель запрещены (append-only на уровне
    приложения). Интерфейс редактирования в Django admin не регистрируется.
    """

    class ActorType(models.TextChoices):
        USER = "user", "Пользователь"
        SYSTEM = "system", "Система"

    actor_type = models.CharField(
        "тип актора",
        max_length=16,
        choices=ActorType.choices,
        default=ActorType.SYSTEM,
    )
    actor_id = models.PositiveBigIntegerField("ID актора", null=True, blank=True, default=None)
    verb = models.CharField("действие", max_length=100)
    target_type = models.CharField("тип объекта", max_length=64)
    target_id = models.CharField("ID объекта", max_length=128)
    request_id = models.CharField(  # noqa: DJ001 — отсутствие значения = NULL
        "ID запроса", max_length=128, null=True, blank=True, default=None
    )
    job_id = models.CharField(  # noqa: DJ001 — отсутствие значения = NULL
        "ID задания", max_length=128, null=True, blank=True, default=None
    )
    idempotency_key = models.CharField(  # noqa: DJ001 — отсутствие значения = NULL
        "ключ идемпотентности",
        max_length=64,
        null=True,
        blank=True,
        default=None,
        unique=True,
    )
    before_hash = models.CharField(  # noqa: DJ001 — отсутствие значения = NULL
        "хэш до", max_length=128, null=True, blank=True, default=None
    )
    after_hash = models.CharField(  # noqa: DJ001 — отсутствие значения = NULL
        "хэш после", max_length=128, null=True, blank=True, default=None
    )
    metadata_redacted = models.JSONField("безопасные метаданные", default=dict, blank=True)
    created_at = models.DateTimeField("создано", auto_now_add=True)

    class Meta:
        verbose_name = "событие аудита"
        verbose_name_plural = "события аудита"
        ordering = ("-created_at", "-pk")
        indexes = [
            models.Index(
                fields=("actor_id", "-created_at"),
                name="audit_actor_time_idx",
            ),
            models.Index(
                fields=("target_type", "target_id", "-created_at"),
                name="audit_target_time_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(actor_type__in=["user", "system"]),
                name="audit_event_actor_type_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(actor_type="user", actor_id__isnull=False)
                    | Q(actor_type="system", actor_id__isnull=True)
                ),
                name="audit_event_actor_consistent",
            ),
            models.CheckConstraint(
                condition=~Q(verb=""),
                name="audit_event_verb_not_empty",
            ),
            models.CheckConstraint(
                condition=~Q(target_type=""),
                name="audit_event_target_type_not_empty",
            ),
            models.CheckConstraint(
                condition=~Q(target_id=""),
                name="audit_event_target_id_not_empty",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"{self.created_at}: {self.actor_type} {self.verb} {self.target_type}:{self.target_id}"
        )

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Событие аудита неизменяемо: изменение запрещено.")
        self._normalize_fields()
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Событие аудита неизменяемо: удаление запрещено.")

    def clean(self) -> None:
        self._normalize_fields()
        super().clean()

    def _normalize_fields(self) -> None:
        for field in (
            "verb",
            "target_type",
            "target_id",
            "request_id",
            "job_id",
            "idempotency_key",
            "before_hash",
            "after_hash",
        ):
            value = getattr(self, field)
            if isinstance(value, str):
                value = value.strip()
                optional_fields = (
                    "request_id",
                    "job_id",
                    "idempotency_key",
                    "before_hash",
                    "after_hash",
                )
                if field in optional_fields and not value:
                    value = None
            setattr(self, field, value)
            if field in ("verb", "target_type", "target_id") and not value:
                raise ValidationError({field: "Поле не может быть пустым."})
        if self.idempotency_key is not None:
            self.idempotency_key = self.idempotency_key.lower()
            if len(self.idempotency_key) != 64 or any(
                ch not in "0123456789abcdef" for ch in self.idempotency_key
            ):
                raise ValidationError(
                    {"idempotency_key": "Ключ должен быть SHA-256 в шестнадцатеричном виде."}
                )
        if self.metadata_redacted is None:
            self.metadata_redacted = {}
        if not isinstance(self.metadata_redacted, dict):
            raise ValidationError({"metadata_redacted": "Ожидается JSON-объект."})
        if any(not isinstance(key, str) for key in self.metadata_redacted):
            raise ValidationError({"metadata_redacted": "Ключи метаданных должны быть строками."})
        try:
            encoded = json.dumps(
                self.metadata_redacted,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValidationError(
                {"metadata_redacted": "Метаданные должны быть JSON-совместимы."}
            ) from exc
        if len(encoded) > MAX_METADATA_BYTES:
            raise ValidationError(
                {"metadata_redacted": (f"Размер метаданных превышает {MAX_METADATA_BYTES} байт.")}
            )
