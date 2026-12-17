"""Адаптер Bedrock UDP ping для ``monitoring``.

Сетевой сокет передаётся параметром ``socket_factory``, поэтому unit-тесты
работают без реальной сети. UDP не даёт гарантии доставки: отсутствие ответа
трактуется как ошибка таймаута, а не как нулевой онлайн.
"""

from __future__ import annotations

import secrets
import socket
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from apps.monitoring.java import StatusSnapshot
from apps.monitoring.models import StatusSample
from apps.monitoring.network import NetworkSafetyError, resolve_public_address

UNCONNECTED_PING_ID = 0x01
UNCONNECTED_PONG_ID = 0x1C
RAKNET_MAGIC = bytes.fromhex("00ffff00fefefefefdfdfdfd12345678")
MAX_PONG_SIZE = 4096
MIN_PONG_SIZE = 1 + 8 + 8 + len(RAKNET_MAGIC) + 2
MIN_STATUS_FIELDS = 6


class BedrockProtocolError(ValueError):
    """Некорректный Bedrock pong-пакет."""


@dataclass(frozen=True, slots=True)
class BedrockPong:
    ping_time: int
    server_guid: int
    motd: str
    protocol_version: int
    version: str
    players_online: int
    players_max: int


SocketFactory = Callable[..., socket.socket]


def build_unconnected_ping(ping_time: int, client_guid: int) -> bytes:
    if not 0 <= ping_time <= 0x7FFFFFFFFFFFFFFF:
        raise ValueError("Некорректное время ping.")
    if not 0 <= client_guid <= 0x7FFFFFFFFFFFFFFF:
        raise ValueError("Некорректный GUID клиента.")
    return (
        bytes([UNCONNECTED_PING_ID])
        + struct.pack(">q", ping_time)
        + RAKNET_MAGIC
        + struct.pack(">q", client_guid)
    )


def parse_unconnected_pong(
    packet: bytes, *, expected_ping_time: int | None = None
) -> BedrockPong:
    if len(packet) < MIN_PONG_SIZE or len(packet) > MAX_PONG_SIZE:
        raise BedrockProtocolError("Недопустимая длина pong-пакета.")
    if packet[0] != UNCONNECTED_PONG_ID:
        raise BedrockProtocolError("Неожидаемый идентификатор пакета.")
    ping_time, server_guid = struct.unpack(">qq", packet[1:17])
    if packet[17 : 17 + len(RAKNET_MAGIC)] != RAKNET_MAGIC:
        raise BedrockProtocolError("Некорректная RakNet magic.")
    offset = 17 + len(RAKNET_MAGIC)
    (string_length,) = struct.unpack(">H", packet[offset : offset + 2])
    offset += 2
    if offset + string_length != len(packet):
        raise BedrockProtocolError("Некорректная длина строки статуса.")
    if expected_ping_time is not None and ping_time != expected_ping_time:
        raise BedrockProtocolError("Pong относится к другому ping.")
    try:
        status = packet[offset:].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise BedrockProtocolError("Некорректный UTF-8 в pong.") from exc
    fields = status.split(";")
    if len(fields) < MIN_STATUS_FIELDS or not fields[0]:
        raise BedrockProtocolError("Некорректный формат строки статуса.")
    if fields[0] != "MCPE":
        raise BedrockProtocolError("Ответ не от Bedrock-сервера.")
    try:
        protocol_version = int(fields[2])
        players_online = int(fields[4])
        players_max = int(fields[5])
    except ValueError as exc:
        raise BedrockProtocolError("Некорректные числовые поля статуса.") from exc
    if protocol_version < 0 or players_online < 0 or players_max < 0:
        raise BedrockProtocolError("Отрицательное значение в статусе.")
    if players_online > players_max:
        raise BedrockProtocolError("players_online больше players_max.")
    return BedrockPong(
        ping_time=ping_time,
        server_guid=server_guid,
        motd=fields[1],
        protocol_version=protocol_version,
        version=fields[3],
        players_online=players_online,
        players_max=players_max,
    )


def _snapshot(
    server_id: int,
    availability: str,
    *,
    checked_at: datetime,
    players_online: int | None = None,
    players_max: int | None = None,
    latency_ms: int | None = None,
    error_code: str | None = None,
) -> StatusSnapshot:
    return StatusSnapshot(
        server_id=server_id,
        checked_at=checked_at,
        availability=availability,
        players_online=players_online,
        players_max=players_max,
        latency_ms=latency_ms,
        error_code=error_code,
    )


def ping_bedrock(
    server_id: int,
    host: str,
    port: int,
    *,
    timeout: float = 3.0,
    socket_factory: SocketFactory = socket.socket,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = timezone.now,
) -> StatusSnapshot:
    """Проверить Bedrock-сервер через RakNet unconnected ping."""
    if timeout <= 0:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code="timeout",
        )
    checked_at = now()
    ping_time = int(checked_at.timestamp() * 1000)
    client_guid = secrets.randbits(63)
    try:
        request = build_unconnected_ping(ping_time, client_guid)
    except ValueError:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=checked_at,
            error_code="malformed_response",
        )

    started = clock()
    sock: socket.socket | None = None
    try:
        send_host = host
        if socket_factory is socket.socket:
            send_host = resolve_public_address(host, port, sock_type=socket.SOCK_DGRAM)
        sock = socket_factory(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        sock.sendto(request, (send_host, port))
        packet, _address = sock.recvfrom(MAX_PONG_SIZE)
        elapsed_ms = max(0, round((clock() - started) * 1000))
        pong = parse_unconnected_pong(packet, expected_ping_time=ping_time)
        return _snapshot(
            server_id,
            StatusSample.Availability.ONLINE,
            checked_at=checked_at,
            players_online=pong.players_online,
            players_max=pong.players_max,
            latency_ms=elapsed_ms,
        )
    except TimeoutError:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=checked_at,
            error_code="timeout",
        )
    except ConnectionError:
        return _snapshot(
            server_id,
            StatusSample.Availability.OFFLINE,
            checked_at=checked_at,
            error_code="connection_refused",
        )
    except socket.gaierror:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=checked_at,
            error_code="dns_error",
        )
    except NetworkSafetyError as exc:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=checked_at,
            error_code=exc.code,
        )
    except BedrockProtocolError:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=checked_at,
            error_code="malformed_response",
        )
    except OSError:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=checked_at,
            error_code="network_error",
        )
    finally:
        if sock is not None:
            sock.close()
