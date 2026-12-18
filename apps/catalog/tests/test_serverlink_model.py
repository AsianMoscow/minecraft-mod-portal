import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import Server, ServerLink


def make_server(slug="link-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


def link_data(server, **overrides):
    data = {
        "server": server,
        "link_type": ServerLink.LinkType.WEBSITE,
        "url": "https://example.com/",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_create_serverlink_defaults_and_relation():
    server = make_server()
    link = ServerLink.objects.create(**link_data(server))

    assert link.server == server
    assert list(server.links.all()) == [link]
    assert link.is_official is False
    assert str(link) == f"{server.pk}: website"


@pytest.mark.django_db
def test_serverlink_normalizes_http_url():
    server = make_server()
    link = ServerLink.objects.create(
        **link_data(
            server,
            link_type=ServerLink.LinkType.DISCORD,
            url="  HTTPS://Discord.Example.COM:8443/invite?x=1#top  ",
            is_official=True,
        )
    )
    link.refresh_from_db()

    assert link.link_type == "discord"
    assert link.url == "https://discord.example.com:8443/invite?x=1#top"
    assert link.is_official is True


@pytest.mark.django_db
@pytest.mark.parametrize(
    "link_type",
    ["website", "discord", "telegram", "vk"],
)
def test_serverlink_allows_known_link_types(link_type):
    link = ServerLink.objects.create(**link_data(make_server(), link_type=link_type))
    assert link.link_type == link_type


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "file:///etc/passwd",
        "ftp://example.com/server",
        "//example.com/server",
        "http://",
        "http://user:pass@example.com/server",
        "http://example.com\\@evil.example/server",
        "http://example.com/server link",
        "",
        "   ",
    ],
)
def test_serverlink_rejects_unsafe_or_invalid_url(url):
    link = ServerLink(**link_data(make_server(), url=url))

    with pytest.raises(ValidationError):
        link.full_clean()
    with pytest.raises(ValidationError):
        link.save()
    assert not ServerLink.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("url", ["javascript:alert(1)", "ftp://example.com/", ""])
def test_serverlink_database_rejects_unsafe_url_bypassing_save(url):
    link = ServerLink.objects.create(**link_data(make_server()))

    with pytest.raises(IntegrityError), transaction.atomic():
        ServerLink.objects.filter(pk=link.pk).update(url=url)
    link.refresh_from_db()
    assert link.url == "https://example.com/"


@pytest.mark.django_db
def test_serverlink_database_rejects_unknown_link_type_bypassing_save():
    link = ServerLink.objects.create(**link_data(make_server()))

    with pytest.raises(IntegrityError), transaction.atomic():
        ServerLink.objects.filter(pk=link.pk).update(link_type="other")
    link.refresh_from_db()
    assert link.link_type == "website"


@pytest.mark.django_db
def test_serverlink_isolated_per_server():
    first = make_server("first")
    second = make_server("second")
    first_link = ServerLink.objects.create(**link_data(first, url="https://first.example/"))
    second_link = ServerLink.objects.create(**link_data(second, url="https://first.example/"))

    assert list(first.links.all()) == [first_link]
    assert list(second.links.all()) == [second_link]
