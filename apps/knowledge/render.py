"""Безопасный рендер Markdown/rich-text для статей базы знаний.

Входные данные считаются недоверенными. Markdown преобразуется в ограниченный
HTML, после чего весь результат проходит allowlist-санитайзер. Наружу
возвращается только безопасная строка HTML.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

ALLOWED_TAGS = frozenset(
    {
        "p",
        "br",
        "hr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "strong",
        "em",
        "code",
        "pre",
        "blockquote",
        "ul",
        "ol",
        "li",
        "a",
        "img",
    }
)
VOID_TAGS = frozenset({"br", "hr", "img"})
DROP_CONTENT_TAGS = frozenset(
    {
        "script",
        "style",
        "iframe",
        "object",
        "embed",
        "svg",
        "math",
        "template",
        "noscript",
        "textarea",
        "title",
        "head",
        "meta",
        "link",
        "base",
        "form",
        "input",
        "button",
        "select",
        "option",
    }
)
ALLOWED_ATTRS = {
    "a": frozenset({"href", "title"}),
    "img": frozenset({"src", "alt", "title"}),
}
ALLOWED_LINK_SCHEMES = frozenset({"http", "https", "mailto"})
ALLOWED_IMAGE_SCHEMES = frozenset({"http", "https"})

_HTML_TAG_RE = re.compile(r"<!--.*?-->|</?[A-Za-z][^>]*>", re.DOTALL)
_CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"!?\[([^\]]*)\]\(([^)\s]+)\)")


def _clean_url(value: str, *, schemes: frozenset[str], allow_anchor: bool) -> str | None:
    if not isinstance(value, str):
        return None
    raw = html.unescape(value).strip()
    if not raw:
        return None
    # Управляющие символы и пробелы внутри схемы часто используются для обхода.
    compact = "".join(ch for ch in raw if ord(ch) >= 32 and not ch.isspace())
    if not compact:
        return None
    if compact.startswith("#"):
        return raw if allow_anchor else None
    if compact.startswith("//"):
        return None
    if compact.startswith("/"):
        if "\\" in compact or ".." in compact.split("/"):
            return None
        return raw
    parts = urlsplit(compact)
    scheme = parts.scheme.lower()
    if scheme not in schemes:
        return None
    if scheme in {"http", "https"}:
        if not parts.netloc or parts.username is not None or parts.password is not None:
            return None
        if any(ch in raw for ch in ("\\", "\n", "\r", "\t")):
            return None
    if scheme == "mailto" and not parts.path:
        return None
    return raw


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.stack: list[str] = []
        self.drop_depth = 0
        self.drop_tag: str | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if self.drop_depth:
            if tag == self.drop_tag:
                self.drop_depth += 1
            return
        if tag in DROP_CONTENT_TAGS:
            self.drop_tag = tag
            self.drop_depth = 1
            return
        if tag not in ALLOWED_TAGS:
            return
        rendered_attrs = self._render_attrs(tag, attrs)
        if tag == "img" and "src" not in rendered_attrs:
            return
        if tag in VOID_TAGS:
            self.parts.append(f"<{tag}{rendered_attrs}>")
            return
        self.parts.append(f"<{tag}{rendered_attrs}>")
        self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID_TAGS and tag.lower() in ALLOWED_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.drop_depth:
            if tag == self.drop_tag:
                self.drop_depth -= 1
                if self.drop_depth == 0:
                    self.drop_tag = None
            return
        if tag not in ALLOWED_TAGS or tag in VOID_TAGS or tag not in self.stack:
            return
        while self.stack:
            open_tag = self.stack.pop()
            self.parts.append(f"</{open_tag}>")
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self.drop_depth:
            return
        self.parts.append(html.escape(data, quote=False))

    def handle_comment(self, data: str) -> None:
        return

    def close(self) -> None:
        super().close()
        while self.stack:
            self.parts.append(f"</{self.stack.pop()}>")

    def _render_attrs(self, tag: str, attrs) -> str:
        allowed = ALLOWED_ATTRS.get(tag)
        if not allowed:
            return ""
        values: dict[str, str] = {}
        for raw_name, raw_value in attrs:
            name = (raw_name or "").lower()
            if name not in allowed or name in values:
                continue
            value = "" if raw_value is None else str(raw_value)
            if name in {"href", "src"}:
                schemes = ALLOWED_LINK_SCHEMES if name == "href" else ALLOWED_IMAGE_SCHEMES
                clean = _clean_url(
                    value,
                    schemes=schemes,
                    allow_anchor=(name == "href"),
                )
                if clean is None:
                    continue
                value = clean
            values[name] = value
        if tag == "a" and "href" in values:
            compact_href = "".join(ch for ch in values["href"] if not ch.isspace())
            scheme = urlsplit(compact_href).scheme.lower()
            if scheme in {"http", "https"}:
                values["rel"] = "noopener noreferrer"
        rendered = []
        for name, value in values.items():
            rendered.append(f' {name}="{html.escape(value, quote=True)}"')
        return "".join(rendered)


def sanitize_html(fragment: str) -> str:
    """Пропустить HTML через строгий allowlist и вернуть безопасный фрагмент."""
    if fragment is None:
        return ""
    if not isinstance(fragment, str):
        raise TypeError("Ожидается строка HTML.")
    parser = _Sanitizer()
    parser.feed(fragment)
    parser.close()
    return "".join(parser.parts)


def _inline_markdown(text: str) -> str:
    # Сначала защищаем код и исходные HTML-теги, чтобы не экранировать их
    # повторно и передать теги санитайзеру на финальную проверку.
    tokens: list[str] = []

    def stash(value: str) -> str:
        tokens.append(value)
        return f"\x00{len(tokens) - 1}\x00"

    text = _CODE_SPAN_RE.sub(
        lambda m: stash(f"<code>{html.escape(m.group(1), quote=False)}</code>"), text
    )
    text = _HTML_TAG_RE.sub(lambda m: stash(m.group(0)), text)
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__(.+?)__", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub(r"(?<!_)_(?!\s)(.+?)(?<!\s)_(?!_)", r"<em>\1</em>", text)

    def link_repl(match: re.Match[str]) -> str:
        whole = match.group(0)
        label = html.escape(html.unescape(match.group(1)), quote=False)
        url = match.group(2)
        if whole.startswith("!"):
            alt = html.escape(html.unescape(match.group(1)), quote=True)
            return f'<img src="{html.escape(url, quote=True)}" alt="{alt}">'
        return f'<a href="{html.escape(url, quote=True)}">{label}</a>'

    text = _LINK_RE.sub(link_repl, text)
    return re.sub(
        r"\x00(\d+)\x00",
        lambda match: tokens[int(match.group(1))],
        text,
    )


def _markdown_to_html(source: str) -> str:
    source = source.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    lines = source.split("\n")
    out: list[str] = []
    i = 0
    paragraph: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{'<br>'.join(_inline_markdown(line) for line in paragraph)}</p>")
            paragraph.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_paragraph()
            i += 1
            code_lines: list[str] = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < len(lines):
                i += 1
            out.append(
                "<pre><code>"
                + html.escape("\n".join(code_lines), quote=False)
                + "</code></pre>"
            )
            continue
        if not stripped:
            flush_paragraph()
            i += 1
            continue
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline_markdown(heading.group(2))}</h{level}>")
            i += 1
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
            flush_paragraph()
            out.append("<hr>")
            i += 1
            continue
        if stripped.startswith(">"):
            flush_paragraph()
            quote_lines: list[str] = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote_lines.append(lines[i].strip()[1:].lstrip())
                i += 1
            quote_html = "<br>".join(_inline_markdown(item) for item in quote_lines)
            out.append(f"<blockquote><p>{quote_html}</p></blockquote>")
            continue
        unordered = re.match(r"^\s*[-*+]\s+(.+)$", line)
        ordered = re.match(r"^\s*\d+[.)]\s+(.+)$", line)
        if unordered or ordered:
            flush_paragraph()
            list_re = r"^\s*[-*+]\s+(.+)$" if unordered else r"^\s*\d+[.)]\s+(.+)$"
            pattern = re.compile(list_re)
            tag = "ul" if unordered else "ol"
            items: list[str] = []
            while i < len(lines):
                current = pattern.match(lines[i])
                if not current:
                    break
                items.append(f"<li>{_inline_markdown(current.group(1))}</li>")
                i += 1
            out.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        paragraph.append(line.strip())
        i += 1
    flush_paragraph()
    return "\n".join(out)


def render_markdown(source: str) -> str:
    """Преобразовать Markdown/rich-text в безопасный HTML по allowlist."""
    if source is None:
        return ""
    if not isinstance(source, str):
        raise TypeError("Ожидается строка Markdown.")
    return sanitize_html(_markdown_to_html(source))


render_rich_text = render_markdown
