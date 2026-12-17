from django.db import models
from django.db.models import Q


class Server(models.Model):
    """Карточка Minecraft-сервера.

    Скрытая запись по умолчанию не попадает в публичные выборки; архивирование
    выполняется мягко через ``visibility=archived`` и сохраняет запись со
    связями.
    """

    class Edition(models.TextChoices):
        JAVA = "java", "Java"
        BEDROCK = "bedrock", "Bedrock"

    class Visibility(models.TextChoices):
        HIDDEN = "hidden", "Скрыт"
        PUBLISHED = "published", "Опубликован"
        ARCHIVED = "archived", "Архив"

    slug = models.SlugField("slug", max_length=100, unique=True)
    name = models.CharField("название", max_length=150)
    edition = models.CharField("издание", max_length=16, choices=Edition.choices)
    minecraft_version = models.CharField(
        "версия Minecraft", max_length=64, blank=True, default=""
    )
    description = models.TextField("описание", blank=True, default="")
    logo = models.CharField("логотип", max_length=500, blank=True, default="")
    visibility = models.CharField(
        "видимость",
        max_length=16,
        choices=Visibility.choices,
        default=Visibility.HIDDEN,
        db_index=True,
    )
    version = models.PositiveIntegerField("версия", default=1)
    created_at = models.DateTimeField("создано", auto_now_add=True)
    updated_at = models.DateTimeField("обновлено", auto_now=True)

    class Meta:
        verbose_name = "сервер"
        verbose_name_plural = "серверы"
        ordering = ("name", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(edition__in=["java", "bedrock"]),
                name="catalog_server_edition_valid",
            ),
            models.CheckConstraint(
                condition=Q(visibility__in=["hidden", "published", "archived"]),
                name="catalog_server_visibility_valid",
            ),
            models.CheckConstraint(
                condition=Q(version__gte=1),
                name="catalog_server_version_positive",
            ),
        ]

    def __str__(self) -> str:
        return self.name
