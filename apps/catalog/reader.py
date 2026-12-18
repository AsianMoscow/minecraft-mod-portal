"""Публичный читающий контракт каталога ``catalog.ServerReader.v1``.

Наружу отдаются только опубликованные серверы. Скрытые, архивные и
отсутствующие записи неотличимы для читателя и дают ``NotFound``.
Необязательные поля со значением ``None`` означают «источник не сообщил /
неизвестно», а не пустой список, пустую строку, ноль или ``False``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.db.models import Exists, F, OuterRef
from django.db.models.functions import Trim

from apps.catalog.models import (
    Endpoint,
    GameFeature,
    MediaAsset,
    Modpack,
    Server,
    ServerLink,
    ServerMod,
    WipeEvent,
    normalize_feature_key,
    normalize_mod_name,
)

CONTRACT_VERSION = "v1"
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


class NotFound(LookupError):
    """Публичная запись каталога не найдена или недоступна читателю."""


@dataclass(frozen=True, slots=True)
class ServerSummary:
    id: int
    slug: str
    name: str
    edition: str
    minecraft_version: str | None
    loader: str | None
    status_display_fields: dict[str, object] | None
    last_wipe: datetime | None
    website_url: str | None


@dataclass(frozen=True, slots=True)
class EndpointInfo:
    id: int
    server_id: int
    hostname: str
    port: int
    edition: str
    is_primary: bool
    last_validated_at: datetime | None


@dataclass(frozen=True, slots=True)
class ModpackInfo:
    id: int
    name: str
    loader: str
    loader_version: str | None
    version: str | None
    download_url: str | None


@dataclass(frozen=True, slots=True)
class ModInfo:
    id: int
    canonical_name: str
    mod_version: str | None
    modpack_id: int | None
    modpack_name: str | None


@dataclass(frozen=True, slots=True)
class MediaInfo:
    id: int
    media_type: str
    media_type_label: str
    url: str
    attribution: str | None


@dataclass(frozen=True, slots=True)
class LinkInfo:
    id: int
    link_type: str
    link_type_label: str
    url: str
    is_official: bool


@dataclass(frozen=True, slots=True)
class FeatureInfo:
    id: int
    key: str
    value: str


@dataclass(frozen=True, slots=True)
class WipeInfo:
    id: int
    status: str
    status_label: str
    wipe_type: str | None
    occurred_at: datetime | None
    announced_for: datetime | None
    source_ref: str | None
    note: str | None


@dataclass(frozen=True, slots=True)
class StatusInfo:
    """Текущий статус сервера из monitoring.StatusReader.v1.

    ``None`` в необязательных полях означает «неизвестно», а не ноль.
    """

    server_id: int
    checked_at: datetime
    availability: str
    players_online: int | None
    players_max: int | None
    latency_ms: int | None
    error_code: str | None
    is_stale: bool = False


@dataclass(frozen=True, slots=True)
class StatusPoint:
    """Точка истории онлайна для графика."""

    checked_at: datetime
    players_online: int | None
    players_max: int | None


@dataclass(frozen=True, slots=True)
class MonitoringInfo:
    """Блок мониторинга сервера.

    ``None`` у серии означает, что источник недоступен; пустой кортеж —
    что источник доступен, но за окно данных нет.
    """

    status: StatusInfo | None
    series_24h: tuple[StatusPoint, ...] | None
    series_7d: tuple[StatusPoint, ...] | None
    series_30d: tuple[StatusPoint, ...] | None


@dataclass(frozen=True, slots=True)
class ServerDetail:
    """Публичные данные карточки сервера по всем информационным блокам."""

    id: int
    slug: str
    name: str
    edition: str
    minecraft_version: str | None
    description: str | None
    logo_url: str | None
    endpoint: EndpointInfo | None
    modpacks: tuple[ModpackInfo, ...]
    mods: tuple[ModInfo, ...]
    media: tuple[MediaInfo, ...]
    links: tuple[LinkInfo, ...]
    features: tuple[FeatureInfo, ...]
    wipes: tuple[WipeInfo, ...]
    last_wipe: WipeInfo | None
    next_wipe: WipeInfo | None
    monitoring: MonitoringInfo | None = None


@dataclass(frozen=True, slots=True)
class Paged[T]:
    items: tuple[T, ...]
    page: int
    page_size: int
    total: int
    total_pages: int
    has_previous: bool
    has_next: bool


@dataclass(frozen=True, slots=True)
class ServerFilters:
    """Разрешённые публичные фильтры списка серверов."""

    edition: str | None = None
    minecraft_version: str | None = None
    loader: str | None = None
    mod: str | None = None

    def __post_init__(self) -> None:
        edition = self._clean_optional(self.edition)
        if edition is not None:
            edition = edition.lower()
            if edition not in Server.Edition.values:
                raise ValidationError({"edition": "Неизвестное издание."})
        minecraft_version = self._clean_optional(self.minecraft_version)
        loader = self._clean_optional(self.loader)
        if loader is not None and len(loader) > 32:
            raise ValidationError({"loader": "Слишком длинное имя загрузчика."})
        mod = self._clean_optional(self.mod)
        if mod is not None:
            mod = normalize_mod_name(mod)
        object.__setattr__(self, "edition", edition)
        object.__setattr__(self, "minecraft_version", minecraft_version)
        object.__setattr__(self, "loader", loader)
        object.__setattr__(self, "mod", mod)

    @staticmethod
    def _clean_optional(value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValidationError("Фильтр должен быть строкой.")
        cleaned = value.strip()
        return cleaned or None


def _get_published_server(server_id: int) -> Server:
    server = Server.objects.filter(
        pk=server_id,
        visibility=Server.Visibility.PUBLISHED,
    ).first()
    if server is None:
        raise NotFound("Сервер не найден.")
    return server


def _safe_logo_url(value: str) -> str | None:
    """Вернуть безопасный URL логотипа: только http(s) или абсолютный путь сайта."""
    text = value.strip()
    if not text or any(ord(char) < 32 or char.isspace() or char == "\\" for char in text):
        return None
    parts = urlsplit(text)
    if parts.scheme:
        if parts.scheme.lower() not in {"http", "https"}:
            return None
        if not parts.netloc or parts.username is not None or parts.password is not None:
            return None
        return text
    if text.startswith("/") and not text.startswith("//"):
        if any(segment == ".." for segment in parts.path.split("/")):
            return None
        return text
    return None


def _safe_external_url(value: str | None) -> str | None:
    """Вернуть безопасный внешний http(s)-URL без учётных данных."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or any(ord(char) < 32 or char.isspace() or char == "\\" for char in text):
        return None
    parts = urlsplit(text)
    if parts.scheme.lower() not in {"http", "https"}:
        return None
    if not parts.netloc or parts.username is not None or parts.password is not None:
        return None
    return text


