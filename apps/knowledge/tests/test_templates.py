import pytest
from django.template.loader import render_to_string
from django.utils import timezone

from apps.accounts.models import User
from apps.knowledge.models import Article, Category


def make_user(username="author"):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
    )


@pytest.mark.django_db
def test_article_detail_template_renders_semantic_content_and_sanitized_body():
    user = make_user()
    category = Category.objects.create(slug="guides", name="Гайды")
    article = Article.objects.create(
        slug="start",
        title='Как начать <script>alert(1)</script>',
        summary="Краткое описание <b>без тегов</b>",
        body="# Введение\n\nТекст <script>alert('xss')</script>, &lt;b&gt; и **важное**.",
        category=category,
        author=user,
        status=Article.Status.PUBLISHED,
        published_at=timezone.now(),
    )

    rendered = render_to_string(
        "knowledge/article_detail.html",
        {"article": article},
    )

    assert '<article class="card knowledge-article"' in rendered
    assert 'data-article-id="' + str(article.pk) + '"' in rendered
    assert '<h1>Как начать &lt;script&gt;alert(1)&lt;/script&gt;</h1>' in rendered
    assert '<script>alert' not in rendered
    assert '<b>без тегов</b>' not in rendered
    assert '<nav class="breadcrumbs" aria-label="Навигация по разделу">' in rendered
    assert "Гайды" in rendered
    assert '<div class="knowledge-body">' in rendered
    assert "<h1>Введение</h1>" in rendered
    assert "<strong>важное</strong>" in rendered
    assert "alert(&#x27;xss&#x27;)" not in rendered
    assert "&lt;b&gt;" in rendered
    assert '<time datetime="' in rendered
    assert " UTC</time>" in rendered


@pytest.mark.django_db
def test_article_detail_template_escapes_category_and_has_no_raw_scripts():
    user = make_user("author2")
    category = Category.objects.create(slug="news", name="Новости <script>")
    article = Article.objects.create(
        slug="empty-body",
        title="Статья",
        body="<img src=x onerror=alert(1)><strong>ok</strong>",
        category=category,
        author=user,
    )

    rendered = render_to_string(
        "knowledge/article_detail.html",
        {"article": article},
    )

    assert "Новости &lt;script&gt;" in rendered
    assert "Новости <script>" not in rendered
    assert "onerror" not in rendered
    assert "<strong>ok</strong>" in rendered
    assert "<script" not in rendered.lower()
