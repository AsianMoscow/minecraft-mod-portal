"""Строгая проверка URL для внешнего обхода (SSRF-защита).

Валидатор не выполняет HTTP-запросов и не кеширует DNS-ответы: каждая
проверка заново разрешает имя через переданный resolver и возвращает
проверенные адреса, к которым должен подключаться сетевой адаптер.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import SplitResult, urljoin, urlsplit, urlunsplit

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_PORTS = {"http": 80, "https": 443}
ALLOWED_PORTS = frozenset({80, 443})
MAX_URL_LENGTH = 2048


class UnsafeUrlError(ValueError):
    """URL отклонён политикой безопасности."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class ParsedUrl:
    url: str
    scheme: str
    host: str
    port: int
    path: str
    query: str


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    url: str
    scheme: str
    host: str
    port: int
    addresses: tuple[str, ...]


def _split_and_normalize(raw_url: str) -> tuple[SplitResult, str, str, int]:
    if not isinstance(raw_url, str):
        raise UnsafeUrlError("invalid_url", "URL должен быть строкой.")
    raw_url = raw_url.strip()
    if not raw_url:
        raise UnsafeUrlError("invalid_url", "URL не может быть пустым.")
    if len(raw_url) > MAX_URL_LENGTH:
        raise UnsafeUrlError("url_too_long", "URL длиннее допустимого предела.")
    if any(ch.isspace() or ord(ch) < 0x20 for ch in raw_url) or "\\" in raw_url:
        raise UnsafeUrlError("invalid_url", "URL содержит недопустимые символы.")
    try:
        parts = urlsplit(raw_url)
    except ValueError as exc:
        raise UnsafeUrlError("invalid_url", "Некорректный URL.") from exc
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeUrlError("scheme_not_allowed", "Разрешены только http и https.")
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrlError("credentials_not_allowed", "Учётные данные в URL запрещены.")
    try:
        host = parts.hostname.lower().rstrip(".") if parts.hostname else ""
    except ValueError as exc:
        raise UnsafeUrlError("invalid_host", "Некорректное имя хоста.") from exc
    if not host:
        raise UnsafeUrlError("invalid_host", "В URL отсутствует имя хоста.")
    if host == "localhost" or host.endswith(".localhost"):
        raise UnsafeUrlError("localhost_blocked", "Локальные адреса запрещены.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or all(ch.isdigit() or ch == "." for ch in host):
            raise UnsafeUrlError("invalid_host", "Недопустимое имя хоста.") from None
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrlError("invalid_port", "Некорректный порт.") from exc
    if port is None:
        port = DEFAULT_PORTS[scheme]
    if port not in ALLOWED_PORTS:
        raise UnsafeUrlError("port_not_allowed", "Порт не входит в разрешённый список.")
    path = parts.path or "/"
    host_for_netloc = f"[{host}]" if ":" in host else host
    netloc = host_for_netloc if port == DEFAULT_PORTS[scheme] else f"{host_for_netloc}:{port}"
    normalized = urlunsplit((scheme, netloc, path, parts.query, ""))
    normalized_parts = parts._replace(
        scheme=scheme, netloc=netloc, path=path, fragment=""
    )
    return normalized_parts, normalized, host, port


def parse_url(raw_url: str) -> ParsedUrl:
    """Синтаксическая нормализация URL и проверка литеральных IP без DNS."""

    parts, normalized, host, port = _split_and_normalize(raw_url)
    _check_literal_ip(host)
    return ParsedUrl(
        url=normalized,
        scheme=parts.scheme,
        host=host,
        port=port,
        path=parts.path,
        query=parts.query,
    )


def normalize_url(raw_url: str) -> str:
    return parse_url(raw_url).url


def _check_ip_address(address: str) -> str:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError as exc:
        raise UnsafeUrlError("invalid_ip", "Некорректный IP-адрес.") from exc
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        raise UnsafeUrlError("loopback_blocked", "Loopback-адреса запрещены.")
    if ip.is_link_local:
        raise UnsafeUrlError("link_local_blocked", "Link-local адреса запрещены.")
    if ip.is_multicast:
        raise UnsafeUrlError("multicast_blocked", "Multicast-адреса запрещены.")
    if ip.is_unspecified:
        raise UnsafeUrlError("unspecified_blocked", "Unspecified-адреса запрещены.")
    if not ip.is_global:
        raise UnsafeUrlError("non_public_ip", "Допустимы только публичные IP-адреса.")
    return str(ip)


def _check_literal_ip(host: str) -> None:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return
    _check_ip_address(host)


def resolve_public_addresses(
    host: str,
    port: int,
    *,
    resolver=socket.getaddrinfo,
) -> tuple[str, ...]:
    """Разрешает хост и отклоняет ответ, если хотя бы один адрес непубличный."""

    _check_literal_ip(host)
    try:
        infos = resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise UnsafeUrlError("dns_error", "Не удалось разрешить имя хоста.") from exc
    addresses: list[str] = []
    seen: set[str] = set()
    for info in infos or ():
        try:
            address = info[4][0]
        except (IndexError, TypeError):
            continue
        normalized = _check_ip_address(str(address))
        if normalized not in seen:
            seen.add(normalized)
            addresses.append(normalized)
    if not addresses:
        raise UnsafeUrlError("dns_error", "Имя хоста не имеет IP-адресов.")
    return tuple(addresses)


def validate_url(
    raw_url: str,
    *,
    resolver=socket.getaddrinfo,
) -> ValidatedUrl:
    """Полная проверка URL: синтаксис, порт, схема и текущий DNS-ответ."""

    parsed = parse_url(raw_url)
    addresses = resolve_public_addresses(parsed.host, parsed.port, resolver=resolver)
    return ValidatedUrl(
        url=parsed.url,
        scheme=parsed.scheme,
        host=parsed.host,
        port=parsed.port,
        addresses=addresses,
    )


def validate_redirect(
    base_url: str,
    location: str,
    *,
    resolver=socket.getaddrinfo,
) -> ValidatedUrl:
    """Проверяет цель redirect заново, без доверия к исходному URL."""

    if not isinstance(location, str) or not location.strip():
        raise UnsafeUrlError("invalid_redirect", "Пустой redirect.")
    target = urljoin(base_url, location.strip())
    return validate_url(target, resolver=resolver)
