"""Модели базы знаний: категории, статьи и их ревизии."""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_slug
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Category(models.Model):
    """Иерархическая категория статей с уникальным slug."""

    slug = models.SlugField("slug", max_length=150, unique=True)
    name = models.CharField("название", max_length=150)
    parent = models.ForeignKey(
        "self",
        verbose_name="родительская категория",
        on_delete=models.SET_NULL,
        related_name="children",
        null=True,
        blank=True,
        default=None,
    )
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "категория"
        verbose_name_plural = "категории"
        ordering = ("name", "pk")
        constraints = [
            models.CheckConstraint(
                condition=~Q(slug=""),
                name="knowledge_category_slug_not_empty",
            ),
            models.CheckConstraint(
                condition=~Q(name=""),
                name="knowledge_category_name_not_empty",
            ),
        ]
        indexes = [
            models.Index(fields=("parent", "name"), name="know_cat_parent_name_idx"),
        ]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def _normalize_and_validate(self) -> None:
        self.slug = (self.slug or "").strip().lower()
        self.name = (self.name or "").strip()
        if not self.slug:
            raise ValidationError({"slug": "Slug категории не может быть пустым."})
        try:
            validate_slug(self.slug)
        except ValidationError as exc:
            raise ValidationError(
                {"slug": "Slug может содержать только буквы, цифры, дефис и подчёркивание."}
            ) from exc
        if not self.name:
            raise ValidationError({"name": "Название категории не может быть пустым."})
        if self.parent_id is not None:
            if self.pk is not None and self.parent_id == self.pk:
                raise ValidationError(
                    {"parent": "Категория не может быть родителем самой себе."}
                )
            parent = Category.objects.filter(pk=self.parent_id).values("id", "parent_id").first()
            if parent is None:
                raise ValidationError({"parent": "Родительская категория не найдена."})
            seen: set[int] = set()
            cursor = self.parent_id
            while cursor is not None:
                if cursor == self.pk:
                    raise ValidationError({"parent": "Обнаружен цикл в дереве категорий."})
                if cursor in seen:
                    break
                seen.add(cursor)
                row = Category.objects.filter(pk=cursor).values("parent_id").first()
                cursor = row["parent_id"] if row is not None else None


class ArticleQuerySet(models.QuerySet):
    def published(self):
        """Только опубликованные статьи, видимые читателям."""
        return self.filter(
            status=Article.Status.PUBLISHED,
            published_at__isnull=False,
        )


