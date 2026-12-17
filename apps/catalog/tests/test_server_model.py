import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Server


def server_data(**overrides):
    data = {
        "slug": "test-server",
        "name": "Тестовый сервер",
        "edition": Server.Edition.JAVA,
        "minecraft_version": "1.21.1",
        "description": "Синтетическое описание",
        "visibility": Server.Visibility.HIDDEN,
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_create_server_with_defaults():
    server = Server.objects.create(**server_data())

    assert server.pk is not None
    assert server.edition == "java"
    assert server.visibility == "hidden"
    assert server.version == 1
    assert server.minecraft_version == "1.21.1"
    assert server.created_at is not None
    assert server.updated_at is not None


@pytest.mark.django_db
@pytest.mark.parametrize("edition", ["java", "bedrock"])
def test_both_editions_are_accepted(edition):
    server = Server.objects.create(**server_data(slug=f"server-{edition}", edition=edition))
    assert Server.objects.get(pk=server.pk).edition == edition


@pytest.mark.django_db
def test_duplicate_slug_rejected_by_database():
    Server.objects.create(**server_data(slug="same-slug"))

    with pytest.raises(IntegrityError), transaction.atomic():
        Server.objects.create(**server_data(slug="same-slug", name="Другой сервер"))

    assert Server.objects.filter(slug="same-slug").count() == 1


@pytest.mark.django_db
def test_invalid_edition_rejected_by_validation_and_database():
    server = Server(**server_data(edition="forge"))
    with pytest.raises(ValidationError, match="edition"):
        server.full_clean()

    with pytest.raises(IntegrityError), transaction.atomic():
        Server.objects.create(**server_data(slug="invalid-edition", edition="forge"))

    assert not Server.objects.filter(edition="forge").exists()


@pytest.mark.django_db
def test_archived_server_is_kept():
    server = Server.objects.create(
        **server_data(slug="archived-server", visibility=Server.Visibility.ARCHIVED)
    )

    stored = Server.objects.get(pk=server.pk)
    assert stored.visibility == "archived"
    assert Server.objects.filter(pk=server.pk, visibility=Server.Visibility.ARCHIVED).exists()
