import socket

import pytest

from apps.crawler.ssrf import (
    UnsafeUrlError,
    normalize_url,
    validate_redirect,
    validate_url,
)


def fake_resolver(*addresses):
    calls = []
    pending = list(addresses)

    def resolver(host, port, **kwargs):
        calls.append((host, port, kwargs))
        result = pending.pop(0) if len(pending) > 1 else pending[0]
        infos = []
        for address in result:
            family = socket.AF_INET6 if ":" in address else socket.AF_INET
            infos.append((family, socket.SOCK_STREAM, 6, "", (address, port)))
        return infos

    resolver.calls = calls
    return resolver


def test_public_url_accepted_and_normalized():
    resolver = fake_resolver(("93.184.216.34",))
    target = validate_url("HTTPS://Example.COM:443/news?x=1#frag", resolver=resolver)

    assert target.url == "https://example.com/news?x=1"
    assert target.scheme == "https"
    assert target.host == "example.com"
    assert target.port == 443
    assert target.addresses == ("93.184.216.34",)
    assert resolver.calls == [("example.com", 443, {"type": socket.SOCK_STREAM})]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://LOCALHOST./",
        "http://api.localhost/",
        "http://127.0.0.1/",
        "http://10.0.0.5/",
        "http://172.16.0.1/",
        "http://192.168.1.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://[::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://224.0.0.1/",
        "http://100.64.0.1/",
        "http://2130706433/",
        "http://127.1/",
        "http://intranet/",
        "ftp://example.com/",
        "file:///etc/passwd",
        "http://user:pass@example.com/",
        "http://example.com:22/",
        "http://example.com:8080/",
        "http://example.com\\@127.0.0.1/",
    ],
)
def test_dangerous_urls_rejected_without_network(url, monkeypatch):
    def fail_network(*args, **kwargs):
        raise AssertionError("валидатор не должен обращаться к сети для литералов")

    monkeypatch.setattr(socket, "getaddrinfo", fail_network)
    with pytest.raises(UnsafeUrlError):
        validate_url(url)


def test_hostname_resolving_to_loopback_is_rejected():
    resolver = fake_resolver(("127.0.0.1",))
    with pytest.raises(UnsafeUrlError) as exc:
        validate_url("https://rebind.example.com/", resolver=resolver)
    assert exc.value.code == "loopback_blocked"


def test_any_private_address_in_dns_answer_rejects_host():
    resolver = fake_resolver(("93.184.216.34", "10.1.2.3"))
    with pytest.raises(UnsafeUrlError) as exc:
        validate_url("https://mixed.example.com/", resolver=resolver)
    assert exc.value.code == "non_public_ip"


def test_dns_failure_rejected():
    def resolver(*args, **kwargs):
        raise socket.gaierror("no dns")

    with pytest.raises(UnsafeUrlError) as exc:
        validate_url("https://missing.example.com/", resolver=resolver)
    assert exc.value.code == "dns_error"


def test_redirect_to_private_address_is_rejected():
    resolver = fake_resolver(("93.184.216.34",), ("127.0.0.1",))
    validate_url("https://example.com/start", resolver=resolver)
    with pytest.raises(UnsafeUrlError) as exc:
        validate_redirect(
            "https://example.com/start",
            "http://127.0.0.1/admin",
            resolver=resolver,
        )
    assert exc.value.code == "loopback_blocked"


def test_relative_redirect_is_resolved_and_revalidated():
    resolver = fake_resolver(("93.184.216.34",), ("93.184.216.34",))
    target = validate_redirect(
        "https://example.com/news/",
        "/about?x=1",
        resolver=resolver,
    )
    assert target.url == "https://example.com/about?x=1"
    assert len(resolver.calls) == 1


def test_dns_rebinding_sequence_is_rejected_on_second_lookup():
    resolver = fake_resolver(("93.184.216.34",), ("127.0.0.1",))
    first = validate_url("https://example.com/", resolver=resolver)
    assert first.addresses == ("93.184.216.34",)
    with pytest.raises(UnsafeUrlError) as exc:
        validate_url("https://example.com/", resolver=resolver)
    assert exc.value.code == "loopback_blocked"
    assert len(resolver.calls) == 2


def test_redirect_location_with_credentials_rejected():
    resolver = fake_resolver(("93.184.216.34",))
    with pytest.raises(UnsafeUrlError) as exc:
        validate_redirect(
            "https://example.com/",
            "https://user:pass@example.com/",
            resolver=resolver,
        )
    assert exc.value.code == "credentials_not_allowed"


def test_normalize_url_strips_default_port_and_fragment():
    assert normalize_url("HTTPS://Example.COM:443#top") == "https://example.com/"
    assert normalize_url("http://Example.COM/news") == "http://example.com/news"
