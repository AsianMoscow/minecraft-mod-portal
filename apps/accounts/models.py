from django.contrib.auth.models import AbstractUser
from django.contrib.auth.models import UserManager as DjangoUserManager
from django.db import models


class UserManager(DjangoUserManager):
    def create_user(self, username, email=None, password=None, **extra_fields):
        if not email:
            raise ValueError("Email обязателен для пользователя")
        return super().create_user(username, email, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        if not email:
            raise ValueError("Email обязателен для пользователя")
        extra_fields.setdefault("role", "admin")
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    """Пользователь портала.

    Правило уникальности: ``username`` (логин) и ``email`` уникальны и
    обязательны; вход выполняется по ``username``. Флаг ``is_staff`` не даёт
    прав на изменение каталога — доступ проверяется по ``role`` через
    ``apps.accounts.permissions``.
    """

    class Role(models.TextChoices):
        USER = "user", "Пользователь"
        ADMIN = "admin", "Администратор"

    email = models.EmailField("email", unique=True, blank=False)
    role = models.CharField(
        "роль",
        max_length=16,
        choices=Role.choices,
        default=Role.USER,
        db_index=True,
    )

    objects = UserManager()

    class Meta(AbstractUser.Meta):
        verbose_name = "пользователь"
        verbose_name_plural = "пользователи"

    def __str__(self) -> str:
        return self.username
