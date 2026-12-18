from datetime import UTC, datetime

import pytest

from apps.crawler.fetch import (
    FetchError,
    FetchResponse,
    SafeFetcher,
    parse_retry_after,
    parse_robots_txt,
)

PUBLIC_INFO = [(2, 1, 6, "", ("93.184.216.34", 443))]
PUBLIC_URL = "https://example.com/"


def fake_resolver(host, port, **kwargs):
    if host == "example.com":
        return PUBLIC_INFO
    if host == "other.example":
        return [(2, 1, 6, "", ("93.184.216.35", 443))]
    if host == "private.example":
        return [(2, 1, 6, "", ("10.0.0.5", 443))]
    raise OSError("unknown host")


def build_transport(routes):
    calls = []

    def transport(validated, **kwargs):
        calls.append(validated.url)
        value = routes.get(validated.url)
        if value is None:
            return FetchResponse(404, {}, b"")
        if callable(value):
            return value(validated, **kwargs)
        return value

    return transport, calls


def test_robots_disallow_blocks_page():
    routes = {
        "https://example.com/robots.txt": FetchResponse(
            200, {}, b"User-agent: *\nDisallow: /private\nAllow: /private/public\n"
        ),
    }
    transport, calls = build_transport(routes)
    fetcher = SafeFetcher(transport=transport, resolver=fake_resolver)
    with pytest.raises(FetchError) as exc:
        fetcher.fetch("https://example.com/private/page")
    assert exc.value.code == "robots_disallowed"
    assert calls == ["https://example.com/robots.txt"]
    assert fetcher.pages_fetched == 0


def test_robots_allow_specific_agent_and_allow_wins_tie():
    rules = parse_robots_txt(
        "User-agent: *\nDisallow: /\n\n"
        "User-agent: MinecraftModPortal\nDisallow: /admin\nAllow: /admin\nCrawl-delay: 2\n"
    )
    assert rules.allows("/admin")
    assert rules.allows("/news")
    assert rules.crawl_delay == 2.0


def test_robots_missing_allows_crawl():
    routes = {"https://example.com/": FetchResponse(200, {"Content-Type": "text/html"}, b"ok")}
    transport, calls = build_transport(routes)
    fetcher = SafeFetcher(transport=transport, resolver=fake_resolver)
    result = fetcher.fetch(PUBLIC_URL)
    assert result.status == 200
    assert result.body == b"ok"
    assert calls == ["https://example.com/robots.txt", PUBLIC_URL]


def test_429_retry_after_seconds_reported():
    routes = {
        "https://example.com/robots.txt": FetchResponse(404, {}, b""),
        "https://example.com/": FetchResponse(429, {"Retry-After": "120"}, b""),
    }
    transport, _ = build_transport(routes)
    fetcher = SafeFetcher(transport=transport, resolver=fake_resolver)
    with pytest.raises(FetchError) as exc:
        fetcher.fetch(PUBLIC_URL)
    assert exc.value.code == "rate_limited"
    assert exc.value.status == 429
    assert exc.value.retry_after == 120.0
    assert fetcher.pages_fetched == 0


def test_retry_after_http_date():
    now = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    assert parse_retry_after("Thu, 17 Dec 2026 10:02:30 GMT", now=now) == 150.0


def test_oversized_body_rejected_without_charging_quota():
    routes = {
        "https://example.com/robots.txt": FetchResponse(404, {}, b""),
        "https://example.com/": FetchResponse(200, {}, b"x" * 101),
    }
    transport, _ = build_transport(routes)
    fetcher = SafeFetcher(
        transport=transport,
        resolver=fake_resolver,
        max_body_bytes=100,
        max_total_bytes=100,
    )
    with pytest.raises(FetchError) as exc:
        fetcher.fetch(PUBLIC_URL)
    assert exc.value.code == "response_too_large"
    assert fetcher.pages_fetched == 0
    assert fetcher.total_bytes == 0


def test_page_quota_stops_after_limit():
    routes = {
        "https://example.com/robots.txt": FetchResponse(404, {}, b""),
        "https://example.com/a": FetchResponse(200, {}, b"a"),
        "https://example.com/b": FetchResponse(200, {}, b"b"),
    }
    transport, calls = build_transport(routes)
    fetcher = SafeFetcher(
        transport=transport,
        resolver=fake_resolver,
        max_pages=1,
        min_interval=0,
    )
    fetcher.fetch("https://example.com/a")
    with pytest.raises(FetchError) as exc:
        fetcher.fetch("https://example.com/b")
    assert exc.value.code == "page_quota_exceeded"
    assert calls == ["https://example.com/robots.txt", "https://example.com/a"]


def test_byte_quota_exceeded():
    routes = {
        "https://example.com/robots.txt": FetchResponse(404, {}, b""),
        "https://example.com/a": FetchResponse(200, {}, b"12345"),
        "https://example.com/b": FetchResponse(200, {}, b"67890"),
    }
    transport, _ = build_transport(routes)
    fetcher = SafeFetcher(
        transport=transport,
        resolver=fake_resolver,
        max_total_bytes=8,
        min_interval=0,
    )
    fetcher.fetch("https://example.com/a")
    with pytest.raises(FetchError) as exc:
        fetcher.fetch("https://example.com/b")
    assert exc.value.code == "byte_quota_exceeded"
    assert fetcher.total_bytes == 5


def test_redirect_to_private_address_rejected():
    routes = {
        "https://example.com/robots.txt": FetchResponse(404, {}, b""),
        "https://example.com/": FetchResponse(302, {"Location": "https://private.example/"}, b""),
    }
    transport, calls = build_transport(routes)
    fetcher = SafeFetcher(transport=transport, resolver=fake_resolver)
    with pytest.raises(FetchError) as exc:
        fetcher.fetch(PUBLIC_URL)
    assert exc.value.code == "non_public_ip"
    assert "https://private.example/" not in calls


def test_rate_limit_delay_between_requests_and_crawl_delay():
    routes = {
        "https://example.com/robots.txt": FetchResponse(
            200, {}, b"User-agent: *\nCrawl-delay: 3\n"
        ),
        "https://example.com/a": FetchResponse(200, {}, b"a"),
        "https://example.com/b": FetchResponse(200, {}, b"b"),
    }
    transport, _ = build_transport(routes)
    now = [0.0]
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    fetcher = SafeFetcher(
        transport=transport,
        resolver=fake_resolver,
        min_interval=1.0,
        clock=lambda: now[0],
        sleep=fake_sleep,
    )
    fetcher.fetch("https://example.com/a")
    fetcher.fetch("https://example.com/b")
    assert sleeps
    assert max(sleeps) >= 3.0


def test_timeout_and_transport_error_mapped():
    def timeout_transport(validated, **kwargs):
        raise TimeoutError("slow")

    fetcher = SafeFetcher(transport=timeout_transport, resolver=fake_resolver)
    with pytest.raises(FetchError) as exc:
        fetcher.fetch(PUBLIC_URL)
    assert exc.value.code == "timeout"


def test_result_contains_content_type_and_bytes():
    routes = {
        "https://example.com/robots.txt": FetchResponse(404, {}, b""),
        "https://example.com/": FetchResponse(
            200, {"Content-Type": "text/html; charset=utf-8"}, b"hello"
        ),
    }
    transport, _ = build_transport(routes)
    fetcher = SafeFetcher(transport=transport, resolver=fake_resolver, min_interval=0)
    result = fetcher.fetch(PUBLIC_URL)
    assert result.content_type == "text/html; charset=utf-8"
    assert result.bytes_count == 5
    assert fetcher.total_bytes == 5
