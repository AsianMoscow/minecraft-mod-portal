import ipaddress
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q

_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")


def normalize_hostname(value: str) -> str:
    """Нормализовать DNS-имя, IPv4 или IPv6 без сетевых запросов."""
    if not isinstance(value, str):
        raise ValidationError("hostname должен быть строкой.")
    host = value.strip().lower()
    if not host or any(char.isspace() for char in host) or "%" in host:
        raise ValidationError("Укажите корректное DNS-имя, IPv4 или IPv6.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return str(address)
    if host.endswith("."):
        host = host[:-1]
    if not host or len(host) > 253:
        raise ValidationError("DNS-имя должно быть длиной до 253 символов.")
    labels = host.split(".")
    if any(not label or len(label) > 63 or not _DNS_LABEL_RE.fullmatch(label) for label in labels):
        raise ValidationError("Укажите DNS-имя, IPv4 или IPv6 без схемы, пути и порта.")
    return host


def validate_hostname(value: str) -> None:
    normalize_hostname(value)


def normalize_http_url(value: str) -> str:
    """Проверить внешний HTTP(S)-URL и нормализовать схему и хост."""
    if not isinstance(value, str):
        raise ValidationError("URL должен быть строкой.")
    raw = value.strip()
    if (
        not raw
        or "\\" in raw
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in raw)
    ):
        raise ValidationError("Укажите корректный URL http:// или https://.")
    try:
        parts = urlsplit(raw)
        port = parts.port
        host = parts.hostname
    except ValueError as exc:
        raise ValidationError("Укажите корректный URL http:// или https://.") from exc
    scheme = parts.scheme.lower()
    if (
        scheme not in ("http", "https")
        or not parts.netloc
        or not host
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValidationError("Допустимы только внешние URL http:// или https://.")
    try:
        host = normalize_hostname(host)
    except ValidationError as exc:
        raise ValidationError("Укажите корректный URL http:// или https://.") from exc
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, parts.fragment))


def validate_http_url(value: str) -> None:
    normalize_http_url(value)


