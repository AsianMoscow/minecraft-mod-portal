import socket

import pytest


@pytest.fixture
def public_dns(monkeypatch):
    def resolve(host, port, *, type):
        return [(socket.AF_INET, type, 0, "", ("93.184.216.34", port))]

    monkeypatch.setattr("apps.monitoring.network.getaddrinfo", resolve)
