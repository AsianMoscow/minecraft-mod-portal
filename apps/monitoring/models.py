from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class StatusSample(models.Model):
    """Один результат опроса Minecraft-endpoint.

    Отсутствие числовых значений хранится как ``NULL``: неизвестный результат
    нельзя заменять нулевым онлайном.
    """

    class Availability(models.TextChoices):
        ONLINE = "online", "В сети"
        OFFLINE = "offline", "Не в сети"
        UNKNOWN = "unknown", "Статус неизвестен"
        ERROR = "error", "Ошибка проверки"

    endpoint = models.ForeignKey(
        "catalog.Endpoint",
        verbose_name="endpoint",
        on_delete=models.CASCADE,
        related_name="status_samples",
    )
    checked_at = models.DateTimeField("проверено", default=timezone.now)
    window_start = models.DateTimeField(
        "начало окна", null=True, blank=True, default=None
    )
    availability = models.CharField(
        "доступность",
        max_length=16,
        choices=Availability.choices,
        default=Availability.UNKNOWN,
    )
    players_online = models.PositiveIntegerField(
        "игроков онлайн", null=True, blank=True, default=None
    )
    players_max = models.PositiveIntegerField(
        "максимум игроков", null=True, blank=True, default=None
    )
    latency_ms = models.PositiveIntegerField("задержка, мс", null=True, blank=True, default=None)
    error_code = models.CharField(  # noqa: DJ001 — отсутствие ошибки = NULL
        "код ошибки", max_length=64, null=True, blank=True, default=None
    )

    class Meta:
        verbose_name = "замер статуса"
        verbose_name_plural = "замеры статуса"
        ordering = ("-checked_at", "-pk")
        indexes = [
            models.Index(
                fields=("endpoint", "checked_at"),
                name="mon_sample_endpoint_time_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=("endpoint", "window_start"),
                condition=Q(window_start__isnull=False),
                name="monitoring_sample_unique_window",
            ),
            models.CheckConstraint(
                condition=Q(availability__in=["online", "offline", "unknown", "error"]),
                name="monitoring_sample_availability_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(players_online__isnull=True)
                    | Q(players_max__isnull=True)
                    | Q(players_online__lte=F("players_max"))
                ),
                name="monitoring_sample_players_max_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    Q(availability="online")
                    | (Q(players_online__isnull=True) & Q(players_max__isnull=True))
                ),
                name="monitoring_sample_non_online_no_counts",
            ),
        ]

    def __str__(self) -> str:
        return f"endpoint {self.endpoint_id}: {self.availability} at {self.checked_at}"

    def save(self, *args, **kwargs):
        self._normalize_optional_fields()
        self._validate_sample()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_optional_fields()
        self._validate_sample()
        super().clean()

    def _normalize_optional_fields(self) -> None:
        if isinstance(self.error_code, str):
            self.error_code = self.error_code.strip() or None

    def _validate_sample(self) -> None:
        if self.availability not in self.Availability.values:
            raise ValidationError({"availability": "Неизвестное значение доступности."})
        for field in ("players_online", "players_max", "latency_ms"):
            value = getattr(self, field)
            if value is not None and value < 0:
                raise ValidationError({field: "Значение не может быть отрицательным."})
        if (
            self.players_online is not None
            and self.players_max is not None
            and self.players_online > self.players_max
        ):
            raise ValidationError(
                {"players_online": "Число игроков не может превышать максимум."}
            )
        if self.availability != self.Availability.ONLINE and (
            self.players_online is not None or self.players_max is not None
        ):
            raise ValidationError(
                {"availability": "Для не-онлайн замера количество игроков должно быть неизвестно."}
            )


class CheckDispatch(models.Model):
    """Отметка о постановке задачи проверки endpoint на 5-минутное окно."""

    endpoint = models.ForeignKey(
        "catalog.Endpoint",
        verbose_name="endpoint",
        on_delete=models.CASCADE,
        related_name="check_dispatches",
    )
    window_start = models.DateTimeField("начало окна")
    created_at = models.DateTimeField("создано", auto_now_add=True)

    class Meta:
        verbose_name = "постановка проверки"
        verbose_name_plural = "постановки проверок"
        ordering = ("-window_start", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("endpoint", "window_start"),
                name="monitoring_dispatch_unique_window",
            ),
        ]
        indexes = [
            models.Index(
                fields=("window_start", "endpoint"),
                name="mon_disp_win_ep_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"endpoint {self.endpoint_id} window {self.window_start}"


class PollBackoff(models.Model):
    """Состояние экспоненциального backoff для endpoint при повторных сбоях.

    Создаётся и обновляется в ``sampler.check_endpoint`` под advisory lock,
    читается планировщиком ``scheduler.due_endpoints``: пока ``retry_at`` в
    будущем, endpoint не ставится в очередь нового опроса.
    """

    endpoint = models.OneToOneField(
        "catalog.Endpoint",
        verbose_name="endpoint",
        on_delete=models.CASCADE,
        related_name="poll_backoff",
    )
    consecutive_failures = models.PositiveIntegerField(
        "подряд ошибок", default=0
    )
    retry_at = models.DateTimeField(
        "повтор не ранее", null=True, blank=True, default=None
    )
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "backoff опроса"
        verbose_name_plural = "backoff опросов"

    def __str__(self) -> str:
        return f"endpoint {self.endpoint_id}: {self.consecutive_failures} ошибок"
