from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounts.models import User
from apps.knowledge.models import Article, Category
from apps.knowledge.reader import (
    ArticleReader,
    NotFound,
    get_category,
    get_published,
    list_categories,
    search_published,
)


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
        "body": "Основной текст",
        "category": category,
        "author": make_user(f"author-{slug}"),
        "status": status,
    }
    if status == Article.Status.PUBLISHED:
        data["published_at"] = timezone.now()
    data.update(overrides)
    return Article.objects.create(**data)


@pytest.mark.django_db
def test_get_published_returns_only_published_and_normalizes_slug():
    category = make_category()
    published = make_article("published-guide", category=category)

    article = get_published("  PUBLISHED-GUIDE  ")

    assert article.pk == published.pk
    assert article.category_id == category.pk
    assert ArticleReader.version == "v1"


@pytest.mark.django_db
@pytest.mark.parametrize("status", [Article.Status.DRAFT, Article.Status.ARCHIVED])
def test_get_published_hides_draft_and_archived(status):
    make_article("hidden-guide", status=status)

    with pytest.raises(NotFound):
        get_published("hidden-guide")


@pytest.mark.django_db
def test_get_published_validates_slug_and_missing():
    with pytest.raises(ValidationError):
        get_published("   ")
    with pytest.raises(NotFound):
        get_published("missing")


@pytest.mark.django_db
def test_category_lookup_and_list():
    root = make_category("root", "Корень")
    child = Category.objects.create(slug="child", name="Дочерняя", parent=root)

    info = get_category(" CHILD ")
    categories = list_categories()

    assert info.id == child.pk
    assert info.parent_slug == "root"
    assert [item.slug for item in categories] == ["child", "root"]
    with pytest.raises(NotFound):
        get_category("missing")


@pytest.mark.django_db
def test_search_excludes_drafts_and_archived():
    category = make_category()
    published = make_article("published", category=category, title="Публичная статья")
    make_article("draft", status=Article.Status.DRAFT, title="Публичная статья")
    make_article("archived", status=Article.Status.ARCHIVED, title="Публичная статья")

    result = search_published("публичная")

    assert [item.id for item in result.items] == [published.pk]
    assert result.total == 1


@pytest.mark.django_db
def test_search_matches_title_summary_and_body_case_insensitive():
    make_article("title-match", title="Уникальный заголовок")
    make_article("summary-match", summary="Особое описание")
    make_article("body-match", body="Текст про редкий мод")

    assert [item.slug for item in search_published("уникальный").items] == ["title-match"]
    assert [item.slug for item in search_published("ОСОБОЕ").items] == ["summary-match"]
    assert [item.slug for item in search_published("редкий").items] == ["body-match"]


@pytest.mark.django_db
def test_search_filters_by_category_and_rejects_unknown_category():
    first = make_category("first", "Первая")
    second = make_category("second", "Вторая")
    make_article("first-article", category=first)
    make_article("second-article", category=second)

    result = search_published("", category_slug=" FIRST ")

    assert [item.slug for item in result.items] == ["first-article"]
    with pytest.raises(NotFound):
        search_published("", category_slug="missing")


@pytest.mark.django_db
def test_search_pagination_and_validation():
    base = timezone.now() - timedelta(days=1)
    for index in range(3):
        article = make_article(f"article-{index}")
        Article.objects.filter(pk=article.pk).update(published_at=base + timedelta(minutes=index))

    first = search_published("", page=1, page_size=2)
    second = search_published("", page=2, page_size=2)

    assert [item.slug for item in first.items] == ["article-2", "article-1"]
    assert first.total == 3
    assert first.total_pages == 2
    assert first.has_next is True
    assert first.has_previous is False
    assert [item.slug for item in second.items] == ["article-0"]
    assert second.has_next is False
    assert second.has_previous is True
    with pytest.raises(ValidationError):
        search_published("", page=0)
    with pytest.raises(ValidationError):
        search_published("x" * 201)
