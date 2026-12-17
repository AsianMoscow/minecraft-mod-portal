"""Извлечение типизированных фактов из HTML без изменения каталога."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin

from apps.crawler.ssrf import UnsafeUrlError, normalize_url

EXTRACTOR_VERSION = "crawler-extract-v1"
MAX_EVIDENCE_LENGTH = 500
MAX_LINK_EVIDENCE_LENGTH = 300
MAX_SOURCE_LINKS = 100

_WIPE_RE = re.compile(
    r"(?iu)(?:вайп\w*|wipe\w*|обнул[её]н\w*|сброс\w*\s+(?:прогресса|мира|сервера))"
)
_ANNOUNCED_MARKERS = (
    "анонс",
    "запланир",
    "состоится",
    "ожидается",
    "намечен",
    "пройдёт",
    "пройдет",
    "будет",
)
_OCCURRED_MARKERS = (
    "прошёл",
    "прошел",
    "состоялся",
    "состоялась",
    "состоялось",
    "случился",
    "случилась",
    "случилось",
    "проведён",
    "проведен",
    "проведена",
    "был",
    "была",
    "было",
    "были",
)
_RELATIVE_DAYS = {"сегодня": 0, "вчера": -1, "завтра": 1}
_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}
_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DOTTED_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)")
_RU_DATE_RE = re.compile(
    r"(?iu)(?<!\d)(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|"
    r"сентября|октября|ноября|декабря)\s+(\d{4})(?!\d)"
)
_RELATIVE_RE = re.compile(r"(?iu)(?<!\w)(сегодня|вчера|завтра)(?!\w)")

_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "dd",
        "div",
        "dl",
        "dt",
        "figcaption",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "li",
        "main",
        "nav",
        "p",
        "section",
        "td",
        "th",
        "tr",
    }
)
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_IGNORED_TAGS = frozenset({"script", "style", "template", "noscript"})
_MODS_HEADING_RE = re.compile(
    r"(?iu)^\s*(?:список\s+модов|моды(?:\s+сервера)?|установленные\s+моды|"
    r"состав\s+сборки|mods?)\s*:?\s*$"
)
_MODPACK_HEADING_RE = re.compile(
    r"(?iu)^\s*(?:сборка(?:\s+модов)?|модпак|modpack)\s*:?\s*(.*)$"
)
_GAMEPLAY_HEADING_RE = re.compile(
    r"(?iu)^\s*(?:особенности(?:\s+сервера)?|геймплей|gameplay|features?)\s*:?\s*$"
)
_NEGATIVE_MOD_MARKERS = (
    "предлаг",
    "планир",
    "новост",
    "не входит",
    "будет добавлен",
    "возможно",
    "обсужда",
)
_MOD_ALIASES = {
    "jei": "just enough items",
    "just enough items": "just enough items",
    "rei": "roughly enough items",
    "roughly enough items": "roughly enough items",
    "fabric-api": "fabric api",
    "fabric api": "fabric api",
}
_TRAILING_VERSION_RE = re.compile(r"\s+v?\d+(?:\.\d+)+(?:[-+~][0-9A-Za-z.-]+)?\s*$")
_LOADER_ALIASES = {
    "fabric": "fabric",
    "fabric loader": "fabric",
    "forge": "forge",
    "minecraft forge": "forge",
    "neoforge": "neoforge",
    "neo forge": "neoforge",
    "quilt": "quilt",
    "paper": "paper",
    "purpur": "purpur",
    "spigot": "spigot",
    "bukkit": "bukkit",
}


@dataclass(frozen=True, slots=True)
class DiscoveredFact:
    server_id: int
    field_key: str
    value: str
    source_url: str
    fetched_at: datetime
    extractor_version: str
    evidence: str
    confidence: float | None
    fingerprint: str


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str]
    children: list[_Node | str]


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node(tag="#root", attrs={}, children=[])
        self._stack: list[_Node] = [self.root]
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _IGNORED_TAGS:
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        node = _Node(
            tag=tag,
            attrs={name.lower(): (value or "") for name, value in attrs},
            children=[],
        )
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        tag = tag.lower()
        if tag not in _VOID_TAGS and tag not in _IGNORED_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _IGNORED_TAGS:
            if self._ignored_depth:
                self._ignored_depth -= 1
            return
        if self._ignored_depth:
            return
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth and data:
            self._stack[-1].children.append(data)


def _normalize_text(parts: list[str]) -> str:
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def _node_text(node: _Node) -> str:
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        else:
            parts.append(_node_text(child))
    return _normalize_text(parts)


def _iter_nodes(node: _Node):
    for child in node.children:
        if isinstance(child, _Node):
            yield child
            yield from _iter_nodes(child)


def _parse_iso_date(value: str) -> date | None:
    value = value.strip()[:10]
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _iter_dates(text: str, published_at: datetime | None) -> tuple[date, ...]:
    found: list[date] = []
    seen: set[date] = set()

    def add(value: date | None) -> None:
        if value is not None and value not in seen:
            seen.add(value)
            found.append(value)

    for match in _ISO_DATE_RE.finditer(text):
        try:
            add(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            continue
    for match in _DOTTED_DATE_RE.finditer(text):
        try:
            add(date(int(match.group(3)), int(match.group(2)), int(match.group(1))))
        except ValueError:
            continue
    for match in _RU_DATE_RE.finditer(text):
        try:
            add(date(int(match.group(3)), _MONTHS[match.group(2).lower()], int(match.group(1))))
        except (KeyError, ValueError):
            continue
    if published_at is not None:
        for match in _RELATIVE_RE.finditer(text):
            offset = _RELATIVE_DAYS[match.group(1).lower()]
            add((published_at + timedelta(days=offset)).date())
    return tuple(found)


def _time_dates(node: _Node) -> tuple[date, ...]:
    dates: list[date] = []
    seen: set[date] = set()
    for child in _iter_nodes(node):
        if child.tag != "time":
            continue
        parsed = _parse_iso_date(child.attrs.get("datetime", ""))
        if parsed is not None and parsed not in seen:
            seen.add(parsed)
            dates.append(parsed)
    return tuple(dates)


def _excerpt(text: str, match: re.Match[str], limit: int) -> str:
    start = max(0, match.start() - limit // 3)
    end = min(len(text), match.end() + limit)
    excerpt = text[start:end].strip()
    if start > 0:
        excerpt = "…" + excerpt
    if end < len(text):
        excerpt = excerpt + "…"
    return excerpt[:limit]


def _classify_wipe(text: str, event_date: date, published_at: datetime | None) -> str | None:
    lowered = text.lower()
    announced = any(marker in lowered for marker in _ANNOUNCED_MARKERS)
    occurred = any(marker in lowered for marker in _OCCURRED_MARKERS)
    if announced and occurred:
        if published_at is None:
            return None
        published_date = published_at.date()
        if event_date > published_date:
            return "wipe.next"
        if event_date < published_date:
            return "wipe.last"
        return None
    if announced:
        return "wipe.next"
    if occurred:
        return "wipe.last"
    if published_at is None:
        return None
    published_date = published_at.date()
    if event_date > published_date:
        return "wipe.next"
    if event_date < published_date:
        return "wipe.last"
    return None


def compute_fingerprint(
    *,
    server_id: int,
    field_key: str,
    value: object,
    source_url: str,
) -> str:
    payload = json.dumps(
        {
            "server_id": server_id,
            "field_key": field_key,
            "value": value,
            "source_url": source_url,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def make_fact(
    *,
    server_id: int,
    field_key: str,
    value: str,
    source_url: str,
    fetched_at: datetime,
    evidence: str,
    extractor_version: str = EXTRACTOR_VERSION,
    confidence: float | None = None,
) -> DiscoveredFact:
    if not isinstance(server_id, int) or server_id <= 0:
        raise ValueError("server_id должен быть положительным целым.")
    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at должен содержать часовой пояс.")
    normalized_source = normalize_url(source_url)
    normalized_value = value
    fingerprint = compute_fingerprint(
        server_id=server_id,
        field_key=field_key,
        value=normalized_value,
        source_url=normalized_source,
    )
    return DiscoveredFact(
        server_id=server_id,
        field_key=field_key,
        value=normalized_value,
        source_url=normalized_source,
        fetched_at=fetched_at.astimezone(UTC),
        extractor_version=extractor_version,
        evidence=evidence[:MAX_EVIDENCE_LENGTH],
        confidence=confidence,
        fingerprint=fingerprint,
    )


def extract_wipe_facts(
    html: str,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    published_at: datetime | None = None,
    extractor_version: str = EXTRACTOR_VERSION,
) -> tuple[DiscoveredFact, ...]:
    """Извлекает даты вайпов, различая анонс и состоявшееся событие."""

    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at должен содержать часовой пояс.")
    if published_at is not None and published_at.tzinfo is None:
        raise ValueError("published_at должен содержать часовой пояс.")
    if not isinstance(server_id, int) or server_id <= 0:
        raise ValueError("server_id должен быть положительным целым.")
    normalized_source = normalize_url(source_url)

    builder = _TreeBuilder()
    builder.feed(html or "")
    builder.close()

    facts: dict[str, DiscoveredFact] = {}
    for node in _iter_nodes(builder.root):
        if node.tag not in _BLOCK_TAGS:
            continue
        text = _node_text(node)
        match = _WIPE_RE.search(text)
        if match is None:
            continue
        time_dates = _time_dates(node)
        dates = time_dates if time_dates else _iter_dates(text, published_at)
        if len(dates) != 1:
            continue
        event_date = dates[0]
        field_key = _classify_wipe(text, event_date, published_at)
        if field_key is None:
            continue
        confidence = 0.9 if time_dates else 0.7
        try:
            fact = make_fact(
                server_id=server_id,
                field_key=field_key,
                value=event_date.isoformat(),
                source_url=normalized_source,
                fetched_at=fetched_at,
                evidence=_excerpt(text, match, MAX_EVIDENCE_LENGTH),
                extractor_version=extractor_version,
                confidence=confidence,
            )
        except UnsafeUrlError:
            raise
        facts.setdefault(fact.fingerprint, fact)
    return tuple(facts.values())


def extract_source_link_facts(
    html: str,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    extractor_version: str = EXTRACTOR_VERSION,
    max_links: int = MAX_SOURCE_LINKS,
) -> tuple[DiscoveredFact, ...]:
    """Извлекает безопасные http(s)-ссылки страницы как отдельные факты."""

    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at должен содержать часовой пояс.")
    if max_links <= 0:
        raise ValueError("max_links должен быть положительным.")
    if not isinstance(server_id, int) or server_id <= 0:
        raise ValueError("server_id должен быть положительным целым.")
    normalized_source = normalize_url(source_url)

    builder = _TreeBuilder()
    builder.feed(html or "")
    builder.close()

    facts: dict[str, DiscoveredFact] = {}
    for node in _iter_nodes(builder.root):
        if node.tag != "a" or len(facts) >= max_links:
            continue
        href = node.attrs.get("href", "").strip()
        if not href:
            continue
        absolute = urljoin(normalized_source, href)
        try:
            normalized_url = normalize_url(absolute)
        except UnsafeUrlError:
            continue
        if normalized_url == normalized_source:
            continue
        anchor_text = _node_text(node)[:MAX_LINK_EVIDENCE_LENGTH] or normalized_url
        fact = make_fact(
            server_id=server_id,
            field_key="source.link",
            value=normalized_url,
            source_url=normalized_source,
            fetched_at=fetched_at,
            evidence=anchor_text,
            extractor_version=extractor_version,
            confidence=0.8,
        )
        facts.setdefault(fact.fingerprint, fact)
    return tuple(facts.values())


def _has_control_chars(value: str) -> bool:
    return any(unicodedata.category(char).startswith("C") for char in value)


def _normalize_mod_name(value: str) -> str | None:
    normalized = unicodedata.normalize("NFKC", value).casefold().strip()
    normalized = " ".join(normalized.split())
    if not normalized or len(normalized) > 150 or _has_control_chars(normalized):
        return None
    return _MOD_ALIASES.get(normalized, normalized)


def _normalize_loader(value: str) -> str | None:
    normalized = " ".join(value.split()).casefold()
    return _LOADER_ALIASES.get(normalized)


def _normalize_gameplay_key(value: str) -> str | None:
    key = " ".join(value.split()).casefold()
    if not key or len(key) > 64 or _has_control_chars(key):
        return None
    return key


def _is_negative_statement(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _NEGATIVE_MOD_MARKERS)


def _heading_text(node: _Node) -> str:
    for child in node.children:
        if isinstance(child, _Node) and child.tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            return _node_text(child)
    return ""


def _definition_pairs(section: _Node) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for node in _iter_nodes(section):
        if node.tag == "dl":
            children = [child for child in node.children if isinstance(child, _Node)]
            for index, child in enumerate(children[:-1]):
                if child.tag != "dt":
                    continue
                following = children[index + 1]
                if following.tag == "dd":
                    pairs.append((_node_text(child), _node_text(following)))
        if node.tag in {"p", "li", "td"}:
            text = _node_text(node)
            if ":" in text:
                key, value = text.split(":", 1)
                key = key.strip()
                value = value.strip()
                if key and value:
                    pairs.append((key, value))
    return pairs


def _section_nodes(html: str) -> list[_Node]:
    builder = _TreeBuilder()
    builder.feed(html or "")
    builder.close()
    return list(_iter_nodes(builder.root))


def extract_modpack_facts(
    html: str,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    extractor_version: str = EXTRACTOR_VERSION,
) -> tuple[DiscoveredFact, ...]:
    """Извлекает название и загрузчик только из явного раздела сборки."""

    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at должен содержать часовой пояс.")
    if not isinstance(server_id, int) or server_id <= 0:
        raise ValueError("server_id должен быть положительным целым.")
    normalized_source = normalize_url(source_url)

    facts: dict[str, DiscoveredFact] = {}
    for node in _section_nodes(html):
        if node.tag not in _BLOCK_TAGS:
            continue
        heading = _heading_text(node)
        match = _MODPACK_HEADING_RE.match(heading)
        if match is None:
            continue
        if any(word in heading.lower() for word in ("план", "новост", "предлаг")):
            continue
        candidates: list[tuple[str, str]] = []
        remainder = match.group(1).strip()
        if remainder and not _is_negative_statement(remainder):
            candidates.append(("название", remainder))
        for key, value in _definition_pairs(node):
            candidates.append((key, value))
        for raw_key, raw_value in candidates:
            key = " ".join(raw_key.split()).casefold().strip(" :")
            value = " ".join(raw_value.split()).strip()
            if not value or _is_negative_statement(value):
                continue
            if key in {"название", "название сборки", "сборка", "модпак", "name"}:
                field_key = "modpack.name"
                if len(value) > 150 or _has_control_chars(value):
                    continue
            elif key in {"загрузчик", "loader"}:
                loader = _normalize_loader(value)
                if loader is None:
                    continue
                field_key = "modpack.loader"
                value = loader
            else:
                continue
            fact = make_fact(
                server_id=server_id,
                field_key=field_key,
                value=value,
                source_url=normalized_source,
                fetched_at=fetched_at,
                evidence=f"{raw_key.strip()}: {raw_value.strip()}"[:MAX_EVIDENCE_LENGTH],
                extractor_version=extractor_version,
                confidence=0.85,
            )
            facts.setdefault(fact.fingerprint, fact)
    return tuple(facts.values())


def extract_mod_facts(
    html: str,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    extractor_version: str = EXTRACTOR_VERSION,
) -> tuple[DiscoveredFact, ...]:
    """Извлекает список установленных модов из явного раздела, не из новостей."""

    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at должен содержать часовой пояс.")
    if not isinstance(server_id, int) or server_id <= 0:
        raise ValueError("server_id должен быть положительным целым.")
    normalized_source = normalize_url(source_url)

    facts: dict[str, DiscoveredFact] = {}
    for node in _section_nodes(html):
        if node.tag not in _BLOCK_TAGS:
            continue
        heading = _heading_text(node)
        if not _MODS_HEADING_RE.match(heading):
            continue
        for item in _iter_nodes(node):
            if item.tag != "li":
                continue
            if any(isinstance(child, _Node) and child.tag == "li" for child in item.children):
                continue
            item_text = _node_text(item)
            if not item_text or _is_negative_statement(item_text):
                continue
            raw_name = item.attrs.get("data-mod", "").strip()
            if not raw_name:
                candidate = re.sub(r"^\s*\d+[.)]\s*", "", item_text)
                candidate = re.split(r"\s+(?:—|–|-|\|)\s+", candidate, maxsplit=1)[0]
                candidate = re.sub(r"\s*\([^)]*\)\s*$", "", candidate)
                candidate = _TRAILING_VERSION_RE.sub("", candidate)
                raw_name = candidate.strip()
            normalized_name = _normalize_mod_name(raw_name)
            if normalized_name is None:
                continue
            fact = make_fact(
                server_id=server_id,
                field_key="mods.list",
                value=normalized_name,
                source_url=normalized_source,
                fetched_at=fetched_at,
                evidence=item_text[:MAX_EVIDENCE_LENGTH],
                extractor_version=extractor_version,
                confidence=0.85,
            )
            facts.setdefault(fact.fingerprint, fact)
    return tuple(facts.values())


def extract_gameplay_facts(
    html: str,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    extractor_version: str = EXTRACTOR_VERSION,
) -> tuple[DiscoveredFact, ...]:
    """Извлекает пары ключ/значение игровых особенностей из явного раздела."""

    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at должен содержать часовой пояс.")
    if not isinstance(server_id, int) or server_id <= 0:
        raise ValueError("server_id должен быть положительным целым.")
    normalized_source = normalize_url(source_url)

    facts: dict[str, DiscoveredFact] = {}
    for node in _section_nodes(html):
        if node.tag not in _BLOCK_TAGS:
            continue
        heading = _heading_text(node)
        if not _GAMEPLAY_HEADING_RE.match(heading):
            continue
        for raw_key, raw_value in _definition_pairs(node):
            if _is_negative_statement(raw_value):
                continue
            key = _normalize_gameplay_key(raw_key)
            value = " ".join(raw_value.split()).strip()
            if key is None or not value or len(value) > 500 or _has_control_chars(value):
                continue
            fact = make_fact(
                server_id=server_id,
                field_key=f"gameplay.{key}",
                value=value,
                source_url=normalized_source,
                fetched_at=fetched_at,
                evidence=f"{raw_key.strip()}: {raw_value.strip()}"[:MAX_EVIDENCE_LENGTH],
                extractor_version=extractor_version,
                confidence=0.85,
            )
            facts.setdefault(fact.fingerprint, fact)
    return tuple(facts.values())


def extract_discovered_facts(
    html: str,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    published_at: datetime | None = None,
    extractor_version: str = EXTRACTOR_VERSION,
    max_links: int = MAX_SOURCE_LINKS,
) -> tuple[DiscoveredFact, ...]:
    facts: dict[str, DiscoveredFact] = {}
    for extractor in (
        lambda: extract_wipe_facts(
            html,
            server_id=server_id,
            source_url=source_url,
            fetched_at=fetched_at,
            published_at=published_at,
            extractor_version=extractor_version,
        ),
        lambda: extract_modpack_facts(
            html,
            server_id=server_id,
            source_url=source_url,
            fetched_at=fetched_at,
            extractor_version=extractor_version,
        ),
        lambda: extract_mod_facts(
            html,
            server_id=server_id,
            source_url=source_url,
            fetched_at=fetched_at,
            extractor_version=extractor_version,
        ),
        lambda: extract_gameplay_facts(
            html,
            server_id=server_id,
            source_url=source_url,
            fetched_at=fetched_at,
            extractor_version=extractor_version,
        ),
    ):
        for fact in extractor():
            facts.setdefault(fact.fingerprint, fact)
    for fact in extract_source_link_facts(
        html,
        server_id=server_id,
        source_url=source_url,
        fetched_at=fetched_at,
        extractor_version=extractor_version,
        max_links=max_links,
    ):
        facts.setdefault(fact.fingerprint, fact)
    return tuple(facts.values())
