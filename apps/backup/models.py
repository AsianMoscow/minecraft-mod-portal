"""Модели резервного копирования: задания экспорта архива."""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q, Value
from django.utils import timezone


class BackupJob(models.Model):
    """Задание на формирование полного архива данных."""

    class Status(models.TextChoices):
        QUEUED = "queued", "В очереди"
        RUNNING = "running", "Выполняется"
        READY = "ready", "Готов"
        FAILED = "failed", "Ошибка"

    ACTIVE_STATUSES = (Status.QUEUED, Status.RUNNING)
    TERMINAL_STATUSES = (Status.READY, Status.FAILED)

    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="запросил",
        on_delete=models.PROTECT,
        related_name="backup_jobs",
    )
    status = models.CharField(
        "статус",
        max_length=16,
        choices=Status.choices,
        default=Status.QUEUED,
        db_index=True,
    )
    requested_at = models.DateTimeField("запрошен", default=timezone.now)
    started_at = models.DateTimeField("начат", null=True, blank=True, default=None)
    finished_at = models.DateTimeField("завершён", null=True, blank=True, default=None)
    archive_path_internal = models.CharField(
        "внутренний путь архива", max_length=500, blank=True, default=""
    )
    sha256 = models.CharField("SHA-256", max_length=64, blank=True, default="")
    size_bytes = models.PositiveBigIntegerField("размер, байт", null=True, blank=True, default=None)
    expires_at = models.DateTimeField("истекает", null=True, blank=True, default=None)
    error_code = models.CharField("код ошибки", max_length=64, blank=True, default="")
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "задание резервной копии"
        verbose_name_plural = "задания резервных копий"
        ordering = ("-requested_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                Value(1),
                condition=Q(status__in=["queued", "running"]),
                name="backup_job_single_active",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["queued", "running", "ready", "failed"]),
                name="backup_job_status_valid",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status="ready")
                    | Q(
                        finished_at__isnull=False,
                        archive_path_internal__gt="",
                        sha256__gt="",
                        size_bytes__isnull=False,
                    )
                ),
                name="backup_job_ready_consistent",
            ),
        ]
        indexes = [
            models.Index(fields=("status", "-requested_at"), name="backup_job_status_time_idx"),
            models.Index(
                fields=("requester", "-requested_at"), name="backup_job_requester_time_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"BackupJob {self.pk} status={self.status}"

    def save(self, *args, **kwargs):
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        self.error_code = (self.error_code or "").strip()
        self.archive_path_internal = (self.archive_path_internal or "").strip()
        self.sha256 = (self.sha256 or "").strip()
        if self.status not in self.Status.values:
            raise ValidationError({"status": "Неизвестный статус задания."})
        if self.size_bytes is not None and self.size_bytes < 0:
            raise ValidationError({"size_bytes": "Размер не может быть отрицательным."})
        if self.status == self.Status.READY:
            if self.finished_at is None or not self.archive_path_internal or not self.sha256:
                raise ValidationError(
                    "Готовый архив требует времени завершения, пути и SHA-256."
                )
            if self.size_bytes is None:
                raise ValidationError("Готовый архив требует размера.")
        if len(self.sha256) not in (0, 64):
            raise ValidationError({"sha256": "SHA-256 должен быть длиной 64 символа."})

    @property
    def has_archive(self) -> bool:
        return self.status == self.Status.READY and bool(self.archive_path_internal)
