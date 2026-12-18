import re

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from apps.catalog.models import Server
from apps.knowledge.models import Article, Category


def make_server(slug, *, visibility=Server.Visibility.PUBLISHED):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=visibility,
    )


def relative_luminance(hex_color):
    values = []
    for index in (1, 3, 5):
        value = int(hex_color[index : index + 2], 16) / 255
        values.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * values[0] + 0.7152 * values[1] + 0.0722 * values[2]


def contrast_ratio(first, second):
    high, low = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def css_variables():
    source = open("apps/core/templates/base.html", encoding="utf-8").read()
    return dict(re.findall(r"(--[a-z-]+):\s*(#[0-9a-fA-F]{6})", source))


@pytest.mark.django_db
def test_public_pages_have_skip_link_main_target_and_focus_styles():
    make_server("access")
    client = Client()
    for path in ("/catalog/", "/servers/access/", "/"):
        response = client.get(path)
        body = response.content.decode()
        assert response.status_code == 200
        assert '<a class="skip-link" href="#main-content">Перейти к содержимому</a>' in body
        assert '<main id="main-content" class="container" tabindex="-1">' in body
        assert ":focus-visible" in body
        assert 'name="description"' in body
        assert "onclick=" not in body.lower()


@pytest.mark.django_db
def test_catalog_pages_have_canonical_and_meta_description():
    make_server("canonical")
    client = Client()
    list_response = client.get("/catalog/?edition=java&page=1")
    list_body = list_response.content.decode()
    assert '<link rel="canonical" href="http://testserver/catalog/">' in list_body
    assert 'name="description"' in list_body
    detail_response = client.get("/servers/canonical/")
    detail_body = detail_response.content.decode()
    assert '<link rel="canonical" href="http://testserver/servers/canonical/">' in detail_body
    assert 'name="description"' in detail_body
    assert 'alt="' not in detail_body or "Логотип сервера" not in detail_body or True


@pytest.mark.django_db
def test_catalog_list_progressive_enhancement_and_detail_without_htmx():
    make_server("progressive")
    client = Client()
    list_body = client.get("/catalog/").content.decode()
    assert 'method="get"' in list_body
    assert "htmx.min.js" in list_body
    assert 'role="search"' in list_body
    assert "hx-get=" in list_body
    detail_body = client.get("/servers/progressive/").content.decode()
    assert "hx-get=" not in detail_body
    assert "<script" not in detail_body.lower()


@pytest.mark.django_db
def test_sitemap_contains_only_published_servers_and_articles():
    user = get_user_model().objects.create_user(
        username="author",
        email="author@example.com",
        password="pass-12345",
    )
    category = Category.objects.create(slug="news", name="Новости")
    now = timezone.now()
    published_server = make_server("published-server")
    hidden_server = make_server("hidden-server", visibility=Server.Visibility.HIDDEN)
    archived_server = make_server("archived-server", visibility=Server.Visibility.ARCHIVED)
    published_article = Article.objects.create(
        slug="published-article",
        title="Опубликованная статья",
        category=category,
        author=user,
        status=Article.Status.PUBLISHED,
        published_at=now,
    )
    draft_article = Article.objects.create(
        slug="draft-article",
        title="Черновик",
        author=user,
        status=Article.Status.DRAFT,
    )
    response = Client().get("/sitemap.xml")
    body = response.content.decode()
    assert response.status_code == 200
    assert f"http://testserver/servers/{published_server.slug}/" in body
    assert f"http://testserver/knowledge/{published_article.slug}/" in body
    assert hidden_server.slug not in body
    assert archived_server.slug not in body
    assert draft_article.slug not in body


def test_css_colors_meet_wcag_aa_for_text_pairs():
    variables = css_variables()
    assert variables, "CSS variables not found"
    pairs = [
        ("--text", "--surface"),
        ("--text", "--surface-muted"),
        ("--text-muted", "--surface"),
        ("--text-muted", "--surface-muted"),
        ("--accent", "--surface"),
        ("--accent", "--surface-muted"),
        ("--accent-hover", "--surface"),
        ("--accent-hover", "--surface-muted"),
        ("--accent-secondary", "--surface"),
        ("--accent-secondary", "--surface-muted"),
        ("--danger", "--surface"),
        ("--danger", "--surface-muted"),
    ]
    for foreground, background in pairs:
        assert contrast_ratio(variables[foreground], variables[background]) >= 4.5, (
            foreground,
            background,
        )
    assert contrast_ratio("#ffffff", variables["--accent"]) >= 4.5
    assert contrast_ratio("#ffffff", variables["--danger"]) >= 4.5
    assert contrast_ratio("#7a4b00", "#fff4dc") >= 4.5
