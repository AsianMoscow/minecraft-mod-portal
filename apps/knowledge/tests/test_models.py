import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.utils import timezone

from apps.accounts.models import User
from apps.knowledge.models import Article, ArticleRevision, Category


def make_user(username="author"):
    return User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass-12345",
        role="user",
    )


def make_category(slug="mods", name="Моды", parent=None):
    return Category.objects.create(slug=slug, name=name, parent=parent)


@pytest.mark.django_db
def test_category_normalizes_slug_and_requires_name():
    category = Category.objects.create(slug="  Mods-Guides  ", name="  Гайды  ")

    assert category.slug == "mods-guides"
    assert category.name == "Гайды"

    with pytest.raises(ValidationError, match="slug"):
        Category.objects.create(slug="   ", name="Без slug")


@pytest.mark.django_db
def test_category_rejects_self_parent_and_cycles():
    root = make_category("root", "Корень")
    child = make_category("child", "Потомок", parent=root)

    root.parent = root
    with pytest.raises(ValidationError, match="самой себе"):
        root.save()
    root.refresh_from_db()
    assert root.parent is None

    root.parent = child
    with pytest.raises(ValidationError, match="цикл"):
        root.save()
    root.refresh_from_db()
    assert root.parent is None


@pytest.mark.django_db
def test_category_missing_parent_rejected():
    with pytest.raises(ValidationError, match="не найдена"):
        Category.objects.create(slug="orphan", name="Сирота", parent_id=999999)


@pytest.mark.django_db
def test_article_defaults_draft_and_not_public():
    author = make_user()
    article = Article.objects.create(slug="fabric-guide", title="Гайд по Fabric", author=author)

    assert article.slug == "fabric-guide"
    assert article.status == Article.Status.DRAFT
    assert article.published_at is None
    assert article.version == 1
    assert article.is_public is False
    assert list(Article.objects.published()) == []
    with pytest.raises(ValidationError, match="slug"):
        Article.objects.create(slug="", title="Без slug", author=author)
    with pytest.raises(ValidationError, match="Заголовок"):
        Article.objects.create(slug="no-title", title="   ", author=author)


@pytest.mark.django_db
def test_article_published_requires_published_at_and_is_visible():
    author = make_user()
    with pytest.raises(ValidationError, match="published_at"):
        Article.objects.create(
            slug="published-no-date",
            title="Без даты",
            author=author,
            status=Article.Status.PUBLISHED,
        )
    with pytest.raises(ValidationError, match="часовой пояс"):
        Article.objects.create(
            slug="naive-date",
            title="Наивная дата",
            author=author,
            status=Article.Status.PUBLISHED,
            published_at=timezone.datetime(2026, 1, 1, 12, 0),
        )

    now = timezone.now()
    published = Article.objects.create(
        slug="published",
        title="Опубликована",
        author=author,
        status=Article.Status.PUBLISHED,
        published_at=now,
    )
    archived = Article.objects.create(
        slug="archived",
        title="Архив",
        author=author,
        status=Article.Status.ARCHIVED,
        published_at=now,
    )

    assert published.is_public is True
    assert archived.is_public is False
    assert list(Article.objects.published()) == [published]


@pytest.mark.django_db
def test_article_slug_is_unique_and_normalized():
    author = make_user()
    Article.objects.create(slug=" Same-Slug ", title="Первая", author=author)

    with pytest.raises(IntegrityError), transaction.atomic():
        Article.objects.create(slug="same-slug", title="Вторая", author=author)


@pytest.mark.django_db
def test_article_version_positive_and_status_valid():
    author = make_user()
    with pytest.raises(ValidationError, match="version"):
        Article.objects.create(slug="bad-version", title="Т", author=author, version=0)
    with pytest.raises(ValidationError, match="статус"):
        Article.objects.create(slug="bad-status", title="Т", author=author, status="draftt")


@pytest.mark.django_db
def test_article_category_set_null_and_author_protected():
    author = make_user()
    category = make_category()
    article = Article.objects.create(
        slug="with-category",
        title="С категорией",
        author=author,
        category=category,
    )

    category.delete()
    article.refresh_from_db()
    assert article.category is None
    with pytest.raises(ProtectedError):
        author.delete()


@pytest.mark.django_db
def test_article_revision_snapshot_validation_and_immutability():
    author = make_user()
    article = Article.objects.create(slug="revisioned", title="Статья", author=author)
    now = timezone.now()
    revision = ArticleRevision.objects.create(
        article=article,
        revision_number=1,
        author=author,
        content_snapshot={"title": "Статья", "body": "Текст"},
        reason="  Первая версия  ",
        created_at=now,
    )

    assert revision.reason == "Первая версия"
    assert revision.content_snapshot == {"title": "Статья", "body": "Текст"}
    revision.reason = "Изменено"
    with pytest.raises(ValidationError, match="неизменяема"):
        revision.save()
    with pytest.raises(ValidationError, match="нельзя удалить"):
        revision.delete()

    with pytest.raises(ValidationError, match="content_snapshot"):
        ArticleRevision.objects.create(
            article=article,
            revision_number=2,
            author=author,
            content_snapshot=["not", "dict"],
        )
    with pytest.raises(ValidationError, match="revision_number"):
        ArticleRevision.objects.create(
            article=article,
            revision_number=0,
            author=author,
            content_snapshot={},
        )


@pytest.mark.django_db
def test_article_revision_unique_number_and_cascade():
    author = make_user()
    article = Article.objects.create(slug="cascade", title="Статья", author=author)
    ArticleRevision.objects.create(
        article=article, revision_number=1, author=author, content_snapshot={}
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        ArticleRevision.objects.create(
            article=article, revision_number=1, author=author, content_snapshot={}
        )

    assert article.revisions.count() == 1
    article.delete()
    assert ArticleRevision.objects.count() == 0
