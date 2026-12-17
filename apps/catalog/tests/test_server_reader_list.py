from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.catalog.models import (
    Mod,
    Modpack,
    Server,
    ServerLink,
    ServerMod,
    WipeEvent,
)
from apps.catalog.reader import (
    Paged,
    ServerFilters,
    ServerReader,
    ServerSummary,
    list_servers,
)


def make_server(slug, *, visibility=Server.Visibility.PUBLISHED, **overrides):
    data = {
        "slug": slug,
        "name": f"Сервер {slug}",
        "edition": Server.Edition.JAVA,
        "visibility": visibility,
    }
    data.update(overrides)
    return Server.objects.create(**data)


@pytest.mark.django_db
def test_list_servers_empty_result():
    page = ServerReader.list_servers(None, 1)

    assert page == Paged(
        items=(),
        page=1,
        page_size=20,
        total=0,
        total_pages=0,
        has_previous=False,
        has_next=False,
    )


@pytest.mark.django_db
def test_list_servers_filters_and_returns_enriched_summary():
    now = timezone.now()
    matching = make_server(
        "matching",
        name="Alpha",
        edition=Server.Edition.JAVA,
        minecraft_version=" 1.21.1 ",
    )
    other_edition = make_server(
        "bedrock",
        name="Beta",
        edition=Server.Edition.BEDROCK,
        minecraft_version="1.21.1",
    )
    make_server("other-version", name="Gamma", minecraft_version="1.20.1")
    Modpack.objects.create(server=matching, name="Pack", loader="Fabric")
    Modpack.objects.create(server=other_edition, name="Pack", loader="Forge")
    mod = Mod.objects.create(canonical_name="sodium")
    ServerMod.objects.create(server=matching, mod=mod)
    ServerLink.objects.create(
        server=matching,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://official.example/",
        is_official=True,
    )
    ServerLink.objects.create(
        server=matching,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://unofficial.example/",
        is_official=False,
    )
    WipeEvent.objects.create(
        server=matching,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=now - timedelta(days=10),
    )
    latest = WipeEvent.objects.create(
        server=matching,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=now - timedelta(days=1),
    )
    WipeEvent.objects.create(
        server=matching,
        status=WipeEvent.Status.ANNOUNCED,
        announced_for=now + timedelta(days=1),
    )

    page = list_servers(
        ServerFilters(
            edition=" JAVA ",
            minecraft_version=" 1.21.1 ",
            loader=" fabric ",
            mod="  SODIUM ",
        ),
        page=1,
    )

    assert page.total == 1
    assert page.items == (
        ServerSummary(
            id=matching.pk,
            slug="matching",
            name="Alpha",
            edition="java",
            minecraft_version="1.21.1",
            loader="Fabric",
            status_display_fields=None,
            last_wipe=latest.occurred_at,
            website_url="https://official.example/",
        ),
    )


@pytest.mark.django_db
def test_list_servers_hides_non_public_records_and_excludes_from_total():
    make_server("published")
    make_server("hidden", visibility=Server.Visibility.HIDDEN)
    make_server("archived", visibility=Server.Visibility.ARCHIVED)

    page = list_servers(ServerFilters(), 1)

    assert page.total == 1
    assert [item.slug for item in page.items] == ["published"]


@pytest.mark.django_db
def test_list_servers_filters_by_mod_substring_of_normalized_name_and_loader():
    first = make_server("first")
    second = make_server("second")
    Modpack.objects.create(server=first, name="Fabric pack", loader="Fabric")
    Modpack.objects.create(server=second, name="Neo pack", loader="NeoForge")
    sodium = Mod.objects.create(canonical_name="sodium extra")
    ServerMod.objects.create(server=first, mod=sodium)
    ServerMod.objects.create(
        server=second,
        mod=Mod.objects.create(canonical_name="lithium"),
    )

    assert [s.slug for s in list_servers(ServerFilters(loader="fabric"), 1).items] == ["first"]
    assert [s.slug for s in list_servers(ServerFilters(mod="SODIUM"), 1).items] == ["first"]
    assert list_servers(ServerFilters(mod="missing"), 1).items == ()


@pytest.mark.django_db
def test_list_servers_pagination_boundaries_and_stable_order():
    same_name = [make_server(f"same-{index}", name="Одинаковое имя") for index in range(3)]
    make_server("other", name="Я")

    first = list_servers(ServerFilters(), page=1, page_size=2)
    second = list_servers(ServerFilters(), page=2, page_size=2)
    beyond = list_servers(ServerFilters(), page=3, page_size=2)

    assert first.total == 4
    assert first.total_pages == 2
    assert first.has_previous is False
    assert first.has_next is True
    assert [item.id for item in first.items] == [server.pk for server in same_name[:2]]
    assert second.has_previous is True
    assert second.has_next is False
    assert [item.id for item in second.items] == [
        same_name[2].pk,
        Server.objects.get(slug="other").pk,
    ]
    assert beyond.items == ()
    assert beyond.has_previous is True
    assert beyond.has_next is False
    assert beyond.total == 4


@pytest.mark.django_db
@pytest.mark.parametrize("page", [0, -1, "1", True])
def test_list_servers_rejects_invalid_page(page):
    with pytest.raises(ValidationError):
        list_servers(ServerFilters(), page)


@pytest.mark.django_db
@pytest.mark.parametrize("page_size", [0, 101, "10", False])
def test_list_servers_rejects_invalid_page_size(page_size):
    with pytest.raises(ValidationError):
        list_servers(ServerFilters(), 1, page_size=page_size)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"edition": "console"},
        {"mod": "   "},
        {"mod": "bad\x00mod"},
        {"loader": "x" * 33},
        {"loader": 1},
    ],
)
def test_server_filters_validation(kwargs):
    if kwargs == {"mod": "   "}:
        filters = ServerFilters(**kwargs)
        assert filters.mod is None
    else:
        with pytest.raises(ValidationError):
            ServerFilters(**kwargs)


def test_server_filters_blank_values_are_unset():
    assert ServerFilters(edition=" ", minecraft_version="", loader=" ", mod=" ") == (
        ServerFilters()
    )


@pytest.mark.django_db
def test_list_servers_rejects_non_filters_argument():
    with pytest.raises(ValidationError):
        list_servers({"edition": "java"}, 1)


@pytest.mark.django_db
def test_list_servers_query_count_does_not_grow_with_page_size(django_assert_num_queries):
    servers = [make_server(f"query-{index:02d}") for index in range(10)]
    modpack = Modpack.objects.create(server=servers[0], name="Pack", loader="Fabric")
    mod = Mod.objects.create(canonical_name="sodium")
    for server in servers:
        ServerMod.objects.create(
            server=server,
            modpack=modpack if server == servers[0] else None,
            mod=mod,
        )
        ServerLink.objects.create(
            server=server,
            link_type=ServerLink.LinkType.WEBSITE,
            url="https://official.example/",
            is_official=True,
        )
        WipeEvent.objects.create(
            server=server,
            status=WipeEvent.Status.OCCURRED,
            occurred_at=timezone.now(),
        )

    with django_assert_num_queries(5):
        small = list_servers(ServerFilters(), page=1, page_size=1)
    with django_assert_num_queries(5):
        large = list_servers(ServerFilters(), page=1, page_size=10)

    assert len(small.items) == 1
    assert len(large.items) == 10
