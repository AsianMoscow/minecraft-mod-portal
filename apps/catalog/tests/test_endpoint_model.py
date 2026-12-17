import socket

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Endpoint, Server


def make_server(slug="test-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


def endpoint_data(server, **overrides):
    data = {
        "server": server,
        "hostname": "mc.example.com",
        "port": 25565,
        "edition": Server.Edition.JAVA,
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_create_endpoint_with_defaults():
    server = make_server()
    endpoint = Endpoint.objects.create(**endpoint_data(server))

    assert endpoint.server == server
    assert endpoint.is_primary is False
    assert endpoint.last_validated_at is None
    assert endpoint.edition == "java"
    assert str(endpoint) == "mc.example.com:25565"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("  MC.Example.COM.  ", "mc.example.com"),
        ("192.168.10.20", "192.168.10.20"),
        ("2001:0DB8:0000:0000:0000:0000:0000:0001", "2001:db8::1"),
        ("2001:db8::1", "2001:db8::1"),
    ],
)
def test_valid_hostnames_are_normalized_without_network(raw, normalized, monkeypatch):
    def fail_network(*args, **kwargs):
        raise AssertionError("сетевой запрос при сохранении недопустим")

    monkeypatch.setattr(socket, "getaddrinfo", fail_network)
    monkeypatch.setattr(socket, "gethostbyname", fail_network)
    server = make_server()
    endpoint = Endpoint(**endpoint_data(server, hostname=raw))
    endpoint.full_clean()
    endpoint.save()

    endpoint.refresh_from_db()
    assert endpoint.hostname == normalized


@pytest.mark.django_db
@pytest.mark.parametrize(
    "hostname",
    [
        "",
        "   ",
        "https://mc.example.com",
        "mc.example.com/path",
        "user@mc.example.com",
        "mc.example.com:25565",
        "[2001:db8::1]",
        "-bad.example.com",
        "bad_.example.com",
        "a" * 64 + ".example.com",
        "fe80::1%eth0",
    ],
)
def test_invalid_hostname_rejected(hostname, monkeypatch):
    def fail_network(*args, **kwargs):
        raise AssertionError("сетевой запрос при проверке недопустим")

    monkeypatch.setattr(socket, "getaddrinfo", fail_network)
    server = make_server()
    endpoint = Endpoint(**endpoint_data(server, hostname=hostname))

    with pytest.raises(ValidationError, match="hostname"):
        endpoint.full_clean()
    assert not Endpoint.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("port", [1, 25565, 65535])
def test_valid_port_boundaries_accepted(port):
    server = make_server()
    endpoint = Endpoint(**endpoint_data(server, port=port, hostname=f"p{port}.example.com"))
    endpoint.full_clean()
    endpoint.save()
    assert endpoint.port == port


@pytest.mark.django_db
@pytest.mark.parametrize("port", [0, 65536])
def test_out_of_range_ports_rejected_by_validation_and_database(port):
    server = make_server()
    endpoint = Endpoint(**endpoint_data(server, port=port))
    with pytest.raises(ValidationError, match="port"):
        endpoint.full_clean()

    with pytest.raises(IntegrityError), transaction.atomic():
        Endpoint.objects.create(**endpoint_data(server, port=port, hostname="p.example.com"))

    assert not Endpoint.objects.exists()


@pytest.mark.django_db
def test_duplicate_normalized_target_rejected_for_same_server():
    server = make_server()
    Endpoint.objects.create(**endpoint_data(server, hostname="MC.Example.COM.", port=25565))

    with pytest.raises(IntegrityError), transaction.atomic():
        Endpoint.objects.create(**endpoint_data(server, hostname="mc.example.com", port=25565))

    assert Endpoint.objects.filter(server=server).count() == 1


@pytest.mark.django_db
def test_same_target_allowed_for_different_servers_and_ports():
    first = make_server("first")
    second = make_server("second")
    Endpoint.objects.create(**endpoint_data(first, hostname="mc.example.com", port=25565))
    Endpoint.objects.create(**endpoint_data(first, hostname="mc.example.com", port=25566))
    Endpoint.objects.create(**endpoint_data(second, hostname="mc.example.com", port=25565))

    assert Endpoint.objects.count() == 3


@pytest.mark.django_db
def test_invalid_edition_rejected():
    server = make_server()
    endpoint = Endpoint(**endpoint_data(server, edition="forge"))
    with pytest.raises(ValidationError, match="edition"):
        endpoint.full_clean()

    with pytest.raises(IntegrityError), transaction.atomic():
        Endpoint.objects.create(**endpoint_data(server, edition="forge", hostname="e.example.com"))
    assert not Endpoint.objects.exists()
