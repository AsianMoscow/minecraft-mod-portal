import json
import socket
import struct
from datetime import UTC, datetime

import pytest

from apps.monitoring.java import (
    ProtocolError,
    SrvResolutionError,
    build_handshake,
    build_status_request,
    decode_varint,
    encode_varint,
    parse_srv_response,
    ping_java,
)
from apps.monitoring.models import StatusSample

pytestmark = pytest.mark.usefixtures("public_dns")

FIXED_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


def make_status_packet(payload):
    encoded = json.dumps(payload).encode("utf-8")
    body = b"\x00" + encode_varint(len(encoded)) + encoded
    return encode_varint(len(body)) + body


class FakeSocket:
    def __init__(self, response=b"", *, send_error=None, recv_error=None):
        self.response = response
        self.send_error = send_error
        self.recv_error = recv_error
        self.sent = bytearray()
        self.timeout = None
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def sendall(self, data):
        if self.send_error is not None:
            raise self.send_error
        self.sent.extend(data)

    def recv(self, size):
        if self.recv_error is not None:
            raise self.recv_error
        if not self.response:
            return b""
        chunk = self.response[:size]
        self.response = self.response[size:]
        return chunk

    def close(self):
        self.closed = True


def fixed_clock(values):
    iterator = iter(values)
    return lambda: next(iterator)


def test_varint_roundtrip_and_protocol_packets():
    for value in (0, 1, 127, 128, 255, 25565, 2_000_000):
        encoded = encode_varint(value)
        decoded, offset = decode_varint(encoded)
        assert decoded == value
        assert offset == len(encoded)
    with pytest.raises(ProtocolError):
        decode_varint(b"\x80")
    handshake = build_handshake("mc.example.com", 25565)
    assert handshake[0] > 0
    assert b"mc.example.com" in handshake
    assert build_status_request() == b"\x01\x00"


def test_ping_java_online_parses_players_and_latency():
    sock = FakeSocket(
        make_status_packet(
            {"version": {"name": "1.21"}, "players": {"online": 7, "max": 20}}
        )
    )
    calls = []

    def connector(address, timeout):
        calls.append((address, timeout))
        return sock

    snapshot = ping_java(
        42,
        "mc.example.com",
        25565,
        timeout=2.5,
        connector=connector,
        srv_lookup=lambda _host, _timeout: None,
        clock=fixed_clock([10.0, 10.045]),
        now=lambda: FIXED_NOW,
    )

    assert snapshot.server_id == 42
    assert snapshot.checked_at == FIXED_NOW
    assert snapshot.availability == StatusSample.Availability.ONLINE
    assert snapshot.players_online == 7
    assert snapshot.players_max == 20
    assert snapshot.latency_ms == 45
    assert snapshot.error_code is None
    assert calls == [(("93.184.216.34", 25565), 2.5)]
    assert sock.closed
    assert sock.timeout == 2.5
    assert sock.sent == build_handshake("mc.example.com", 25565) + build_status_request()