def _endpoint_dto(endpoint: Endpoint) -> EndpointInfo:
    return EndpointInfo(
        id=endpoint.pk,
        server_id=endpoint.server_id,
        hostname=endpoint.hostname,
        port=endpoint.port,
        edition=endpoint.edition,
        is_primary=endpoint.is_primary,
        last_validated_at=endpoint.last_validated_at,
    )


def _endpoint_info(server: Server) -> EndpointInfo | None:
    endpoint = server.endpoints.order_by("-is_primary", "pk").first()
    if endpoint is None:
        return None
    return _endpoint_dto(endpoint)


def get_published_endpoint(endpoint_id: int) -> EndpointInfo | None:
    """Вернуть endpoint опубликованного сервера по pk или ``None``.

    Скрытые и архивные серверы не отличаются от отсутствующих и дают
    ``None``. Используется смежными модулями для чтения адреса без прямого
    доступа к модели ``Endpoint``.
    """
    endpoint = (
        Endpoint.objects.filter(
            pk=endpoint_id,
            server__visibility=Server.Visibility.PUBLISHED,
        )
        .select_related("server")
        .first()
    )
    if endpoint is None:
        return None
    return _endpoint_dto(endpoint)


def list_published_endpoints() -> tuple[EndpointInfo, ...]:
    """Вернуть все endpoint опубликованных серверов в стабильном порядке по pk."""
    return tuple(
        _endpoint_dto(endpoint)
        for endpoint in Endpoint.objects.filter(
            server__visibility=Server.Visibility.PUBLISHED
        )
        .select_related("server")
        .order_by("pk")
    )


