from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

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
