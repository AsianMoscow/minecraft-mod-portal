from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.crawler.ssrf import UnsafeUrlError, normalize_url

MAX_SCHEDULE_SLOT = 287


class CrawlSource(models.Model):
    """Одобренный администратором источник для обхода веб-пауком."""

    class RobotsState(models.TextChoices):
        UNKNOWN = "unknown", "Неизвестно"
        ALLOWED = "allowed", "Разрешено"
        DISALLOWED = "disallowed", "Запрещено"

    server = models.ForeignKey(
        "catalog.Server",
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="crawl_sources",
    )
    url = models.URLField("URL", max_length=2048)
    is_approved = models.BooleanField("одобрен администратором", default=False)
    enabled = models.BooleanField("включён", default=True)
    robots_state = models.CharField(
        "состояние robots.txt",
        max_length=16,
        choices=RobotsState.choices,
        default=RobotsState.UNKNOWN,
    )
    schedule_slot = models.PositiveSmallIntegerField(
        "слот суточного расписания", null=True, blank=True, default=None
    )
    next_due_at = models.DateTimeField("следующий запуск", null=True, blank=True, default=None)
    last_checked_at = models.DateTimeField(
        "последняя проверка", null=True, blank=True, default=None
    )
    backoff_until = models.DateTimeField("пауза до", null=True, blank=True, default=None)
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "источник обхода"
        verbose_name_plural = "источники обхода"
        ordering = ("server_id", "url", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("server", "url"),
                name="crawl_source_unique_server_url",
            ),
            models.CheckConstraint(
                condition=Q(robots_state__in=["unknown", "allowed", "disallowed"]),
                name="crawl_source_robots_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(schedule_slot__isnull=True)
                    | Q(schedule_slot__gte=0, schedule_slot__lte=MAX_SCHEDULE_SLOT)
                ),
                name="crawl_source_slot_range",
            ),
        ]
        indexes = [
            models.Index(
                fields=("enabled", "is_approved", "next_due_at"),
                name="crawl_source_due_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}: {self.url}"

    def save(self, *args, **kwargs):
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        try:
            self.url = normalize_url(self.url)
        except UnsafeUrlError as exc:
            raise ValidationError({"url": str(exc)}) from exc
        if self.robots_state not in self.RobotsState.values:
            raise ValidationError({"robots_state": "Неизвестное состояние robots.txt."})
        if self.schedule_slot is not None and not (0 <= self.schedule_slot <= MAX_SCHEDULE_SLOT):
            raise ValidationError({"schedule_slot": "Слот должен быть в диапазоне 0–287."})


class CrawlRun(models.Model):
    """Один запуск обхода источника с историей результата."""

    class Outcome(models.TextChoices):
        QUEUED = "queued", "В очереди"
        RUNNING = "running", "Выполняется"
        SUCCEEDED = "succeeded", "Успешно"
        FAILED = "failed", "Ошибка"
        BLOCKED = "blocked", "Заблокирован"

    ACTIVE_OUTCOMES = (Outcome.QUEUED, Outcome.RUNNING)
    TERMINAL_OUTCOMES = (Outcome.SUCCEEDED, Outcome.FAILED, Outcome.BLOCKED)

    source = models.ForeignKey(
        CrawlSource,
        verbose_name="источник",
        on_delete=models.CASCADE,
        related_name="runs",
    )
    started_at = models.DateTimeField("начат", default=timezone.now)
    completed_at = models.DateTimeField("завершён", null=True, blank=True, default=None)
    outcome = models.CharField(
        "результат",
        max_length=16,
        choices=Outcome.choices,
        default=Outcome.QUEUED,
    )
    pages_count = models.PositiveIntegerField("страниц обработано", default=0)
    bytes_count = models.PositiveBigIntegerField("байт получено", default=0)
    error_code = models.CharField("код ошибки", max_length=64, blank=True, default="")
    extractor_version = models.CharField("версия извлечения", max_length=64, blank=True, default="")
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "запуск обхода"
        verbose_name_plural = "запуски обхода"
        ordering = ("-started_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    outcome__in=[
                        "queued",
                        "running",
                        "succeeded",
                        "failed",
                        "blocked",
                    ]
                ),
                name="crawl_run_outcome_valid",
            ),
            models.UniqueConstraint(
                fields=("source",),
                condition=Q(outcome__in=["queued", "running"]),
                name="crawl_run_unique_active_source",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        outcome__in=["queued", "running"],
                        completed_at__isnull=True,
                    )
                    | Q(
                        outcome__in=["succeeded", "failed", "blocked"],
                        completed_at__isnull=False,
                    )
                ),
                name="crawl_run_completed_consistency",
            ),
        ]
        indexes = [
            models.Index(
                fields=("source", "-started_at"),
                name="crawl_run_source_time_idx",
            ),
            models.Index(
                fields=("outcome", "started_at"),
                name="crawl_run_outcome_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source_id}: {self.outcome} ({self.pk})"

    def clean(self) -> None:
        if self.outcome not in self.Outcome.values:
            raise ValidationError({"outcome": "Неизвестный результат запуска."})
        if self.outcome in self.ACTIVE_OUTCOMES and self.completed_at is not None:
            raise ValidationError(
                {"completed_at": "Активный запуск не может иметь время завершения."}
            )
        if self.outcome in self.TERMINAL_OUTCOMES and self.completed_at is None:
            raise ValidationError(
                {"completed_at": "Завершённый запуск должен иметь время завершения."}
            )
        self.error_code = (self.error_code or "").strip()
        self.extractor_version = (self.extractor_version or "").strip()
        super().clean()


class DiscoveredFact(models.Model):
    """Факт, извлечённый веб-пауком при запуске обхода (не меняет каталог)."""

    run = models.ForeignKey(
        CrawlRun,
        verbose_name="запуск",
        on_delete=models.CASCADE,
        related_name="facts",
    )
    server = models.ForeignKey(
        "catalog.Server",
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="crawled_facts",
    )
    field_key = models.CharField("путь поля", max_length=128)
    value = models.JSONField("значение")
    source_url = models.URLField("URL источника", max_length=2048)
    fetched_at = models.DateTimeField("время получения")
    extractor_version = models.CharField("версия извлечения", max_length=64)
    evidence = models.CharField("подтверждение", max_length=500, blank=True, default="")
    confidence = models.FloatField("уверенность", null=True, blank=True, default=None)
    fingerprint = models.CharField("отпечаток", max_length=64)
    created_at = models.DateTimeField("создано", auto_now_add=True)

    class Meta:
        verbose_name = "обнаруженный факт"
        verbose_name_plural = "обнаруженные факты"
        ordering = ("run_id", "server_id", "field_key", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("run", "fingerprint"),
                name="crawl_fact_unique_run_fingerprint",
            ),
        ]
        indexes = [
            models.Index(
                fields=("server", "field_key"),
                name="crawl_fact_server_field_idx",
            ),
            models.Index(
                fields=("run", "server"),
                name="crawl_fact_run_server_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}: {self.field_key}"
