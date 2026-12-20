"""Адаптер публичных страниц loliland.ru (Nuxt payload) для веб-паука.

Извлекает только явно присутствующие на странице факты: описание, версию
Minecraft, список модов и дату вайпа из новости. Недостающие данные не
дорисовываются.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urlsplit

from apps.crawler.extract import (
    MAX_EVIDENCE_LENGTH,
    DiscoveredFact,
    make_fact,
)

LOLILAND_EXTRACTOR_VERSION = "loliland-extract-v1"
LOLILAND_HOSTS = frozenset({"loliland.ru", "www.loliland.ru"})

_NUXT_SCRIPT_RE = re.compile(
    r'<script\b[^>]*\bid=["\']__NUXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_TIME_RE = re.compile(
    r'<time\b[^>]*\bdatetime=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_REF_TAGS = frozenset(
    {
        "ShallowReactive",
        "Reactive",
        "Ref",
        "ShallowRef",
        "EmptyRef",
        "EmptyShallowRef",
        "NuxtError",
    }
)
_BLOCK_TAGS = frozenset(
    {
        "blockquote",
        "br",
        "div",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ol",
        "p",
        "tr",
        "ul",
    }
)
_SKIP_TAGS = frozenset({"script", "style", "server-properties-component"})
_MAX_DEPTH = 100


def is_loliland_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").strip().lower()
    return host in LOLILAND_HOSTS


def _decode_nuxt_data(html: str) -> dict | None:
    match = _NUXT_SCRIPT_RE.search(html)
    if match is None:
        return None
    try:
        raw = json.loads(match.group(1))
    except (TypeError, ValueError):
        return None
    if not isinstance(raw, list) or not raw:
        return None

    def resolve(value: object, seen: frozenset[int], depth: int) -> object:
        if depth > _MAX_DEPTH:
            return None
        if isinstance(value, int) and not isinstance(value, bool):
            if value < 0 or value >= len(raw):
                return value
            if value in seen:
                return None
            return resolve(raw[value], seen | {value}, depth + 1)
        if isinstance(value, list):
            if value and isinstance(value[0], str) and value[0] in _REF_TAGS:
                if value[0] in {"EmptyRef", "EmptyShallowRef"}:
                    return None
                return resolve(value[1], seen, depth + 1) if len(value) > 1 else None
            return [resolve(item, seen, depth + 1) for item in value]
        if isinstance(value, dict):
            return {
                key: resolve(item, seen, depth + 1) for key, item in value.items()
            }
        return value

    try:
        root = resolve(raw[0], frozenset(), 0)
    except RecursionError:
        return None
    return root if isinstance(root, dict) else None


def _document(root: dict, prefix: str) -> dict | None:
    data = root.get("data")
    if not isinstance(data, dict):
        return None
    for key, value in data.items():
        if isinstance(key, str) and key.startswith(prefix) and isinstance(value, dict):
            document = value.get("document")
            if isinstance(document, dict):
                return document
    return None


class _PlainTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            if self._skip_depth:
                self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def _html_to_text(fragments: list[str]) -> str:
    parser = _PlainTextParser()
    for fragment in fragments:
        parser.feed(fragment)
        parser.parts.append("\n\n")
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    paragraphs: list[str] = []
    for line in lines:
        if line:
            paragraphs.append(line)
        elif paragraphs and paragraphs[-1] != "":
            paragraphs.append("")
    while paragraphs and paragraphs[-1] == "":
        paragraphs.pop()
    return "\n".join(paragraphs).strip()


def _valid_text(value: object) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


def _content_fragments(content: object) -> list[str]:
    if not isinstance(content, list):
        return []
    fragments: list[str] = []
    for block in content:
        if isinstance(block, dict):
            html = _valid_text(block.get("html"))
            if html:
                fragments.append(html)
    return fragments


def _mod_titles(raw_mods: object) -> list[str]:
    """Собрать названия модов и вложенных аддонов без дублей."""
    names: dict[str, str] = {}

    def walk(value: object, depth: int = 0) -> None:
        if depth > 20:
            return
        if isinstance(value, dict):
            title = _valid_text(value.get("title"))
            if title:
                key = " ".join(title.split()).casefold()
                names.setdefault(key, " ".join(title.split()))
            addons = value.get("addons")
            if isinstance(addons, (list, dict)):
                walk(addons, depth + 1)
        elif isinstance(value, list):
            for item in value:
                walk(item, depth + 1)

    if isinstance(raw_mods, dict):
        # Моды приходят словарём UUID -> объект, но значение может быть и списком.
        walk(list(raw_mods.values()))
    elif isinstance(raw_mods, list):
        walk(raw_mods)
    return [names[key] for key in sorted(names)]


def _server_facts(
    document: dict,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    extractor_version: str,
) -> tuple[DiscoveredFact, ...]:
    facts: list[DiscoveredFact] = []
    title = _valid_text(document.get("title"))
    evidence_prefix = f"loliland.ru: {title}" if title else "loliland.ru"
    meta = document.get("documentMeta")
    if not isinstance(meta, dict):
        meta = {}

    def add(field_key: str, value: str, *, evidence: str, confidence: float) -> None:
        if not value:
            return
        facts.append(
            make_fact(
                server_id=server_id,
                field_key=field_key,
                value=value,
                source_url=source_url,
                fetched_at=fetched_at,
                evidence=evidence[:MAX_EVIDENCE_LENGTH],
                extractor_version=extractor_version,
                confidence=confidence,
            )
        )

    add(
        "name",
        title,
        evidence=f"{evidence_prefix}: заголовок страницы сервера",
        confidence=0.95,
    )
    game_version = _valid_text(meta.get("gameVersion"))
    add(
        "minecraft_version",
        game_version,
        evidence=f"{evidence_prefix}: documentMeta.gameVersion={game_version}",
        confidence=0.95,
    )
    description = _html_to_text(_content_fragments(document.get("content")))
    add(
        "description",
        description,
        evidence=f"{evidence_prefix}: описание из блоков content",
        confidence=0.9,
    )
    category = _valid_text(meta.get("category"))
    add(
        "gameplay.category",
        category,
        evidence=f"{evidence_prefix}: documentMeta.category={category}",
        confidence=0.9,
    )
    pvp_mode = meta.get("pvpMode")
    if isinstance(pvp_mode, bool):
        add(
            "gameplay.pvp",
            "Да" if pvp_mode else "Нет",
            evidence=f"{evidence_prefix}: documentMeta.pvpMode={str(pvp_mode).lower()}",
            confidence=0.9,
        )
    for mod_title in _mod_titles(meta.get("mods")):
        add(
            "mods.list",
            mod_title,
            evidence=f"{evidence_prefix}: мод в documentMeta.mods ({mod_title})",
            confidence=0.85,
        )
    return tuple(facts)


def _parse_when(value: str) -> datetime | None:
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _news_facts(
    html: str,
    document: dict,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    extractor_version: str,
) -> tuple[DiscoveredFact, ...]:
    title = _valid_text(document.get("title"))
    link = _valid_text(document.get("link"))
    marker = f"{title} {link}".casefold()
    if "вайп" not in marker and "wipe" not in marker:
        return ()

    occurred_at: datetime | None = None
    time_match = _TIME_RE.search(html)
    if time_match is not None:
        occurred_at = _parse_when(time_match.group(1))
    if occurred_at is None:
        raw_ms = document.get("createTime")
        if isinstance(raw_ms, (int, float)) and not isinstance(raw_ms, bool):
            try:
                occurred_at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
                    milliseconds=float(raw_ms)
                )
            except (OverflowError, ValueError):
                occurred_at = None
    if occurred_at is None:
        return ()

    wipe_date = occurred_at.date().isoformat()
    fact = make_fact(
        server_id=server_id,
        field_key="wipe.last",
        value=wipe_date,
        source_url=source_url,
        fetched_at=fetched_at,
        evidence=(
            f"loliland.ru: «{title}» — дата новости о вайпе "
            f"{occurred_at.isoformat()}"
        )[:MAX_EVIDENCE_LENGTH],
        extractor_version=extractor_version,
        confidence=0.8,
    )
    return (fact,)


def extract_loliland_facts(
    html: str,
    *,
    server_id: int,
    source_url: str,
    fetched_at: datetime,
    extractor_version: str = LOLILAND_EXTRACTOR_VERSION,
) -> tuple[DiscoveredFact, ...]:
    """Извлечь факты со страницы сервера или новости loliland.ru."""
    root = _decode_nuxt_data(html)
    if root is None:
        return ()
    server_doc = _document(root, "server-post-")
    if server_doc is not None:
        facts = _server_facts(
            server_doc,
            server_id=server_id,
            source_url=source_url,
            fetched_at=fetched_at,
            extractor_version=extractor_version,
        )
    else:
        news_doc = _document(root, "news-post-")
        if news_doc is None:
            return ()
        facts = _news_facts(
            html,
            news_doc,
            server_id=server_id,
            source_url=source_url,
            fetched_at=fetched_at,
            extractor_version=extractor_version,
        )
    deduped: dict[str, DiscoveredFact] = {}
    for fact in facts:
        deduped.setdefault(fact.fingerprint, fact)
    return tuple(deduped.values())