def published_server_ids() -> tuple[int, ...]:
    """Вернуть pk опубликованных серверов в порядке возрастания."""
    return tuple(
        Server.objects.filter(visibility=Server.Visibility.PUBLISHED)
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def get_server(server_id: int) -> ServerSummary:
    """Вернуть компактный публичный DTO опубликованного сервера."""
    server = _get_published_server(server_id)

    minecraft_version = server.minecraft_version.strip() or None

    loaders = list(
        Modpack.objects.filter(server_id=server.pk)
        .values_list("loader", flat=True)
        .distinct()
        .order_by("loader")[:2]
    )
    loader = loaders[0] if len(loaders) == 1 else None

    last_wipe = (
        WipeEvent.objects.filter(
            server_id=server.pk,
            status=WipeEvent.Status.OCCURRED,
        )
        .order_by("-occurred_at", "-pk")
        .values_list("occurred_at", flat=True)
        .first()
    )
    website_url = (
        ServerLink.objects.filter(
            server_id=server.pk,
            link_type=ServerLink.LinkType.WEBSITE,
            is_official=True,
        )
        .order_by("pk")
        .values_list("url", flat=True)
        .first()
    )

    return ServerSummary(
        id=server.pk,
        slug=server.slug,
        name=server.name,
        edition=server.edition,
        minecraft_version=minecraft_version,
        loader=loader,
        # monitoring.StatusReader ещё не реализован: неизвестно, а не {}.
        status_display_fields=None,
        last_wipe=last_wipe,
        website_url=website_url,
    )


def _summary_for_server(
    server: Server,
    *,
    loaders: set[str],
    last_wipe: datetime | None,
    website_url: str | None,
) -> ServerSummary:
    minecraft_version = server.minecraft_version.strip() or None
    loader = next(iter(loaders)) if len(loaders) == 1 else None
    return ServerSummary(
        id=server.pk,
        slug=server.slug,
        name=server.name,
        edition=server.edition,
        minecraft_version=minecraft_version,
        loader=loader,
        status_display_fields=None,
        last_wipe=last_wipe,
        website_url=website_url,
    )


def _validate_positive_int(value: object, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError({field: "Ожидается положительное целое число."})
    if maximum is not None and value > maximum:
        raise ValidationError({field: f"Допустимо не более {maximum}."})
    return value


def list_servers(
    filters: ServerFilters | None = None,
    page: int = 1,
    *,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> Paged[ServerSummary]:
    """Вернуть стабильную страницу опубликованных серверов по фильтрам."""
    if filters is None:
        filters = ServerFilters()
    if not isinstance(filters, ServerFilters):
        raise ValidationError({"filters": "Ожидается ServerFilters."})
    page = _validate_positive_int(page, "page")
    page_size = _validate_positive_int(page_size, "page_size", maximum=MAX_PAGE_SIZE)

    queryset = Server.objects.filter(visibility=Server.Visibility.PUBLISHED)
    if filters.edition is not None:
        queryset = queryset.filter(edition=filters.edition)
    if filters.minecraft_version is not None:
        queryset = queryset.annotate(_public_mc_version=Trim("minecraft_version")).filter(
            _public_mc_version=filters.minecraft_version
        )
    if filters.loader is not None:
        queryset = queryset.filter(
            Exists(Modpack.objects.filter(server=OuterRef("pk"), loader__iexact=filters.loader))
        )
    if filters.mod is not None:
        queryset = queryset.filter(
            Exists(
                ServerMod.objects.filter(
                    server=OuterRef("pk"),
                    mod__canonical_name__contains=filters.mod,
                )
            )
        )

    total = queryset.count()
    total_pages = (total + page_size - 1) // page_size if total else 0
    offset = (page - 1) * page_size
    servers = list(queryset.order_by("name", "pk")[offset : offset + page_size])
    server_ids = [server.pk for server in servers]

    loaders: dict[int, set[str]] = {server_id: set() for server_id in server_ids}
    if server_ids:
        for server_id, loader in (
            Modpack.objects.filter(server_id__in=server_ids)
            .values_list("server_id", "loader")
            .distinct()
        ):
            loaders[server_id].add(loader)

    wipes: dict[int, datetime] = {}
    if server_ids:
        for server_id, occurred_at in (
            WipeEvent.objects.filter(
                server_id__in=server_ids,
                status=WipeEvent.Status.OCCURRED,
            )
            .order_by("server_id", "-occurred_at", "-pk")
            .values_list("server_id", "occurred_at")
        ):
            wipes.setdefault(server_id, occurred_at)

    websites: dict[int, str] = {}
    if server_ids:
        for server_id, url in (
            ServerLink.objects.filter(
                server_id__in=server_ids,
                link_type=ServerLink.LinkType.WEBSITE,
                is_official=True,
            )
            .order_by("server_id", "pk")
            .values_list("server_id", "url")
        ):
            websites.setdefault(server_id, url)

    items = tuple(
        _summary_for_server(
            server,
            loaders=loaders[server.pk],
            last_wipe=wipes.get(server.pk),
            website_url=websites.get(server.pk),
        )
        for server in servers
    )
    return Paged(
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        total_pages=total_pages,
        has_previous=page > 1 and total_pages > 0,
        has_next=page < total_pages,
    )


def _wipe_info(wipe: WipeEvent) -> WipeInfo:
    return WipeInfo(
        id=wipe.pk,
        status=wipe.status,
        status_label=wipe.get_status_display(),
        wipe_type=wipe.wipe_type.strip() or None if wipe.wipe_type else None,
        occurred_at=wipe.occurred_at,
        announced_for=wipe.announced_for,
        source_ref=wipe.source_ref.strip() or None if wipe.source_ref else None,
        note=wipe.note.strip() or None,
    )


def get_server_mods_snapshot(server_id: int) -> tuple[ModInfo, ...]:
    """Внутренний снимок для сравнения; публичная выдача отдельно проверяет видимость."""
    return tuple(
        ModInfo(
            id=server_mod.pk,
            canonical_name=server_mod.mod.canonical_name,
            mod_version=server_mod.mod_version,
            modpack_id=server_mod.modpack_id,
            modpack_name=server_mod.modpack.name if server_mod.modpack is not None else None,
        )
        for server_mod in ServerMod.objects.filter(server_id=server_id)
        .select_related("mod", "modpack")
        .order_by("mod__canonical_name", "pk")
    )


def get_server_last_wipe_date(server_id: int) -> str | None:
    """Дата последнего прошедшего вайпа (ISO, день) или None.

    Внутренний снимок для сравнения в модерации; публичная выдача отдельно
    проверяет видимость. Согласован с ``normalize_date`` гранулярностью дня.
    """
    occurred_at = (
        WipeEvent.objects.filter(
            server_id=server_id,
            status=WipeEvent.Status.OCCURRED,
        )
        .order_by("-occurred_at", "-pk")
        .values_list("occurred_at", flat=True)
        .first()
    )
    return occurred_at.date().isoformat() if occurred_at is not None else None


def get_server_next_wipe_date(server_id: int) -> str | None:
    """Дата ближайшего объявленного вайпа (ISO, день) или None."""
    announced_for = (
        WipeEvent.objects.filter(
            server_id=server_id,
            status=WipeEvent.Status.ANNOUNCED,
        )
        .order_by("announced_for", "pk")
        .values_list("announced_for", flat=True)
        .first()
    )
    return announced_for.date().isoformat() if announced_for is not None else None


def get_server_feature_value(server_id: int, key: str) -> str | None:
    """Значение игровой особенности по ключу или None.

    Внутренний снимок для сравнения в модерации; публичная выдача отдельно
    проверяет видимость. Ключ нормализуется как ``normalize_feature_key``.
    """
    try:
        normalized = normalize_feature_key(key)
    except ValidationError:
        return None
    return (
        GameFeature.objects.filter(server_id=server_id, key=normalized)
        .values_list("value", flat=True)
        .first()
    )


def get_server_detail(
    slug: str,
    *,
    monitoring_reader: Callable[[int], MonitoringInfo | None] | None = None,
) -> ServerDetail:
    """Вернуть публичную карточку опубликованного сервера по slug.

    ``monitoring_reader`` — необязательный read-only адаптер к
    ``monitoring.StatusReader.v1``; без него блок мониторинга имеет значение
    ``None`` («нет данных»).
    """
    if not isinstance(slug, str) or not slug.strip():
        raise ValidationError({"slug": "Ожидается непустой slug."})
    server = Server.objects.filter(
        slug=slug.strip(),
        visibility=Server.Visibility.PUBLISHED,
    ).first()
    if server is None:
        raise NotFound("Сервер не найден.")
    modpacks = tuple(
        ModpackInfo(
            id=modpack.pk,
            name=modpack.name,
            loader=modpack.loader,
            loader_version=modpack.loader_version,
            version=modpack.version,
            download_url=_safe_external_url(modpack.download_url),
        )
        for modpack in Modpack.objects.filter(server_id=server.pk).order_by("name", "pk")
    )
    mods = get_server_mods_snapshot(server.pk)
    media_items: list[MediaInfo] = []
    for asset in MediaAsset.objects.filter(server_id=server.pk).order_by("sort_order", "pk"):
        url = _safe_external_url(asset.file_or_external_url)
        if url is None:
            continue
        media_items.append(
            MediaInfo(
                id=asset.pk,
                media_type=asset.media_type,
                media_type_label=asset.get_media_type_display(),
                url=url,
                attribution=asset.attribution.strip() or None if asset.attribution else None,
            )
        )
    link_items: list[LinkInfo] = []
    for link in ServerLink.objects.filter(server_id=server.pk).order_by("link_type", "pk"):
        url = _safe_external_url(link.url)
        if url is None:
            continue
        link_items.append(
            LinkInfo(
                id=link.pk,
                link_type=link.link_type,
                link_type_label=link.get_link_type_display(),
                url=url,
                is_official=link.is_official,
            )
        )
    features = tuple(
        FeatureInfo(id=feature.pk, key=feature.key, value=feature.value)
        for feature in GameFeature.objects.filter(server_id=server.pk).order_by("key", "pk")
    )
    wipes = tuple(
        _wipe_info(wipe)
        for wipe in WipeEvent.objects.filter(server_id=server.pk).order_by(
            F("occurred_at").desc(nulls_last=True),
            F("announced_for").desc(nulls_last=True),
            "pk",
        )
    )
    occurred_wipes = [wipe for wipe in wipes if wipe.status == WipeEvent.Status.OCCURRED]
    announced_wipes = [wipe for wipe in wipes if wipe.status == WipeEvent.Status.ANNOUNCED]
    last_wipe = occurred_wipes[0] if occurred_wipes else None
    next_wipe = (
        min(announced_wipes, key=lambda wipe: (wipe.announced_for, wipe.id))
        if announced_wipes
        else None
    )
    monitoring = monitoring_reader(server.pk) if monitoring_reader is not None else None
    return ServerDetail(
        id=server.pk,
        slug=server.slug,
        name=server.name,
        edition=server.edition,
        minecraft_version=server.minecraft_version.strip() or None,
        description=server.description.strip() or None,
        logo_url=_safe_logo_url(server.logo),
        endpoint=_endpoint_info(server),
        modpacks=modpacks,
        mods=mods,
        media=tuple(media_items),
        links=tuple(link_items),
        features=features,
        wipes=wipes,
        last_wipe=last_wipe,
        next_wipe=next_wipe,
        monitoring=monitoring,
    )


def get_endpoint(server_id: int) -> EndpointInfo:
    """Вернуть основной (или первый по pk) адрес опубликованного сервера."""
    server = _get_published_server(server_id)
    endpoint = _endpoint_info(server)
    if endpoint is None:
        raise NotFound("У сервера не указан адрес.")
    return endpoint


def get_public_version(server_id: int) -> int:
    """Вернуть публичную версию опубликованного сервера для optimistic locking."""
    return _get_published_server(server_id).version


class ServerReader:
    """Пространство имён контракта ``catalog.ServerReader.v1``."""

    version = CONTRACT_VERSION
    get_server = staticmethod(get_server)
    get_server_detail = staticmethod(get_server_detail)
    list_servers = staticmethod(list_servers)
    get_endpoint = staticmethod(get_endpoint)
    get_public_version = staticmethod(get_public_version)
    get_published_endpoint = staticmethod(get_published_endpoint)
    list_published_endpoints = staticmethod(list_published_endpoints)
    published_server_ids = staticmethod(published_server_ids)
