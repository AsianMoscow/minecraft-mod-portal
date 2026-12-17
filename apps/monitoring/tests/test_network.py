import socket

import pytest

from apps.monitoring.bedrock import ping_bedrock
from apps.monitoring.java import ping_java
from apps.monitoring.network import NetworkSafetyError, resolve_public_address


@pytest.mark.parametrize("ip", ["100.64.0.0", "100.127.255.255", "::ffff:8.8.8.8", "fec0::1"])
def test_mixed_target_rejected_before_transport(monkeypatch, ip):
    calls = []

    def resolve(host, port, *, type):
        calls.append((host, port, type))
        return [(2, type, 0, "", (address, port)) for address in ("93.184.216.34", ip)]

    def forbidden(*args, **kwargs):
        pytest.fail("Соединение с непроверенной целью")

    monkeypatch.setattr("apps.monitoring.network.getaddrinfo", resolve)
    java = ping_java(
        1, "play.example", 25565, connector=forbidden, srv_lookup=lambda *_: ("srv.example", 25570)
    )
    bedrock = ping_bedrock(1, "udp.example", 19132, socket_factory=forbidden)
    assert java.error_code == bedrock.error_code == "network_error"
    assert calls == [
        ("srv.example", 25570, socket.SOCK_STREAM),
        ("udp.example", 19132, socket.SOCK_DGRAM),
    ]


def test_public_address_is_allowed():
    calls = []

    def resolver(host, port, **kwargs):
        calls.append((host, port, kwargs))
        return [(2, 1, 6, "", ("93.184.216.34", port))]

    assert resolve_public_address("mc.example.com", 25565, resolver=resolver) == "93.184.216.34"
    assert calls[0][2]["type"] == 1


def test_private_loopback_and_mixed_addresses_are_rejected():
    for addr in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "192.168.1.5", "::1", "fc00::1"):
        with pytest.raises(NetworkSafetyError) as exc:
            resolve_public_address(
                "mc.example.com",
                25565,
                resolver=lambda host, port, addr=addr, **kw: [(2, 1, 6, "", (addr, port))],
            )
        assert exc.value.code == "network_error"

    with pytest.raises(NetworkSafetyError):
        resolve_public_address(
            "mc.example.com",
            25565,
            resolver=lambda host, port, **kw: [
                (2, 1, 6, "", ("93.184.216.34", port)),
                (2, 1, 6, "", ("127.0.0.1", port)),
            ],
        )


def test_empty_dns_result_is_error():
    with pytest.raises(NetworkSafetyError) as exc:
        resolve_public_address("none.example", 25565, resolver=lambda *a, **kw: [])
    assert exc.value.code == "dns_error"
