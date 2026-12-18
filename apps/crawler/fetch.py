"""Безопасный HTTP-адаптер для обхода источников.

Адаптер не доверяет сети: каждый URL и каждый redirect проверяются
SSRF-валидатором, подключение идёт только к проверенному IP, тела ответов
ограничены, а robots.txt, задержки между запросами и квоты страниц/байт
учитываются до выполнения запроса. Транспорт и часы внедряются, поэтому
тесты работают без реальных сетевых запросов.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from apps.crawler.ssrf import (
    UnsafeUrlError,
    ValidatedUrl,
    validate_redirect,
    validate_url,
)

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_BODY_BYTES = 1_000_000
DEFAULT_MAX_TOTAL_BYTES = 5_000_000
DEFAULT_MAX_PAGES = 20
DEFAULT_MIN_INTERVAL_SECONDS = 1.0
DEFAULT_MAX_REDIRECTS = 3
DEFAULT_USER_AGENT = "MinecraftModPortal/0.1"
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class FetchError(Exception):
    """Управляемая ошибка безопасного получения страницы."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ):
        self.code = code
        self.status = status
        self.retry_after = retry_after
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class FetchResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


@dataclass(frozen=True, slots=True)
class FetchResult:
    url: str
    status: int
    body: bytes
    content_type: str
    bytes_count: int


@dataclass(frozen=True, slots=True)
class RobotsRules:
    rules: tuple[tuple[bool, str], ...] = ()
    crawl_delay: float | None = None

    def allows(self, path: str) -> bool:
        target = path or "/"
        best_allow = True
        best_length = -1
        for allow, prefix in self.rules:
            if not prefix:
                continue
            if target.startswith(prefix):
                length = len(prefix)
                if length > best_length:
                    best_length = length
                    best_allow = allow
                elif length == best_length and allow:
                    best_allow = True
        return best_allow


def parse_robots_txt(text: str, *, user_agent: str = DEFAULT_USER_AGENT) -> RobotsRules:
    """Разбирает robots.txt и выбирает правила самого конкретного агента."""

    agent_token = user_agent.split("/", 1)[0].strip().lower()
    groups: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    in_agent_lines = False

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if current is None or not in_agent_lines:
                current = {"agents": [], "rules": [], "crawl_delay": None}
                groups.append(current)
            agents = current["agents"]
            assert isinstance(agents, list)
            agents.append(value.lower())
            in_agent_lines = True
            continue
        if current is None:
            continue
        in_agent_lines = False
        if key in {"allow", "disallow"}:
            rules = current["rules"]
            assert isinstance(rules, list)
            # Пустой Disallow означает отсутствие запрета.
            if value:
                rules.append((key == "allow", value))
        elif key == "crawl-delay":
            try:
                delay = float(value)
            except ValueError:
                continue
            if delay >= 0:
                current["crawl_delay"] = delay

    specific = [
        g
        for g in groups
        if any(a == agent_token or agent_token.startswith(a) and a != "*" for a in g["agents"])
    ]
    wildcard = [g for g in groups if "*" in g["agents"]]
    selected = specific or wildcard
    rules: list[tuple[bool, str]] = []
    delays: list[float] = []
    for group in selected:
        group_rules = group["rules"]
        assert isinstance(group_rules, list)
        rules.extend(group_rules)
        delay = group["crawl_delay"]
        if isinstance(delay, float):
            delays.append(delay)
    return RobotsRules(rules=tuple(rules), crawl_delay=max(delays) if delays else None)


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Возвращает задержку из Retry-After (секунды или HTTP-дата)."""

    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(int(value))
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return max(0.0, (parsed - current).total_seconds())


class _PinnedConnection(http.client.HTTPConnection):
    """HTTP(S)-соединение строго к проверенному IP с исходным Host/SNI."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        address: str,
        timeout: float,
        use_tls: bool,
    ):
        super().__init__(host, port, timeout=timeout)
        self._address = address
        self._use_tls = use_tls

    def connect(self) -> None:
        sock = socket.create_connection((self._address, self.port), self.timeout)
        if self._use_tls:
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=self.host)
        self.sock = sock


def default_transport(
    validated: ValidatedUrl,
    *,
    timeout: float,
    max_body_bytes: int,
    user_agent: str,
    **_: object,
) -> FetchResponse:
    """Выполняет GET к проверенному IP, не разрешая DNS повторно."""

    address = validated.addresses[0]
    connection = _PinnedConnection(
        validated.host,
        validated.port,
        address=address,
        timeout=timeout,
        use_tls=validated.scheme == "https",
    )
    parts = urlsplit(validated.url)
    target = parts.path or "/"
    if parts.query:
        target = f"{target}?{parts.query}"
    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.1",
        "Connection": "close",
    }
    try:
        connection.request("GET", target, headers=headers)
        response = connection.getresponse()
        header_map = {key.lower(): value for key, value in response.getheaders()}
        declared = header_map.get("content-length")
        if declared is not None:
            try:
                if int(declared) > max_body_bytes:
                    raise FetchError(
                        "response_too_large",
                        "Ответ превышает допустимый размер.",
                        status=response.status,
                    )
            except ValueError:
                pass
        body = response.read(max_body_bytes + 1)
        if len(body) > max_body_bytes:
            raise FetchError(
                "response_too_large",
                "Ответ превышает допустимый размер.",
                status=response.status,
            )
        return FetchResponse(status=response.status, headers=header_map, body=body)
    except FetchError:
        raise
    except TimeoutError as exc:
        raise FetchError("timeout", "Превышен тайм-аут запроса.") from exc
    except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
        raise FetchError("network_error", "Сетевая ошибка при запросе.") from exc
    finally:
        connection.close()