def test_ping_java_online_without_players_keeps_unknown_counts():
    sock = FakeSocket(make_status_packet({"version": {"name": "1.21"}}))
    snapshot = ping_java(
        1,
        "mc.example.com",
        25565,
        connector=lambda *_args, **_kwargs: sock,
        srv_lookup=lambda _host, _timeout: None,
        clock=fixed_clock([1.0, 1.01]),
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ONLINE
    assert snapshot.players_online is None
    assert snapshot.players_max is None
    assert snapshot.error_code is None


def test_ping_java_connection_refused_is_offline_not_zero():
    def connector(_address, timeout):
        raise ConnectionRefusedError("refused")

    snapshot = ping_java(
        3,
        "mc.example.com",
        25565,
        connector=connector,
        srv_lookup=lambda _host, _timeout: None,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.OFFLINE
    assert snapshot.players_online is None
    assert snapshot.players_max is None
    assert snapshot.error_code == "connection_refused"


def test_ping_java_timeout_and_closed_socket_are_errors_without_counts():
    timeout_sock = FakeSocket(recv_error=TimeoutError("timeout"))
    timeout_snapshot = ping_java(
        4,
        "mc.example.com",
        25565,
        connector=lambda *_args, **_kwargs: timeout_sock,
        srv_lookup=lambda _host, _timeout: None,
        now=lambda: FIXED_NOW,
    )
    closed_snapshot = ping_java(
        5,
        "mc.example.com",
        25565,
        connector=lambda *_args, **_kwargs: FakeSocket(b""),
        srv_lookup=lambda _host, _timeout: None,
        now=lambda: FIXED_NOW,
    )

    assert timeout_snapshot.availability == StatusSample.Availability.ERROR
    assert timeout_snapshot.error_code == "timeout"
    assert timeout_snapshot.players_online is None
    assert timeout_snapshot.players_max is None
    assert closed_snapshot.availability == StatusSample.Availability.OFFLINE
    assert closed_snapshot.players_online is None
    assert closed_snapshot.players_max is None
    assert timeout_sock.closed


@pytest.mark.parametrize(
    "response",
    [
        b"\x05\x00\x03{invalid",
        b"\x02\x01\x00",
        encode_varint(3) + b"\x00\x10\x00",
        make_status_packet({"players": {"online": 5, "max": 2}}),
        make_status_packet({"players": {"online": True, "max": 10}}),
    ],
)
def test_ping_java_malformed_response_is_error_not_online(response):
    sock = FakeSocket(response)
    snapshot = ping_java(
        6,
        "mc.example.com",
        25565,
        connector=lambda *_args, **_kwargs: sock,
        srv_lookup=lambda _host, _timeout: None,
        clock=fixed_clock([2.0, 2.1]),
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "malformed_response"
    assert snapshot.players_online is None
    assert snapshot.players_max is None
    assert sock.closed


def test_ping_java_uses_srv_target_and_port():
    sock = FakeSocket(make_status_packet({"players": {"online": 0, "max": 10}}))
    addresses = []
    srv_calls = []

    def connector(address, timeout):
        addresses.append((address, timeout))
        return sock

    def srv_lookup(host, timeout):
        srv_calls.append((host, timeout))
        return "node.example.net", 25570

    snapshot = ping_java(
        7,
        "play.example.com",
        25565,
        connector=connector,
        srv_lookup=srv_lookup,
        clock=fixed_clock([1.0, 1.2]),
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ONLINE
    assert snapshot.players_online == 0
    assert snapshot.players_max == 10
    assert srv_calls == [("play.example.com", 3.0)]
    assert addresses == [(("93.184.216.34", 25570), 3.0)]
    assert b"node.example.net" in sock.sent
    assert struct.pack(">H", 25570) in sock.sent


def test_ping_java_srv_error_is_reported_without_connect():
    called = False

    def connector(*_args, **_kwargs):
        nonlocal called
        called = True
        return FakeSocket()

    def srv_lookup(_host, _timeout):
        raise SrvResolutionError("dns down")

    snapshot = ping_java(
        8,
        "play.example.com",
        25565,
        connector=connector,
        srv_lookup=srv_lookup,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "srv_error"
    assert snapshot.players_online is None
    assert not called


def test_ping_java_dns_error_is_reported():
    def connector(_address, timeout):
        raise socket.gaierror("unknown host")

    snapshot = ping_java(
        9,
        "bad.invalid",
        25565,
        connector=connector,
        srv_lookup=lambda _host, _timeout: None,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "dns_error"
    assert snapshot.players_online is None


def test_parse_srv_response_selects_best_target_and_handles_nxdomain():
    query_name = b"\x0a_minecraft\x04_tcp\x07example\x03com\x00"
    question = query_name + struct.pack(">HH", 33, 1)
    target1 = b"\x03old\x07example\x03com\x00"
    target2 = b"\x02mc\x07example\x03com\x00"
    record1 = (
        b"\xc0\x0c"
        + struct.pack(">HHIH", 33, 1, 60, 6 + len(target1))
        + struct.pack(">HHH", 10, 0, 25566)
        + target1
    )
    record2 = (
        b"\xc0\x0c"
        + struct.pack(">HHIH", 33, 1, 60, 6 + len(target2))
        + struct.pack(">HHH", 5, 0, 25570)
        + target2
    )
    header = struct.pack(">HHHHHH", 0x4D43, 0x8180, 1, 2, 0, 0)
    data = header + question + record1 + record2

    assert parse_srv_response(data, 0x4D43) == ("mc.example.com", 25570)

    nxdomain = struct.pack(">HHHHHH", 0x4D43, 0x8183, 1, 0, 0, 0) + question
    assert parse_srv_response(nxdomain, 0x4D43) is None
    with pytest.raises(SrvResolutionError):
        parse_srv_response(b"\x00", 0x4D43)
