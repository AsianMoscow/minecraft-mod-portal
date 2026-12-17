from dataclasses import asdict
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.catalog.models import (
    Endpoint,
    Modpack,
    Server,
    ServerLink,
    WipeEvent,
)
from apps.catalog.reader import (
    CONTRACT_VERSION,
    EndpointInfo,
    NotFound,
    ServerReader,
    ServerSummary,
    get_endpoint,
    get_public_version,
    get_server,
)


def make_server(*, visibility, slug="reader-server", **overrides):
    data = {
        "slug": slug,
        "name": f"Сервер {slug}",
        "edition": Server.Edition.JAVA,
        "visibility": visibility,
    }
    data.update(overrides)
    return Server.objects.create(**data)


@pytest.mark.django_db
def test_published_server_without_optional_data_has_unknown_none_not_empty():
    server = make_server(visibility=Server.Visibility.PUBLISHED)

    summary = ServerReader.get_server(server.pk)

    assert summary == ServerSummary(
        id=server.pk,
        slug="reader-server",
        name="Сервер reader-server",
        edition="java",
        minecraft_version=None,
        loader=None,
        status_display_fields=None,
        last_wipe=None,
        website_url=None,
    )
    data = asdict(summary)
    assert data["minecraft_version"] is None
    assert data["status_display_fields"] is None
    assert data["last_wipe"] is None
    assert data["website_url"] is None


@pytest.mark.django_db
def test_published_server_maps_known_data_without_inventing_missing():
    server = make_server(
        visibility=Server.Visibility.PUBLISHED,
        slug="known-data",
        minecraft_version=" 1.21.1 ",
        version=4,
    )
    Modpack.objects.create(server=server, name="Pack", loader="Fabric")
    ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://unofficial.example/",
        is_official=False,
    )
    ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://Official.Example/start",
        is_official=True,
    )
    now = timezone.now()
    WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=now - timedelta(days=30),
    )
    latest = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=now - timedelta(days=5),
    )
    WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.ANNOUNCED,
        announced_for=now + timedelta(days=5),
    )
    WipeEvent.objects.create(server=server, status=WipeEvent.Status.UNKNOWN)

    summary = get_server(server.pk)

    assert summary.minecraft_version == "1.21.1"
    assert summary.loader == "Fabric"
    assert summary.website_url == "https://official.example/start"
    assert summary.last_wipe == latest.occurred_at
    assert summary.last_wipe is not None
    # monitoring.StatusReader отсутствует: неизвестно, а не пустой словарь.
    assert summary.status_display_fields is None


@pytest.mark.django_db
def test_multiple_or_blank_loaders_are_unknown():
    server = make_server(visibility=Server.Visibility.PUBLISHED, minecraft_version="   ")
    Modpack.objects.create(server=server, name="Forge pack", loader="Forge")
    Modpack.objects.create(server=server, name="Fabric pack", loader="Fabric")

    summary = get_server(server.pk)

    assert summary.minecraft_version is None
    assert summary.loader is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "visibility",
    [Server.Visibility.HIDDEN, Server.Visibility.ARCHIVED],
)
def test_hidden_and_archived_server_are_not_found(visibility):
    server = make_server(visibility=visibility, slug=f"not-public-{visibility}")

    with pytest.raises(NotFound):
        ServerReader.get_server(server.pk)
    with pytest.raises(NotFound):
        get_public_version(server.pk)


@pytest.mark.django_db
def test_missing_server_is_not_found():
    with pytest.raises(NotFound):
        ServerReader.get_server(999999)
    with pytest.raises(NotFound):
        get_public_version(999999)


@pytest.mark.django_db
def test_public_version_returns_stored_version_for_published_server():
    server = make_server(visibility=Server.Visibility.PUBLISHED, version=7)

    assert ServerReader.get_public_version(server.pk) == 7


@pytest.mark.django_db
def test_endpoint_prefers_primary_and_keeps_unknown_validation_date():
    server = make_server(visibility=Server.Visibility.PUBLISHED)
    secondary = Endpoint.objects.create(
        server=server,
        hostname="secondary.example",
        port=25565,
        edition="java",
        is_primary=False,
    )
    primary = Endpoint.objects.create(
        server=server,
        hostname="Primary.Example",
        port=25566,
        edition="java",
        is_primary=True,
    )

    info = ServerReader.get_endpoint(server.pk)

    assert info == EndpointInfo(
        id=primary.pk,
        server_id=server.pk,
        hostname="primary.example",
        port=25566,
        edition="java",
        is_primary=True,
        last_validated_at=None,
    )
    assert info.id != secondary.pk
    assert info.last_validated_at is None


@pytest.mark.django_db
def test_endpoint_falls_back_to_lowest_pk_without_primary():
    server = make_server(visibility=Server.Visibility.PUBLISHED)
    first = Endpoint.objects.create(
        server=server, hostname="first.example", port=25565, edition="java"
    )
    Endpoint.objects.create(server=server, hostname="second.example", port=25565, edition="java")

    assert get_endpoint(server.pk).id == first.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    "visibility",
    [Server.Visibility.HIDDEN, Server.Visibility.ARCHIVED],
)
def test_endpoint_of_non_public_server_is_not_found(visibility):
    server = make_server(visibility=visibility, slug=f"endpoint-{visibility}")
    Endpoint.objects.create(server=server, hostname="hidden.example", port=25565, edition="java")

    with pytest.raises(NotFound):
        ServerReader.get_endpoint(server.pk)
    with pytest.raises(NotFound):
        get_endpoint(999999)


@pytest.mark.django_db
def test_published_server_without_endpoint_is_not_found():
    server = make_server(visibility=Server.Visibility.PUBLISHED)

    with pytest.raises(NotFound):
        get_endpoint(server.pk)


def test_reader_contract_namespace_version():
    assert CONTRACT_VERSION == "v1"
    assert ServerReader.version == "v1"