class Server(models.Model):
    """Карточка Minecraft-сервера.

    Скрытая запись по умолчанию не попадает в публичные выборки; архивирование
    выполняется мягко через ``visibility=archived`` и сохраняет запись со
    связями.
    """

    class Edition(models.TextChoices):
        JAVA = "java", "Java"
        BEDROCK = "bedrock", "Bedrock"

    class Visibility(models.TextChoices):
        HIDDEN = "hidden", "Скрыт"
        PUBLISHED = "published", "Опубликован"
        ARCHIVED = "archived", "Архив"

    slug = models.SlugField("slug", max_length=100, unique=True)
    name = models.CharField("название", max_length=150)
    edition = models.CharField("издание", max_length=16, choices=Edition.choices)
    minecraft_version = models.CharField("версия Minecraft", max_length=64, blank=True, default="")
    description = models.TextField("описание", blank=True, default="")
    logo = models.CharField("логотип", max_length=500, blank=True, default="")
    visibility = models.CharField(
        "видимость",
        max_length=16,
        choices=Visibility.choices,
        default=Visibility.HIDDEN,
        db_index=True,
    )
    version = models.PositiveIntegerField("версия", default=1)
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "сервер"
        verbose_name_plural = "серверы"
        ordering = ("name", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(edition__in=["java", "bedrock"]),
                name="catalog_server_edition_valid",
            ),
            models.CheckConstraint(
                condition=Q(visibility__in=["hidden", "published", "archived"]),
                name="catalog_server_visibility_valid",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="catalog_server_version_positive",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Endpoint(models.Model):
    """Сетевой адрес сервера; порт хранится отдельно, сетевых запросов нет."""

    server = models.ForeignKey(
        Server,
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="endpoints",
    )
    hostname = models.CharField(
        "адрес",
        max_length=253,
        validators=[validate_hostname],
    )
    port = models.PositiveIntegerField(
        "порт",
        validators=[MinValueValidator(1), MaxValueValidator(65535)],
    )
    edition = models.CharField("издание", max_length=16, choices=Server.Edition.choices)
    is_primary = models.BooleanField("основной", default=False)
    last_validated_at = models.DateTimeField("проверен", null=True, blank=True, default=None)

    class Meta:
        verbose_name = "адрес сервера"
        verbose_name_plural = "адреса серверов"
        ordering = ("hostname", "port", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("server", "hostname", "port"),
                name="catalog_endpoint_unique_target",
            ),
            models.CheckConstraint(
                condition=Q(port__gte=1, port__lte=65535),
                name="catalog_endpoint_port_range",
            ),
            models.CheckConstraint(
                condition=~Q(hostname=""),
                name="catalog_endpoint_hostname_not_empty",
            ),
            models.CheckConstraint(
                condition=Q(edition__in=["java", "bedrock"]),
                name="catalog_endpoint_edition_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.hostname}:{self.port}"

    def save(self, *args, **kwargs):
        self.hostname = normalize_hostname(self.hostname)
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.hostname:
            self.hostname = normalize_hostname(self.hostname)
        super().clean()


def normalize_mod_name(value: str) -> str:
    """Нормализовать имя мода: Unicode NFKC, регистр и пробелы."""
    if not isinstance(value, str):
        raise ValidationError("Имя мода должно быть строкой.")
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    normalized = " ".join(normalized.split())
    if not normalized:
        raise ValidationError("Укажите имя мода.")
    if len(normalized) > 150:
        raise ValidationError("Имя мода должно быть длиной до 150 символов.")
    if any(unicodedata.category(char).startswith("C") for char in normalized):
        raise ValidationError("Имя мода содержит недопустимые управляющие символы.")
    return normalized


def validate_mod_name(value: str) -> None:
    normalize_mod_name(value)


class ModQuerySet(models.QuerySet):
    def search_by_name(self, query: str):
        """Найти моды по части нормализованного имени."""
        if not isinstance(query, str) or not query.strip():
            return self.none()
        try:
            normalized = normalize_mod_name(query)
        except ValidationError:
            return self.none()
        return self.filter(canonical_name__contains=normalized)


class Mod(models.Model):
    """Мод с уникальным нормализованным именем для дедупликации."""

    canonical_name = models.CharField(
        "нормализованное имя",
        max_length=150,
        unique=True,
        validators=[validate_mod_name],
    )
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    objects = ModQuerySet.as_manager()

    class Meta:
        verbose_name = "мод"
        verbose_name_plural = "моды"
        ordering = ("canonical_name", "pk")
        constraints = [
            models.CheckConstraint(
                condition=~Q(canonical_name=""),
                name="catalog_mod_canonical_name_not_empty",
            ),
        ]

    def __str__(self) -> str:
        return self.canonical_name

    def save(self, *args, **kwargs):
        self.canonical_name = normalize_mod_name(self.canonical_name)
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.canonical_name:
            self.canonical_name = normalize_mod_name(self.canonical_name)
        super().clean()


class Modpack(models.Model):
    """Сборка модов сервера; версии и ссылка на скачивание необязательны."""

    server = models.ForeignKey(
        Server,
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="modpacks",
    )
    name = models.CharField("название", max_length=150)
    loader = models.CharField("загрузчик", max_length=32)
    loader_version = models.CharField(  # noqa: DJ001 — отсутствие версии = NULL
        "версия загрузчика", max_length=64, null=True, blank=True, default=None
    )
    version = models.CharField(  # noqa: DJ001 — отсутствие версии = NULL
        "версия сборки", max_length=64, null=True, blank=True, default=None
    )
    download_url = models.CharField(  # noqa: DJ001 — отсутствие URL = NULL
        "ссылка на скачивание",
        max_length=500,
        null=True,
        blank=True,
        default=None,
        validators=[validate_http_url],
    )
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "сборка модов"
        verbose_name_plural = "сборки модов"
        ordering = ("name", "pk")
        constraints = [
            models.CheckConstraint(
                condition=~Q(name=""),
                name="catalog_modpack_name_not_empty",
            ),
            models.CheckConstraint(
                condition=~Q(loader=""),
                name="catalog_modpack_loader_not_empty",
            ),
            models.CheckConstraint(
                condition=(
                    Q(download_url__isnull=True)
                    | Q(download_url="")
                    | Q(download_url__startswith="http://")
                    | Q(download_url__startswith="https://")
                ),
                name="catalog_modpack_download_url_scheme",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if self.download_url == "":
            self.download_url = None
        elif self.download_url is not None:
            self.download_url = normalize_http_url(self.download_url)
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.download_url == "":
            self.download_url = None
        elif self.download_url is not None:
            self.download_url = normalize_http_url(self.download_url)
        super().clean()


class ServerMod(models.Model):
    """Назначение мода серверу, при необходимости в рамках его сборки."""

    server = models.ForeignKey(
        Server,
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="server_mods",
    )
    modpack = models.ForeignKey(
        Modpack,
        verbose_name="сборка модов",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        default=None,
        related_name="server_mods",
    )
    mod = models.ForeignKey(
        Mod,
        verbose_name="мод",
        on_delete=models.CASCADE,
        related_name="server_mods",
    )
    mod_version = models.CharField(  # noqa: DJ001 — отсутствие версии = NULL
        "версия мода", max_length=64, null=True, blank=True, default=None
    )
    verified_at = models.DateTimeField("подтверждено", null=True, blank=True, default=None)

    class Meta:
        verbose_name = "мод сервера"
        verbose_name_plural = "моды серверов"
        ordering = ("server_id", "modpack_id", "mod_id", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("server", "modpack", "mod"),
                nulls_distinct=False,
                name="catalog_servermod_unique_assignment",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}: {self.mod}"

    def save(self, *args, **kwargs):
        self._normalize_optional_fields()
        self._validate_modpack_server()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_optional_fields()
        self._validate_modpack_server()
        super().clean()

    def _normalize_optional_fields(self) -> None:
        if self.mod_version == "":
            self.mod_version = None

    def _validate_modpack_server(self) -> None:
        if self.modpack_id is None or self.server_id is None:
            return
        if Modpack.objects.filter(pk=self.modpack_id).exclude(server_id=self.server_id).exists():
            raise ValidationError({"modpack": "Сборка модов должна принадлежать тому же серверу."})


class WipeEvent(models.Model):
    """Событие вайпа: прошедшее, объявленное или с неизвестной датой."""

    class Status(models.TextChoices):
        OCCURRED = "occurred", "Прошедший"
        ANNOUNCED = "announced", "Объявленный"
        UNKNOWN = "unknown", "Неизвестный"

    server = models.ForeignKey(
        Server,
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="wipe_events",
    )
    wipe_type = models.CharField(  # noqa: DJ001 — отсутствие типа = NULL
        "тип вайпа", max_length=32, null=True, blank=True, default=None
    )
    occurred_at = models.DateTimeField("дата вайпа", null=True, blank=True, default=None)
    announced_for = models.DateTimeField("объявлен на", null=True, blank=True, default=None)
    source_ref = models.CharField(  # noqa: DJ001 — отсутствие источника = NULL
        "источник", max_length=500, null=True, blank=True, default=None
    )
    note = models.TextField("примечание", blank=True, default="")
    status = models.CharField(
        "статус",
        max_length=16,
        choices=Status.choices,
        default=Status.UNKNOWN,
        db_index=True,
    )
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "событие вайпа"
        verbose_name_plural = "события вайпов"
        ordering = (
            F("occurred_at").desc(nulls_last=True),
            F("announced_for").desc(nulls_last=True),
            "pk",
        )
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["occurred", "announced", "unknown"]),
                name="catalog_wipe_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(status="occurred", occurred_at__isnull=False) | ~Q(status="occurred"),
                name="catalog_wipe_occurred_requires_date",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="announced",
                    announced_for__isnull=False,
                    occurred_at__isnull=True,
                )
                | ~Q(status="announced"),
                name="catalog_wipe_announced_requires_announcement",
            ),
            models.CheckConstraint(
                condition=Q(
                    status="unknown",
                    occurred_at__isnull=True,
                    announced_for__isnull=True,
                )
                | ~Q(status="unknown"),
                name="catalog_wipe_unknown_has_no_dates",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}: {self.status}"

    def save(self, *args, **kwargs):
        self._normalize_optional_fields()
        self._validate_status_dates()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_optional_fields()
        self._validate_status_dates()
        super().clean()

    def _normalize_optional_fields(self) -> None:
        if self.wipe_type == "":
            self.wipe_type = None
        if self.source_ref == "":
            self.source_ref = None
        if not self.note:
            self.note = ""

    def _validate_status_dates(self) -> None:
        if self.status == self.Status.OCCURRED and self.occurred_at is None:
            raise ValidationError({"occurred_at": "Для прошедшего вайпа укажите дату."})
        if self.status == self.Status.ANNOUNCED:
            if self.announced_for is None:
                raise ValidationError(
                    {"announced_for": "Для объявленного вайпа укажите дату анонса."}
                )
            if self.occurred_at is not None:
                raise ValidationError(
                    {"occurred_at": "У объявленного вайпа не может быть даты проведения."}
                )
        if self.status == self.Status.UNKNOWN and (
            self.occurred_at is not None or self.announced_for is not None
        ):
            raise ValidationError({"status": "У вайпа с неизвестной датой не должно быть дат."})


def normalize_feature_key(value: str) -> str:
    """Нормализовать ключ игровой особенности без изменения смысла."""
    if not isinstance(value, str):
        raise ValidationError("Ключ особенности должен быть строкой.")
    key = " ".join(value.split()).casefold()
    if not key or len(key) > 64:
        raise ValidationError("Ключ особенности должен быть непустым, до 64 символов.")
    if any(unicodedata.category(char).startswith("C") for char in key):
        raise ValidationError("Ключ особенности содержит недопустимые символы.")
    return key


def validate_feature_key(value: str) -> None:
    normalize_feature_key(value)


class GameFeature(models.Model):
    """Значение игровой особенности (PvP, экономика, квесты и т.п.) сервера."""

    server = models.ForeignKey(
        Server,
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="game_features",
    )
    key = models.CharField(
        "ключ",
        max_length=64,
        validators=[validate_feature_key],
    )
    value = models.TextField("значение")

    class Meta:
        verbose_name = "игровая особенность"
        verbose_name_plural = "игровые особенности"
        ordering = ("server_id", "key", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("server", "key"),
                name="catalog_gamefeature_unique_key",
            ),
            models.CheckConstraint(
                condition=~Q(key=""),
                name="catalog_gamefeature_key_not_empty",
            ),
            models.CheckConstraint(
                condition=~Q(value=""),
                name="catalog_gamefeature_value_not_empty",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}: {self.key}"

    def save(self, *args, **kwargs):
        self._normalize_fields()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_fields()
        super().clean()

    def _normalize_fields(self) -> None:
        if isinstance(self.key, str):
            self.key = normalize_feature_key(self.key)
        if isinstance(self.value, str):
            self.value = self.value.strip()
            if not self.value:
                raise ValidationError({"value": "Значение особенности не может быть пустым."})
        elif self.value is None:
            raise ValidationError({"value": "Значение особенности не может быть пустым."})


class ServerLink(models.Model):
    """Внешняя ссылка сервера: разрешены только HTTP(S)-адреса."""

    class LinkType(models.TextChoices):
        WEBSITE = "website", "Сайт"
        DISCORD = "discord", "Discord"
        TELEGRAM = "telegram", "Telegram"
        VK = "vk", "VK"

    server = models.ForeignKey(
        Server,
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="links",
    )
    link_type = models.CharField("тип ссылки", max_length=16, choices=LinkType.choices)
    url = models.CharField(
        "URL",
        max_length=500,
        validators=[validate_http_url],
    )
    is_official = models.BooleanField("официальная", default=False)

    class Meta:
        verbose_name = "ссылка сервера"
        verbose_name_plural = "ссылки серверов"
        ordering = ("server_id", "link_type", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(link_type__in=["website", "discord", "telegram", "vk"]),
                name="catalog_serverlink_type_valid",
            ),
            models.CheckConstraint(
                condition=~Q(url="")
                & (Q(url__startswith="http://") | Q(url__startswith="https://")),
                name="catalog_serverlink_url_scheme",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}: {self.link_type}"

    def save(self, *args, **kwargs):
        self.url = normalize_http_url(self.url)
        super().save(*args, **kwargs)

    def clean(self) -> None:
        if self.url:
            self.url = normalize_http_url(self.url)
        super().clean()


class MediaAsset(models.Model):
    """Медиа сервера: только внешние HTTP(S)-источники, сортировка стабильна."""

    class MediaType(models.TextChoices):
        IMAGE = "image", "Изображение"
        VIDEO = "video", "Видео"

    server = models.ForeignKey(
        Server,
        verbose_name="сервер",
        on_delete=models.CASCADE,
        related_name="media_assets",
    )
    media_type = models.CharField("тип медиа", max_length=16, choices=MediaType.choices)
    file_or_external_url = models.CharField(
        "файл или внешний URL",
        max_length=500,
        validators=[validate_http_url],
    )
    attribution = models.CharField(  # noqa: DJ001 — отсутствие атрибуции = NULL
        "атрибуция", max_length=300, null=True, blank=True, default=None
    )
    sort_order = models.PositiveIntegerField("порядок", default=0)

    class Meta:
        verbose_name = "медиа сервера"
        verbose_name_plural = "медиа серверов"
        ordering = ("server_id", "sort_order", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(media_type__in=["image", "video"]),
                name="catalog_mediaasset_type_valid",
            ),
            models.CheckConstraint(
                condition=~Q(file_or_external_url="")
                & (
                    Q(file_or_external_url__startswith="http://")
                    | Q(file_or_external_url__startswith="https://")
                ),
                name="catalog_mediaasset_source_scheme",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.server_id}: {self.media_type} #{self.sort_order}"

    def save(self, *args, **kwargs):
        self._normalize_fields()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_fields()
        super().clean()

    def _normalize_fields(self) -> None:
        if isinstance(self.attribution, str):
            self.attribution = self.attribution.strip() or None
        self.file_or_external_url = normalize_http_url(self.file_or_external_url)
