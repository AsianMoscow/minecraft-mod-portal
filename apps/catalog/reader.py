"""Публичный читающий контракт каталога ``catalog.ServerReader.v1``.

Наружу отдаются только опубликованные серверы. Скрытые, архивные и
отсутствующие записи неотличимы для читателя и дают ``NotFound``.
Необязательные поля со значением ``None`` означают «источник не сообщил /
неизвестно», а не пустой список, пустую строку, ноль или ``False``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from apps.catalog.models import Modpack, Server, ServerLink, WipeEvent

CONTRACT_VERSION = "v1"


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


def _get_published_server(server_id: int) -> Server:
    server = Server.objects.filter(
        pk=server_id,
        visibility=Server.Visibility.PUBLISHED,
    ).first()
    if server is None:
        raise NotFound("Сервер не найден.")
    return server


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


def get_endpoint(server_id: int) -> EndpointInfo:
    """Вернуть основной (или первый по pk) адрес опубликованного сервера."""
    server = _get_published_server(server_id)
    endpoint = server.endpoints.order_by("-is_primary", "pk").first()
    if endpoint is None:
        raise NotFound("У сервера не указан адрес.")
    return EndpointInfo(
        id=endpoint.pk,
        server_id=server.pk,
        hostname=endpoint.hostname,
        port=endpoint.port,
        edition=endpoint.edition,
        is_primary=endpoint.is_primary,
        last_validated_at=endpoint.last_validated_at,
    )


def get_public_version(server_id: int) -> int:
    """Вернуть публичную версию опубликованного сервера для optimistic locking."""
    return _get_published_server(server_id).version


class ServerReader:
    """Пространство имён контракта ``catalog.ServerReader.v1``."""

    version = CONTRACT_VERSION
    get_server = staticmethod(get_server)
    get_endpoint = staticmethod(get_endpoint)
    get_public_version = staticmethod(get_public_version)