class Article(models.Model):
    """Статья/гайд базы знаний; черновики не видны публично."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        PUBLISHED = "published", "Опубликована"
        ARCHIVED = "archived", "Архив"

    slug = models.SlugField("slug", max_length=200, unique=True)
    title = models.CharField("заголовок", max_length=250)
    summary = models.TextField("краткое описание", blank=True, default="")
    body = models.TextField("текст", blank=True, default="")
    category = models.ForeignKey(
        Category,
        verbose_name="категория",
        on_delete=models.SET_NULL,
        related_name="articles",
        null=True,
        blank=True,
        default=None,
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="автор",
        on_delete=models.PROTECT,
        related_name="authored_articles",
    )
    status = models.CharField(
        "статус",
        max_length=16,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    published_at = models.DateTimeField(
        "опубликовано",
        null=True,
        blank=True,
        default=None,
    )
    version = models.PositiveIntegerField("версия", default=1)
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    objects = ArticleQuerySet.as_manager()

    class Meta:
        verbose_name = "статья"
        verbose_name_plural = "статьи"
        ordering = ("-published_at", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=~Q(slug=""),
                name="knowledge_article_slug_not_empty",
            ),
            models.CheckConstraint(
                condition=~Q(title=""),
                name="knowledge_article_title_not_empty",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["draft", "published", "archived"]),
                name="knowledge_article_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="knowledge_article_version_positive",
            ),
            models.CheckConstraint(
                condition=(Q(status="published") & Q(published_at__isnull=False))
                | (~Q(status="published")),
                name="knowledge_article_published_requires_date",
            ),
        ]
        indexes = [
            models.Index(
                fields=("status", "-published_at"),
                name="know_article_status_pub_idx",
            ),
            models.Index(
                fields=("category", "status", "-published_at"),
                name="know_article_cat_status_idx",
            ),
        ]

    def __str__(self) -> str:
        return self.title

    def save(self, *args, **kwargs):
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    @property
    def is_public(self) -> bool:
        return self.status == self.Status.PUBLISHED and self.published_at is not None

    def _normalize_and_validate(self) -> None:
        self.slug = (self.slug or "").strip().lower()
        self.title = (self.title or "").strip()
        if not self.slug:
            raise ValidationError({"slug": "Slug статьи не может быть пустым."})
        try:
            validate_slug(self.slug)
        except ValidationError as exc:
            raise ValidationError(
                {"slug": "Slug может содержать только буквы, цифры, дефис и подчёркивание."}
            ) from exc
        if not self.title:
            raise ValidationError({"title": "Заголовок статьи не может быть пустым."})
        if len(self.title) > 250:
            raise ValidationError({"title": "Заголовок длиннее 250 символов."})
        if self.summary is None:
            self.summary = ""
        if self.body is None:
            self.body = ""
        if self.status not in self.Status.values:
            raise ValidationError({"status": "Неизвестный статус статьи."})
        if not isinstance(self.version, int) or isinstance(self.version, bool) or self.version < 1:
            raise ValidationError({"version": "Версия должна быть положительным целым числом."})
        if self.published_at is not None and timezone.is_naive(self.published_at):
            raise ValidationError(
                {"published_at": "Дата публикации должна содержать часовой пояс."}
            )
        if self.status == self.Status.PUBLISHED and self.published_at is None:
            raise ValidationError(
                {"published_at": "Для опубликованной статьи требуется дата публикации."}
            )


class ArticleRevision(models.Model):
    """Неизменяемый снимок версии статьи для истории и отката."""

    article = models.ForeignKey(
        Article,
        verbose_name="статья",
        on_delete=models.CASCADE,
        related_name="revisions",
    )
    revision_number = models.PositiveIntegerField("номер ревизии")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="редактор",
        on_delete=models.PROTECT,
        related_name="article_revisions",
    )
    content_snapshot = models.JSONField("снимок содержимого", default=dict)
    reason = models.CharField("причина", max_length=300, blank=True, default="")
    created_at = models.DateTimeField("создано", default=timezone.now)

    class Meta:
        verbose_name = "ревизия статьи"
        verbose_name_plural = "ревизии статей"
        ordering = ("article", "-revision_number")
        constraints = [
            models.UniqueConstraint(
                fields=("article", "revision_number"),
                name="knowledge_revision_unique_number",
            ),
            models.CheckConstraint(
                condition=Q(revision_number__gte=1),
                name="knowledge_revision_number_positive",
            ),
        ]
        indexes = [
            models.Index(
                fields=("article", "-created_at"),
                name="know_revision_article_time_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"ArticleRevision {self.article_id} #{self.revision_number}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("Ревизия статьи неизменяема.")
        self._normalize_and_validate()
        super().save(*args, **kwargs)

    def clean(self) -> None:
        self._normalize_and_validate()
        super().clean()

    def delete(self, *args, **kwargs):
        raise ValidationError("Ревизию статьи нельзя удалить.")

    def _normalize_and_validate(self) -> None:
        if (
            not isinstance(self.revision_number, int)
            or isinstance(self.revision_number, bool)
            or self.revision_number < 1
        ):
            raise ValidationError({"revision_number": "Номер ревизии должен быть положительным."})
        if not isinstance(self.content_snapshot, dict):
            raise ValidationError({"content_snapshot": "Снимок содержимого должен быть объектом."})
        self.reason = (self.reason or "").strip()
        if self.created_at is not None and timezone.is_naive(self.created_at):
            raise ValidationError({"created_at": "Дата ревизии должна содержать часовой пояс."})