@dataclass
class SafeFetcher:
    """Контролируемый загрузчик страниц с квотами и robots.txt."""

    transport: Callable[..., FetchResponse] = default_transport
    resolver: Callable[..., object] = socket.getaddrinfo
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES
    max_pages: int = DEFAULT_MAX_PAGES
    max_redirects: int = DEFAULT_MAX_REDIRECTS
    min_interval: float = DEFAULT_MIN_INTERVAL_SECONDS
    user_agent: str = DEFAULT_USER_AGENT
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    pages_fetched: int = 0
    total_bytes: int = 0
    _robots: dict[str, RobotsRules] = field(default_factory=dict)
    _last_request: dict[str, float] = field(default_factory=dict)

    def _validate(self, url: str) -> ValidatedUrl:
        try:
            return validate_url(url, resolver=self.resolver)
        except UnsafeUrlError as exc:
            raise FetchError(exc.code, str(exc)) from exc

    def _request(self, validated: ValidatedUrl, *, count_page: bool) -> FetchResponse:
        if count_page and self.pages_fetched >= self.max_pages:
            raise FetchError("page_quota_exceeded", "Исчерпана квота страниц.")
        origin = f"{validated.scheme}://{validated.host}:{validated.port}"
        last = self._last_request.get(origin)
        current = self.clock()
        if last is not None:
            wait = self.min_interval - (current - last)
            delay = self._robots.get(origin)
            crawl_delay = delay.crawl_delay if delay is not None else None
            if crawl_delay is not None:
                wait = max(wait, crawl_delay - (current - last))
            if wait > 0:
                self.sleep(wait)
                current = self.clock()
        self._last_request[origin] = current
        try:
            response = self.transport(
                validated,
                timeout=self.timeout,
                max_body_bytes=self.max_body_bytes,
                user_agent=self.user_agent,
            )
        except FetchError:
            raise
        except TimeoutError as exc:
            raise FetchError("timeout", "Превышен тайм-аут запроса.") from exc
        except OSError as exc:
            raise FetchError("network_error", "Сетевая ошибка при запросе.") from exc
        if not isinstance(response, FetchResponse):
            raise FetchError("invalid_transport_response", "Транспорт вернул некорректный ответ.")
        body = response.body if isinstance(response.body, bytes) else b""
        if len(body) > self.max_body_bytes:
            raise FetchError(
                "response_too_large",
                "Ответ превышает допустимый размер.",
                status=response.status,
            )
        if self.total_bytes + len(body) > self.max_total_bytes:
            raise FetchError(
                "byte_quota_exceeded",
                "Исчерпана квота байт.",
                status=response.status,
            )
        return response

    def _robots_rules(self, validated: ValidatedUrl) -> RobotsRules:
        origin = f"{validated.scheme}://{validated.host}:{validated.port}"
        if origin in self._robots:
            return self._robots[origin]
        robots_url = f"{origin}/robots.txt"
        validated_robots = self._validate(robots_url)
        response = self._request(validated_robots, count_page=False)
        self.total_bytes += len(response.body)
        if response.status == 429:
            raise FetchError(
                "rate_limited",
                "Источник ограничил частоту запросов.",
                status=429,
                retry_after=parse_retry_after(
                    _header(response.headers, "retry-after"), now=self.now()
                ),
            )
        if response.status in {401, 403}:
            rules = RobotsRules(rules=((False, "/"),))
        elif 200 <= response.status < 300:
            text = response.body.decode("utf-8", errors="replace")
            rules = parse_robots_txt(text, user_agent=self.user_agent)
        elif response.status == 404 or response.status == 410:
            rules = RobotsRules()
        else:
            raise FetchError(
                "robots_unavailable",
                "Не удалось получить robots.txt.",
                status=response.status,
            )
        self._robots[origin] = rules
        return rules

    def fetch(self, url: str, *, obey_robots: bool = True) -> FetchResult:
        """Загружает страницу, следуя только безопасным redirect."""

        current_url = self._validate(url).url
        redirects = 0
        while True:
            validated = self._validate(current_url)
            if obey_robots:
                rules = self._robots_rules(validated)
                parts = urlsplit(validated.url)
                target = parts.path or "/"
                if parts.query:
                    target = f"{target}?{parts.query}"
                if not rules.allows(target):
                    raise FetchError("robots_disallowed", "Путь запрещён robots.txt.")
            response = self._request(validated, count_page=True)
            headers = response.headers
            if response.status in REDIRECT_STATUSES:
                location = _header(headers, "location")
                if not location:
                    raise FetchError(
                        "http_error",
                        "redirect без Location.",
                        status=response.status,
                    )
                redirects += 1
                if redirects > self.max_redirects:
                    raise FetchError("redirect_limit", "Превышен лимит redirect.")
                try:
                    target = validate_redirect(
                        validated.url, location, resolver=self.resolver
                    )
                except UnsafeUrlError as exc:
                    raise FetchError(exc.code, str(exc)) from exc
                current_url = target.url
                continue
            if response.status == 429:
                raise FetchError(
                    "rate_limited",
                    "Источник ограничил частоту запросов.",
                    status=429,
                    retry_after=parse_retry_after(
                        _header(headers, "retry-after"), now=self.now()
                    ),
                )
            if response.status < 200 or response.status >= 300:
                raise FetchError(
                    "http_error",
                    f"Источник вернул HTTP {response.status}.",
                    status=response.status,
                )
            body = response.body
            self.pages_fetched += 1
            self.total_bytes += len(body)
            return FetchResult(
                url=validated.url,
                status=response.status,
                body=body,
                content_type=_header(headers, "content-type") or "",
                bytes_count=len(body),
            )


def _header(headers: Mapping[str, str], name: str) -> str | None:
    lower = name.lower()
    for key, value in headers.items():
        if key.lower() == lower:
            return str(value)
    return None
