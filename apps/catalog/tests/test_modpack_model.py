import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Modpack, Server


def make_server(slug="modpack-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


def modpack_data(server, **overrides):
    data = {
        "server": server,
        "name": "Ванильный плюс",
        "loader": "Fabric",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_create_modpack_with_optional_fields_none():
    server = make_server()
    modpack = Modpack.objects.create(**modpack_data(server))

    assert modpack.server == server
    assert list(server.modpacks.all()) == [modpack]
    assert modpack.loader == "Fabric"
    assert modpack.version is None
    assert modpack.loader_version is None
    assert modpack.download_url is None
    assert modpack.updated_at is not None
    assert str(modpack) == "Ванильный плюс"


@pytest.mark.django_db
def test_create_modpack_with_versions_and_https_url():
    server = make_server()
    modpack = Modpack.objects.create(
        **modpack_data(
            server,
            loader="Forge",
            loader_version="47.2.0",
            version="1.20.1",
            download_url="  HTTPS://MC.Example.COM:8443/pack.zip?dl=1  ",
        )
    )
    modpack.refresh_from_db()

    assert modpack.version == "1.20.1"
    assert modpack.loader_version == "47.2.0"
    assert modpack.download_url == "https://mc.example.com:8443/pack.zip?dl=1"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "ftp://example.com/pack.zip",
        "//example.com/pack.zip",
        "http://",
        "http://user:pass@example.com/pack.zip",
        "http://example.com\\@evil.example/pack.zip",
        "http://example.com/pack zip",
    ],
)
def test_unsafe_or_invalid_url_rejected(url):
    server = make_server()
    modpack = Modpack(**modpack_data(server, download_url=url))

    with pytest.raises(ValidationError, match="URL"):
        modpack.full_clean()
    with pytest.raises(ValidationError, match="URL"):
        modpack.save()
    assert not Modpack.objects.exists()


@pytest.mark.django_db
def test_database_rejects_unsafe_url_scheme_bypassing_save():
    server = make_server()
    modpack = Modpack.objects.create(**modpack_data(server))

    with pytest.raises(IntegrityError), transaction.atomic():
        Modpack.objects.filter(pk=modpack.pk).update(
            download_url="javascript:alert(1)"
        )
    modpack.refresh_from_db()
    assert modpack.download_url is None


@pytest.mark.django_db
def test_blank_optional_url_is_stored_as_unknown():
    server = make_server()
    modpack = Modpack.objects.create(**modpack_data(server, download_url=""))
    assert modpack.download_url is None


@pytest.mark.django_db
def test_foreign_key_isolated_per_server():
    first = make_server("first")
    second = make_server("second")
    first_pack = Modpack.objects.create(**modpack_data(first, name="Первый"))
    Modpack.objects.create(**modpack_data(second, name="Второй"))

    assert list(first.modpacks.all()) == [first_pack]
