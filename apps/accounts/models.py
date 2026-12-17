from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Пользователь портала.

    Правило уникальности: ``username`` (логин) и ``email`` уникальны и
    обязательны; вход выполняется по ``username``. Флаги ``is_staff`` и
    ``is_superuser`` сами по себе не дают прав на изменение каталога —
    для этого используется отдельная серверная матрица полномочий.
    """

    email = models.EmailField("email", unique=True, blank=False)

    class Meta(AbstractUser.Meta):
        verbose_name = "пользователь"
        verbose_name_plural = "пользователи"

    def __str__(self) -> str:
        return self.username
