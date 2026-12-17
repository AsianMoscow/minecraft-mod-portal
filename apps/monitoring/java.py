"""Адаптер Java status ping для ``monitoring``.

Сетевые вызовы изолированы: DNS-резолвер и TCP-connector передаются
параметрами, поэтому unit-тесты работают без реальной сети.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from apps.monitoring.models import StatusSample
from apps.monitoring.network import NetworkSafetyError, resolve_public_address

PROTOCOL_VERSION = 47
NEXT_STATE_STATUS = 1
MAX_PACKET_SIZE = 4 * 1024 * 1024
MAX_VARINT_BYTES = 5


class ProtocolError(ValueError):
    """Некорректный пакет Minecraft status."""


class SrvResolutionError(LookupError):
    """Не удалось получить SRV-запись."""


@dataclass(frozen=True, slots=True)
class StatusSnapshot:
    """Публичный DTO мониторинга одного сервера на момент проверки."""

    server_id: int
    checked_at: datetime
    availability: str
    players_online: int | None = None
    players_max: int | None = None
    latency_ms: int | None = None
    error_code: str | None = None


SrvResult = tuple[str, int] | None
SrvLookup = Callable[[str, float], SrvResult]
Connector = Callable[..., socket.socket]


def encode_varint(value: int) -> bytes:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("varint ожидает целое число.")
    if value < 0:
        value &= 0xFFFFFFFF
    result = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            result.append(byte | 0x80)
        else:
            result.append(byte)
            return bytes(result)


def decode_varint(data: bytes, offset: int = 0) -> tuple[int, int]:
    """Прочитать varint из bytes, вернуть (значение, новый offset)."""
    value = 0
    for index in range(MAX_VARINT_BYTES):
        if offset >= len(data):
            raise ProtocolError("Усечённый varint.")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << (7 * index)
        if not byte & 0x80:
            return value, offset
    raise ProtocolError("varint длиннее 5 байт.")


def _encode_string(value: str) -> bytes:
    encoded = value.encode("utf-8")
    return encode_varint(len(encoded)) + encoded


def build_handshake(host: str, port: int) -> bytes:
    if not host or not (1 <= port <= 65535):
        raise ValueError("Некорректный адрес сервера.")
    body = (
        encode_varint(0x00)
        + encode_varint(PROTOCOL_VERSION)
        + _encode_string(host)
        + struct.pack(">H", port)
        + encode_varint(NEXT_STATE_STATUS)
    )
    return encode_varint(len(body)) + body


def build_status_request() -> bytes:
    return b"\x01\x00"


def _read_exact(sock: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(size - len(chunks))
        if not chunk:
            raise ConnectionError("Соединение закрыто до получения ответа.")
        chunks.extend(chunk)
    return bytes(chunks)


def _read_varint_from_socket(sock: socket.socket) -> int:
    value = 0
    for index in range(MAX_VARINT_BYTES):
        chunk = _read_exact(sock, 1)
        byte = chunk[0]
        value |= (byte & 0x7F) << (7 * index)
        if not byte & 0x80:
            return value
    raise ProtocolError("varint длиннее 5 байт.")


def _read_packet(sock: socket.socket) -> bytes:
    length = _read_varint_from_socket(sock)
    if length <= 0 or length > MAX_PACKET_SIZE:
        raise ProtocolError("Недопустимая длина пакета.")
    return _read_exact(sock, length)


def decode_status_packet(packet: bytes) -> dict[str, object]:
    packet_id, offset = decode_varint(packet, 0)
    if packet_id != 0x00:
        raise ProtocolError("Неожидаемый идентификатор пакета.")
    string_length, offset = decode_varint(packet, offset)
    if (
        string_length < 0
        or string_length > MAX_PACKET_SIZE
        or offset + string_length != len(packet)
    ):
        raise ProtocolError("Некорректная длина JSON.")
    try:
        payload = json.loads(packet[offset : offset + string_length].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("Некорректный JSON-ответ.") from exc
    if not isinstance(payload, dict):
        raise ProtocolError("Ответ status должен быть JSON-объектом.")
    return payload


def parse_status_payload(payload: dict[str, object]) -> tuple[int | None, int | None]:
    players = payload.get("players")
    if players is None:
        return None, None
    if not isinstance(players, dict):
        raise ProtocolError("Поле players должно быть объектом.")
    online = players.get("online")
    maximum = players.get("max")
    for name, value in (("online", online), ("max", maximum)):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise ProtocolError(f"Некорректное значение players.{name}.")
    if online is not None and maximum is not None and online > maximum:
        raise ProtocolError("players.online больше players.max.")
    return online, maximum


def _encode_dns_name(host: str) -> bytes:
    if not host or len(host) > 253:
        raise SrvResolutionError("Некорректное имя для SRV.")
    try:
        ascii_host = host.rstrip(".").encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise SrvResolutionError("Некорректное имя для SRV.") from exc
    result = bytearray()
    for label in ascii_host.split("."):
        if not label or len(label) > 63:
            raise SrvResolutionError("Некорректное имя для SRV.")
        encoded = label.encode("ascii")
        result.append(len(encoded))
        result.extend(encoded)
    result.append(0)
    return bytes(result)


def _decode_dns_name(data: bytes, offset: int, *, depth: int = 0) -> tuple[str, int]:
    if depth > 16:
        raise SrvResolutionError("Слишком глубокая компрессия DNS-имени.")
    labels: list[str] = []
    next_offset: int | None = None
    while True:
        if offset >= len(data):
            raise SrvResolutionError("Усечённое DNS-имя.")
        length = data[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data):
                raise SrvResolutionError("Усечённый указатель DNS-имени.")
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            if next_offset is None:
                next_offset = offset + 2
            suffix, _ = _decode_dns_name(data, pointer, depth=depth + 1)
            if suffix:
                labels.append(suffix)
            break
        if length & 0xC0:
            raise SrvResolutionError("Некорректная метка DNS-имени.")
        offset += 1
        if length == 0:
            break
        if offset + length > len(data):
            raise SrvResolutionError("Усечённая метка DNS-имени.")
        try:
            labels.append(data[offset : offset + length].decode("ascii"))
        except UnicodeDecodeError as exc:
            raise SrvResolutionError("Некорректная метка DNS-имени.") from exc
        offset += length
    return ".".join(labels), next_offset if next_offset is not None else offset


def parse_srv_response(data: bytes, transaction_id: int) -> SrvResult:
    if len(data) < 12:
        raise SrvResolutionError("Усечённый DNS-ответ.")
    response_id, flags, _questions, answers, _authority, _additional = struct.unpack(
        ">HHHHHH", data[:12]
    )
    if response_id != transaction_id or not flags & 0x8000:
        raise SrvResolutionError("Неожиданный DNS-ответ.")
    rcode = flags & 0x0F
    if rcode == 3:
        return None
    if rcode != 0:
        raise SrvResolutionError(f"DNS вернул ошибку {rcode}.")
    offset = 12
    question_count = struct.unpack(">H", data[4:6])[0]
    for _ in range(question_count):
        _, offset = _decode_dns_name(data, offset)
        if offset + 4 > len(data):
            raise SrvResolutionError("Усечённый вопрос DNS.")
        offset += 4
    candidates: list[tuple[int, int, int, str, int]] = []
    for _ in range(answers):
        _, offset = _decode_dns_name(data, offset)
        if offset + 10 > len(data):
            raise SrvResolutionError("Усечённый ответ DNS.")
        record_type, record_class, ttl, rdlength = struct.unpack(
            ">HHIH", data[offset : offset + 10]
        )
        offset += 10
        if offset + rdlength > len(data):
            raise SrvResolutionError("Усечённые данные DNS-записи.")
        record_end = offset + rdlength
        if record_type == 33 and record_class == 1:
            if rdlength < 7:
                raise SrvResolutionError("Некорректная SRV-запись.")
            priority, weight, port = struct.unpack(">HHH", data[offset : offset + 6])
            target, _ = _decode_dns_name(data, offset + 6)
            if target and 1 <= port <= 65535:
                candidates.append((priority, -weight, -ttl, target, port))
        offset = record_end
    if not candidates:
        return None
    _, _, _, target, port = min(candidates, key=lambda item: item[:4])
    return target, port


def _nameservers() -> list[str]:
    servers: list[str] = []
    try:
        with open("/etc/resolv.conf", encoding="ascii", errors="ignore") as config:
            for line in config:
                stripped = line.strip()
                if not stripped.startswith("nameserver "):
                    continue
                value = stripped.split()[1]
                if value not in servers:
                    servers.append(value)
    except OSError:
        return []
    return servers


def lookup_srv(host: str, timeout: float = 2.0) -> SrvResult:
    """Найти ``_minecraft._tcp.<host>`` SRV через системный DNS.

    Возвращает ``None``, если записи нет (клиент использует исходный адрес).
    """
    if not host or not host.strip():
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return None
    query_name = f"_minecraft._tcp.{host.rstrip('.')}"
    if len(query_name) > 253:
        raise SrvResolutionError("Слишком длинное имя SRV.")
    transaction_id = 0x4D43
    question = _encode_dns_name(query_name) + struct.pack(">HH", 33, 1)
    packet = struct.pack(">HHHHHH", transaction_id, 0x0100, 1, 0, 0, 0) + question
    server_list = _nameservers()
    if not server_list:
        raise SrvResolutionError("DNS-серверы не настроены.")
    last_error: OSError | None = None
    for server in server_list:
        family = socket.AF_INET6 if ":" in server else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_DGRAM)
        try:
            sock.settimeout(timeout)
            sock.sendto(packet, (server, 53))
            data, _ = sock.recvfrom(4096)
        except OSError as exc:
            last_error = exc
            continue
        finally:
            sock.close()
        return parse_srv_response(data, transaction_id)
    raise SrvResolutionError("DNS-сервер недоступен.") from last_error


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


def ping_java(
    server_id: int,
    host: str,
    port: int,
    *,
    timeout: float = 3.0,
    connector: Connector = socket.create_connection,
    srv_lookup: SrvLookup = lookup_srv,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = timezone.now,
) -> StatusSnapshot:
    """Проверить Java-сервер через status ping и вернуть DTO."""
    if timeout <= 0:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code="timeout",
        )
    target_host, target_port = host, port
    try:
        srv = srv_lookup(host, timeout) if srv_lookup is not None else None
    except SrvResolutionError:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code="srv_error",
        )
    if srv is not None:
        target_host, target_port = srv

    started = clock()
    sock: socket.socket | None = None
    connect_host = target_host
    try:
        if connector is socket.create_connection:
            connect_host = resolve_public_address(target_host, target_port)
        sock = connector((connect_host, target_port), timeout=timeout)
        sock.settimeout(timeout)
        sock.sendall(build_handshake(target_host, target_port) + build_status_request())
        packet = _read_packet(sock)
        elapsed_ms = max(0, round((clock() - started) * 1000))
        payload = decode_status_packet(packet)
        players_online, players_max = parse_status_payload(payload)
        return _snapshot(
            server_id,
            StatusSample.Availability.ONLINE,
            checked_at=now(),
            players_online=players_online,
            players_max=players_max,
            latency_ms=elapsed_ms,
        )
    except TimeoutError:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code="timeout",
        )
    except ConnectionError:
        return _snapshot(
            server_id,
            StatusSample.Availability.OFFLINE,
            checked_at=now(),
            error_code="connection_refused",
        )
    except socket.gaierror:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code="dns_error",
        )
    except NetworkSafetyError as exc:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code=exc.code,
        )
    except (ProtocolError, ValueError):
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code="malformed_response",
        )
    except OSError:
        return _snapshot(
            server_id,
            StatusSample.Availability.ERROR,
            checked_at=now(),
            error_code="network_error",
        )
    finally:
        if sock is not None:
            sock.close()
