"""Проверка сетевых адресов мониторинга до подключения."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from socket import getaddrinfo


class NetworkSafetyError(Exception):
    """Недопустимый сетевой адрес или ошибка DNS."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def resolve_public_address(
    host: str,
    port: int,
    *,
    resolver: Callable[..., object] | None = None,
    sock_type: int = socket.SOCK_STREAM,
) -> str:
    """Разрешить host и вернуть IP, убедившись, что все адреса публичные."""
    if not host or not 1 <= port <= 65535:
        raise NetworkSafetyError("network_error")
    try:
        infos = (resolver or getaddrinfo)(host, port, type=sock_type)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise NetworkSafetyError("dns_error", "Не удалось разрешить hostname.") from exc
    addresses: list[str] = []
    for info in infos or ():
        try:
            address = info[4][0]
        except (IndexError, TypeError) as exc:
            raise NetworkSafetyError("dns_error") from exc
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise NetworkSafetyError("dns_error", "DNS не вернул адресов.")
    parsed = []
    for raw in addresses:
        try:
            parsed.append(ipaddress.ip_address(raw))
        except ValueError as exc:
            raise NetworkSafetyError("network_error", "Некорректный IP-адрес.") from exc
    if any(not _is_public(ip) for ip in parsed):
        raise NetworkSafetyError("network_error", "Недопустимый непубличный адрес.")
    return str(parsed[0])


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and (
        ip.ipv4_mapped is not None or ip.scope_id or ip.is_site_local
    ):
        return False
    return ip.is_global and not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )
