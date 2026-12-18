import pytest

from apps.knowledge.render import render_markdown, sanitize_html


def test_sanitize_drops_dangerous_blocks_with_content():
    dirty = (
        "до<script>alert(1)</script>после<style>body{}</style>"
        "<iframe src='x'>внутри</iframe><svg onload='x'>x</svg>"
    )

    cleaned = sanitize_html(dirty)

    assert cleaned == "допосле"
    for bad in ("script", "style", "iframe", "svg", "alert", "body{}", "внутри", "onload"):
        assert bad not in cleaned


def test_sanitize_allows_safe_tags_and_escapes_text():
    result = sanitize_html(
        "<p>Текст <strong>жирный</strong> &amp; <em>курсив</em><br>"
        "неизвестный <b>тег</b></p>"
    )

    assert result == (
        "<p>Текст <strong>жирный</strong> &amp; <em>курсив</em><br>"
        "неизвестный тег</p>"
    )


def test_sanitize_links_allow_only_safe_schemes_and_add_rel():
    safe = sanitize_html(
        '<a href="https://example.com/a?x=1&amp;y=2" title="Подсказка">внешняя</a>'
        '<a href="/local/path">локальная</a>'
        '<a href="#section">якорь</a>'
        '<a href="mailto:user@example.com">почта</a>'
    )
    assert 'href="https://example.com/a?x=1&amp;y=2"' in safe
    assert 'rel="noopener noreferrer"' in safe
    assert 'href="/local/path"' in safe
    assert 'href="#section"' in safe
    assert 'href="mailto:user@example.com"' in safe

    dirty = sanitize_html(
        '<a href="javascript:alert(1)" onclick="x()">js</a>'
        '<a href="data:text/html,<script>x</script>">data</a>'
        '<a href="//evil.example/">proto</a>'
        '<a href="/a/../b">trav</a>'
        '<a href="https://user:pass@example.com/">creds</a>'
        '<a href="vbscript:msgbox(1)">vb</a>'
    )
    assert "javascript:" not in dirty
    assert "onclick" not in dirty
    assert "data:" not in dirty
    assert "//evil" not in dirty
    assert "/a/../b" not in dirty
    assert "user:pass" not in dirty
    assert "vbscript:" not in dirty
    for text in ("js", "data", "proto", "trav", "creds", "vb"):
        assert text in dirty


def test_sanitize_images_require_safe_src_and_drop_onerror():
    safe = sanitize_html(
        '<img src="https://cdn.example/a.png" alt="Скрин" title="Кадр" onerror="alert(1)">'
        '<img src="/images/local.png" alt="Локальное">'
    )
    assert '<img src="https://cdn.example/a.png" alt="Скрин" title="Кадр">' in safe
    assert '<img src="/images/local.png" alt="Локальное">' in safe
    assert "onerror" not in safe

    for bad in (
        '<img src="javascript:alert(1)" alt="x">',
        '<img src="data:image/png;base64,abc" alt="x">',
        '<img src="//evil.example/a.png" alt="x">',
        '<img src="relative.png" alt="x">',
        '<img alt="без источника">',
    ):
        assert sanitize_html(bad) == ""


def test_sanitize_closes_unclosed_tags_and_removes_comments_and_doctype():
    result = sanitize_html("<!DOCTYPE html><!-- comment --><p>текст <strong>жирный")

    assert result == "<p>текст <strong>жирный</strong></p>"
    assert "comment" not in result
    assert "DOCTYPE" not in result
    assert "html" not in result


def test_sanitize_attribute_values_are_escaped():
    result = sanitize_html(
        '<a href="https://example.com/" title="&quot; onmouseover=&quot;x">ссылка</a>'
    )

    assert 'title="&quot; onmouseover=&quot;x"' in result
    assert " onmouseover=\"" not in result.replace("&quot; onmouseover=&quot;", "")


def test_markdown_renders_semantic_html():
    source = """# Заголовок

**Жирный** и *курсив*, `код <x>`.

- первый
- второй

1. один
2. два

> цитата

```python
print("<script>alert(1)</script>")
```

---

[Сайт](https://example.com/) и ![Кадр](https://cdn.example/a.png)
"""
    result = render_markdown(source)

    assert "<h1>Заголовок</h1>" in result
    assert "<strong>Жирный</strong>" in result
    assert "<em>курсив</em>" in result
    assert "<code>код &lt;x&gt;</code>" in result
    assert "<ul><li>первый</li><li>второй</li></ul>" in result
    assert "<ol><li>один</li><li>два</li></ol>" in result
    assert "<blockquote><p>цитата</p></blockquote>" in result
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in result
    assert "<script" not in result.lower()
    assert "<hr>" in result
    assert 'href="https://example.com/"' in result
    assert 'rel="noopener noreferrer"' in result
    assert 'src="https://cdn.example/a.png"' in result


@pytest.mark.parametrize(
    "payload",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "[x](javascript:alert(1))",
        "![x](javascript:alert(1))",
        "<a href='javascript:alert(1)'>x</a>",
        "<iframe src='https://evil.example'></iframe>",
        "<svg/onload=alert(1)>",
        "<p onmouseover='alert(1)'>x</p>",
        "<style>@import 'https://evil.example'</style>",
        "<a href='data:text/html,<script>alert(1)</script>'>x</a>",
    ],
)
def test_markdown_blocks_xss_payloads(payload):
    result = render_markdown(payload)

    lowered = result.lower()
    for marker in (
        "<script",
        "javascript:",
        "onerror",
        "onload",
        "onmouseover",
        "<iframe",
        "<svg",
        "<style",
    ):
        assert marker not in lowered


def test_markdown_none_and_non_string():
    assert render_markdown(None) == ""
    assert sanitize_html(None) == ""
    with pytest.raises(TypeError):
        render_markdown(123)
    with pytest.raises(TypeError):
        sanitize_html(object())
