from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.knowledge.models import Article, Category


def make_user(username="author"):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
    )


def make_category(slug="guides", name="Руководства"):
    return Category.objects.create(slug=slug, name=name)


def make_article(slug, *, status=Article.Status.PUBLISHED, category=None, **overrides):
    data = {
        "slug": slug,
        "title": f"Статья {slug}",
        "summary": f"Кратко о {slug}",
        "body": "Текст статьи",
        "category": category,
        "author": make_user(f"author-{slug}"),
        "status": status,
    }
    if status == Article.Status.PUBLISHED:
        data["published_at"] = timezone.now()
    data.update(overrides)
    return Article.objects.create(**data)


@pytest.mark.django_db
def test_article_list_page_200_only_published_and_canonical(client):
    category = make_category()
    make_article("published-guide", category=category, title="Опубликованное руководство")
    make_article("draft-guide", status=Article.Status.DRAFT, title="Черновик")
    make_article("archived-guide", status=Article.Status.ARCHIVED, title="Архив")

    response = client.get("/knowledge/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Опубликованное руководство" in body
    assert "Черновик" not in body
    assert "Архив" not in body
    assert '<link rel="canonical" href="http://testserver/knowledge/">' in body
    assert "Опубликованных статей пока нет." not in body
    assert "<script" not in body.lower()
    assert "onclick=" not in body.lower()


@pytest.mark.django_db
def test_article_list_empty_state(client):
    response = client.get("/knowledge/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Опубликованных статей пока нет." in body


@pytest.mark.django_db
def test_article_list_search_excludes_drafts(client):
    make_article("published-guide", title="Искомый опубликованный сервер")
    make_article("draft-guide", status=Article.Status.DRAFT, title="Искомый черновой сервер")

    response = client.get("/knowledge/?q=Искомый")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Искомый опубликованный сервер" in body
    assert "Искомый черновой сервер" not in body


@pytest.mark.django_db
def test_article_list_category_filter_and_unknown_category(client):
    first = make_category("first", "Первая")
    second = make_category("second", "Вторая")
    make_article("first-guide", category=first, title="Статья первой категории")
    make_article("second-guide", category=second, title="Статья второй категории")

    response = client.get("/knowledge/?category=first")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Статья первой категории" in body
    assert "Статья второй категории" not in body
    assert client.get("/knowledge/?category=missing").status_code == 404


@pytest.mark.django_db
def test_article_list_pagination_preserves_filters_and_reports_invalid_page(client):
    category = make_category()
    base = timezone.now() - timedelta(days=1)
    for index in range(21):
        article = make_article(
            f"guide-{index}",
            category=category,
            title=f"Руководство {index}",
        )
        Article.objects.filter(pk=article.pk).update(published_at=base + timedelta(minutes=index))

    page = client.get("/knowledge/?category=guides&page=2")
    body = page.content.decode()

    assert page.status_code == 200
    assert "Руководство 0" in body
    assert "Страница 2 из 2" in body
    assert "category=guides" in body
    invalid = client.get("/knowledge/?page=abc")
    assert invalid.status_code == 200
    assert 'role="alert"' in invalid.content.decode()


@pytest.mark.django_db
def test_article_detail_200_canonical_and_404_for_hidden(client):
    category = make_category()
    make_article("published-guide", category=category, title="Опубликованная статья")
    make_article("draft-guide", status=Article.Status.DRAFT)
    make_article("archived-guide", status=Article.Status.ARCHIVED)

    response = client.get("/knowledge/published-guide/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Опубликованная статья" in body
    assert '<link rel="canonical" href="http://testserver/knowledge/published-guide/">' in body
    assert client.get("/knowledge/draft-guide/").status_code == 404
    assert client.get("/knowledge/archived-guide/").status_code == 404
    assert client.get("/knowledge/missing/").status_code == 404


@pytest.mark.django_db
def test_category_detail_200_canonical_and_404(client):
    category = make_category("guides", "Руководства")
    make_article("first-guide", category=category, title="Статья категории")
    make_article("other-guide", title="Статья без категории")

    response = client.get("/knowledge/category/guides/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Категория: Руководства" in body
    assert "Статья категории" in body
    assert "Статья без категории" not in body
    assert (
        '<link rel="canonical" href="http://testserver/knowledge/category/guides/">'
        in body
    )
    assert client.get("/knowledge/category/missing/").status_code == 404


@pytest.mark.django_db
def test_sitemap_contains_only_published_articles(client):
    make_article("published-guide")
    make_article("draft-guide", status=Article.Status.DRAFT)
    make_article("archived-guide", status=Article.Status.ARCHIVED)

    response = client.get("/sitemap.xml")

    assert response.status_code == 200
    body = response.content.decode()
    assert "/knowledge/published-guide/" in body
    assert "draft-guide" not in body
    assert "archived-guide" not in body
