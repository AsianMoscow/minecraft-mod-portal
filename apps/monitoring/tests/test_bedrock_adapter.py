import socket
import struct
from datetime import UTC, datetime

import pytest

from apps.monitoring.bedrock import (
    RAKNET_MAGIC,
    BedrockProtocolError,
    build_unconnected_ping,
    parse_unconnected_pong,
    ping_bedrock,
)
from apps.monitoring.models import StatusSample

pytestmark = pytest.mark.usefixtures("public_dns")

FIXED_NOW = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
FIXED_PING_TIME = int(FIXED_NOW.timestamp() * 1000)


def make_pong(
    *,
    ping_time=FIXED_PING_TIME,
    server_guid=123456789,
    status="MCPE;Test Server;649;1.20.80;5;20;123;Sub;Survival;0;19132;19133",
):
    encoded = status.encode("utf-8")
    return (
        bytes([0x1C])
        + struct.pack(">qq", ping_time, server_guid)
        + RAKNET_MAGIC
        + struct.pack(">H", len(encoded))
        + encoded
    )


class FakeUdpSocket:
    def __init__(self, response=b"", *, send_error=None, recv_error=None):
        self.response = response
        self.send_error = send_error
        self.recv_error = recv_error
        self.sent = []
        self.timeout = None
        self.closed = False
        self.family = None
        self.sock_type = None

    def settimeout(self, value):
        self.timeout = value

    def sendto(self, data, address):
        if self.send_error is not None:
            raise self.send_error
        self.sent.append((data, address))
        return len(data)

    def recvfrom(self, size):
        if self.recv_error is not None:
            raise self.recv_error
        return self.response[:size], ("127.0.0.1", 19132)

    def close(self):
        self.closed = True


def fixed_clock(values):
    iterator = iter(values)
    return lambda: next(iterator)


def test_packet_roundtrip_and_magic():
    packet = build_unconnected_ping(FIXED_PING_TIME, 42)
    assert packet[0] == 0x01
    assert RAKNET_MAGIC in packet
    assert struct.unpack(">q", packet[1:9])[0] == FIXED_PING_TIME
    assert struct.unpack(">q", packet[-8:])[0] == 42

    pong = parse_unconnected_pong(
        make_pong(), expected_ping_time=FIXED_PING_TIME
    )
    assert pong.motd == "Test Server"
    assert pong.players_online == 5
    assert pong.players_max == 20
    assert pong.protocol_version == 649
    assert pong.version == "1.20.80"


def test_ping_bedrock_online_parses_players_and_latency():
    sock = FakeUdpSocket(make_pong())
    calls = []

    def socket_factory(family, sock_type):
        calls.append((family, sock_type))
        return sock

    snapshot = ping_bedrock(
        42,
        "mc.example.com",
        19132,
        timeout=2.5,
        socket_factory=socket_factory,
        clock=fixed_clock([10.0, 10.032]),
        now=lambda: FIXED_NOW,
    )

    assert snapshot.server_id == 42
    assert snapshot.checked_at == FIXED_NOW
    assert snapshot.availability == StatusSample.Availability.ONLINE
    assert snapshot.players_online == 5
    assert snapshot.players_max == 20
    assert snapshot.latency_ms == 32
    assert snapshot.error_code is None
    assert calls == [(socket.AF_INET, socket.SOCK_DGRAM)]
    assert sock.closed
    assert sock.timeout == 2.5
    data, address = sock.sent[0]
    assert address == ("93.184.216.34", 19132)
    assert data[0] == 0x01
    assert data[9:25] == RAKNET_MAGIC


def test_ping_bedrock_zero_players_is_online_zero():
    sock = FakeUdpSocket(
        make_pong(status="MCPE;Empty;649;1.20.80;0;20;1;Sub;Survival;0;19132;19133")
    )
    snapshot = ping_bedrock(
        1,
        "mc.example.com",
        19132,
        socket_factory=lambda *_args: sock,
        clock=fixed_clock([1.0, 1.05]),
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ONLINE
    assert snapshot.players_online == 0
    assert snapshot.players_max == 20


def test_ping_bedrock_timeout_is_error_without_counts():
    sock = FakeUdpSocket(recv_error=TimeoutError("timed out"))
    snapshot = ping_bedrock(
        2,
        "mc.example.com",
        19132,
        socket_factory=lambda *_args: sock,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "timeout"
    assert snapshot.players_online is None
    assert snapshot.players_max is None
    assert sock.closed


def test_ping_bedrock_zero_timeout_does_not_open_socket():
    created = False

    def socket_factory(*_args):
        nonlocal created
        created = True
        return FakeUdpSocket()

    snapshot = ping_bedrock(
        3,
        "mc.example.com",
        19132,
        timeout=0,
        socket_factory=socket_factory,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "timeout"
    assert snapshot.players_online is None
    assert snapshot.players_max is None
    assert not created


def test_ping_bedrock_connection_refused_is_offline_not_zero():
    sock = FakeUdpSocket(recv_error=ConnectionRefusedError("refused"))
    snapshot = ping_bedrock(
        4,
        "mc.example.com",
        19132,
        socket_factory=lambda *_args: sock,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.OFFLINE
    assert snapshot.error_code == "connection_refused"
    assert snapshot.players_online is None
    assert snapshot.players_max is None
    assert sock.closed


def test_ping_bedrock_dns_error_is_reported():
    sock = FakeUdpSocket(send_error=socket.gaierror("unknown host"))
    snapshot = ping_bedrock(
        5,
        "bad.invalid",
        19132,
        socket_factory=lambda *_args: sock,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "dns_error"
    assert snapshot.players_online is None
    assert sock.closed


def test_ping_bedrock_network_error_is_reported():
    sock = FakeUdpSocket(send_error=OSError("network unreachable"))
    snapshot = ping_bedrock(
        6,
        "mc.example.com",
        19132,
        socket_factory=lambda *_args: sock,
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "network_error"
    assert snapshot.players_online is None
    assert sock.closed


@pytest.mark.parametrize(
    "response",
    [
        b"",
        b"\x1c" + b"\x00" * 10,
        make_pong(ping_time=FIXED_PING_TIME + 1),
        bytes([0x1c]) + struct.pack(">qq", FIXED_PING_TIME, 1) + b"X" * 16
        + struct.pack(">H", 0),
        make_pong(status="JAVA;Test;649;1.20.80;5;20"),
        make_pong(status="MCPE;Test"),
        make_pong(status="MCPE;Test;abc;1.20.80;5;20"),
        make_pong(status="MCPE;Test;649;1.20.80;5;2"),
        make_pong(status="MCPE;Test;649;1.20.80;-1;20"),
    ],
)
def test_ping_bedrock_malformed_response_is_error_not_online(response):
    sock = FakeUdpSocket(response)
    snapshot = ping_bedrock(
        7,
        "mc.example.com",
        19132,
        socket_factory=lambda *_args: sock,
        clock=fixed_clock([2.0, 2.1]),
        now=lambda: FIXED_NOW,
    )

    assert snapshot.availability == StatusSample.Availability.ERROR
    assert snapshot.error_code == "malformed_response"
    assert snapshot.players_online is None
    assert snapshot.players_max is None
    assert sock.closed


def test_parse_unconnected_pong_rejects_bad_packet():
    with pytest.raises(BedrockProtocolError):
        parse_unconnected_pong(b"\x00")
    with pytest.raises(BedrockProtocolError):
        parse_unconnected_pong(
            make_pong().replace(RAKNET_MAGIC, b"0" * len(RAKNET_MAGIC))
        )
