import re
from datetime import timedelta

import pytest
from django.contrib.staticfiles import finders
from django.test import Client
from django.utils import timezone

from apps.catalog.models import (
    Mod,
    Modpack,
    Server,
    ServerLink,
    ServerMod,
    WipeEvent,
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


@pytest.fixture
def client():
    return Client()


@pytest.mark.django_db
def test_catalog_empty_state_returns_200(client):
    response = client.get("/catalog/")

    assert response.status_code == 200
    assert "Серверы не найдены" in response.content.decode()
    assert "Пока нет опубликованных серверов." in response.content.decode()


@pytest.mark.django_db
def test_catalog_requires_get(client):
    assert client.post("/catalog/").status_code == 405


@pytest.mark.django_db
def test_catalog_lists_only_published_and_preserves_get_filters_without_js(client):
    matching = make_server(
        "matching",
        name="Alpha",
        edition=Server.Edition.JAVA,
        minecraft_version="1.21.1",
    )
    other = make_server(
        "other",
        name="Beta",
        edition=Server.Edition.JAVA,
        minecraft_version="1.20.1",
    )
    hidden = make_server(
        "hidden",
        name="Hidden",
        edition=Server.Edition.JAVA,
        minecraft_version="1.21.1",
        visibility=Server.Visibility.HIDDEN,
    )
    archived = make_server(
        "archived",
        name="Archived",
        edition=Server.Edition.JAVA,
        minecraft_version="1.21.1",
        visibility=Server.Visibility.ARCHIVED,
    )
    Modpack.objects.create(server=matching, name="Pack", loader="Fabric")
    Modpack.objects.create(server=other, name="Pack", loader="Forge")
    Modpack.objects.create(server=hidden, name="Pack", loader="Fabric")
    Modpack.objects.create(server=archived, name="Pack", loader="Fabric")
    sodium = Mod.objects.create(canonical_name="sodium")
    for server in (matching, other, hidden, archived):
        ServerMod.objects.create(server=server, mod=sodium)
    ServerLink.objects.create(
        server=matching,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://official.example/",
        is_official=True,
    )
    WipeEvent.objects.create(
        server=matching,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=timezone.now() - timedelta(days=1),
    )

    response = client.get(
        "/catalog/",
        {
            "edition": "java",
            "minecraft_version": "1.21.1",
            "loader": "Fabric",
            "mod": "SODIUM",
        },
    )
    body = response.content.decode()

    assert response.status_code == 200
    assert "Alpha" in body
    assert "https://official.example/" in body
    assert "Beta" not in body
    assert "Hidden" not in body
    assert "Archived" not in body
    assert '<form class="card catalog-filters" method="get" action="/catalog/"' in body
    assert '<option value="java" selected>' in body
    assert 'value="1.21.1"' in body
    assert 'value="Fabric"' in body
    assert 'value="SODIUM"' in body
    assert "onclick=" not in body.lower()
    assert 'src="http://' not in body.lower()
    assert "src='http://" not in body.lower()
    assert 'src="https://' not in body.lower()
    assert "src='https://" not in body.lower()


@pytest.mark.django_db
def test_catalog_escapes_server_and_filter_values(client):
    make_server(
        "xss",
        name='<script>alert("x")</script>',
    )

    list_response = client.get("/catalog/")
    list_body = list_response.content.decode()
    assert list_response.status_code == 200
    assert "<script>alert" not in list_body
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in list_body

    filtered_response = client.get("/catalog/", {"mod": '"><em>'})
    filtered_body = filtered_response.content.decode()
    assert filtered_response.status_code == 200
    assert 'value="&quot;&gt;&lt;em&gt;"' in filtered_body
    assert "<em>" not in filtered_body


@pytest.mark.django_db
def test_catalog_pagination_preserves_filters(client):
    for index in range(1, 22):
        make_server(
            f"server-{index:02d}",
            name=f"Server {index:02d}",
            edition=Server.Edition.JAVA,
        )
    make_server("bedrock", name="Bedrock only", edition=Server.Edition.BEDROCK)

    first = client.get("/catalog/", {"edition": "java"}).content.decode()
    assert "Server 01" in first
    assert "Server 21" not in first
    assert "Bedrock only" not in first
    assert "Найдено: <strong>21</strong>" in first
    assert 'href="?edition=java&amp;page=2"' in first
    assert "Страница 1 из 2" in first

    second = client.get("/catalog/", {"edition": "java", "page": "2"}).content.decode()
    assert "Server 21" in second
    assert "Server 01" not in second
    assert 'href="?edition=java&amp;page=1"' in second
    assert "page=3" not in second
    assert "Страница 2 из 2" in second


@pytest.mark.django_db
def test_catalog_reports_out_of_range_page_without_error(client):
    for index in range(2):
        make_server(f"server-{index}", name=f"Server {index}")

    response = client.get("/catalog/", {"page": "999"})
    body = response.content.decode()

    assert response.status_code == 200
    assert "Серверы не найдены" in body
    assert "запрошенной страницы нет" in body
    assert 'href="?page=1"' in body


@pytest.mark.django_db
def test_catalog_handles_invalid_filter_and_page_values(client):
    make_server("published", name="Published")

    response = client.get("/catalog/", {"edition": "console", "page": "abc"})
    body = response.content.decode()

    assert response.status_code == 200
    assert "Проверьте параметры запроса" in body
    assert "Издание: Неизвестное издание." in body
    assert "Страница: укажите целое положительное число." in body
    assert "Published" in body


@pytest.mark.django_db
def test_catalog_htmx_request_returns_identical_result_ids_and_order_as_get(client):
    gamma = make_server("gamma", name="Gamma", edition=Server.Edition.JAVA)
    alpha = make_server("alpha", name="Alpha", edition=Server.Edition.JAVA)
    beta = make_server("beta", name="Beta", edition=Server.Edition.BEDROCK)
    make_server(
        "hidden",
        name="Hidden",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )

    params = {"edition": "java"}
    full = client.get("/catalog/", params)
    htmx = client.get("/catalog/", params, HTTP_HX_REQUEST="true")
    full_body = full.content.decode()
    htmx_body = htmx.content.decode()
    ids_pattern = re.compile(r'id="server-(\d+)"')

    assert full.status_code == 200
    assert htmx.status_code == 200
    assert "HX-Request" in full.headers["Vary"].split(", ")
    assert "HX-Request" in htmx.headers["Vary"].split(", ")
    assert ids_pattern.findall(full_body) == [str(alpha.pk), str(gamma.pk)]
    assert ids_pattern.findall(htmx_body) == ids_pattern.findall(full_body)
    assert str(beta.pk) not in ids_pattern.findall(htmx_body)
    assert str(beta.pk) not in ids_pattern.findall(full_body)
    assert "Найдено: <strong>2</strong>" in htmx_body
    assert 'id="catalog-results-region"' in htmx_body
    assert "<!doctype" not in htmx_body.lower()
    assert "<html" not in htmx_body.lower()
    assert "<form" not in htmx_body.lower()
    assert "<script" not in htmx_body.lower()


@pytest.mark.django_db
def test_catalog_htmx_pagination_matches_get_and_keeps_keyboard_links(client):
    for index in range(1, 22):
        make_server(f"server-{index:02d}", name=f"Server {index:02d}")

    params = {"page": "2"}
    full = client.get("/catalog/", params)
    htmx = client.get("/catalog/", params, HTTP_HX_REQUEST="true")
    full_body = full.content.decode()
    htmx_body = htmx.content.decode()
    ids_pattern = re.compile(r'id="server-(\d+)"')

    assert htmx.status_code == 200
    assert ids_pattern.findall(htmx_body) == ids_pattern.findall(full_body)
    assert len(ids_pattern.findall(htmx_body)) == 1
    assert 'id="catalog-results-region"' in htmx_body
    assert 'href="?page=1"' in htmx_body
    assert 'rel="prev"' in htmx_body
    assert 'aria-label="Предыдущая страница"' in htmx_body
    assert 'hx-get="?page=1"' in htmx_body
    assert 'hx-push-url="true"' in htmx_body
    assert 'hx-target="#catalog-results-region"' in htmx_body
    assert "page=3" not in htmx_body


@pytest.mark.django_db
def test_catalog_htmx_invalid_page_returns_accessible_partial(client):
    make_server("published", name="Published")

    response = client.get("/catalog/", {"page": "999"}, HTTP_HX_REQUEST="true")
    body = response.content.decode()

    assert response.status_code == 200
    assert "<html" not in body.lower()
    assert 'role="status"' in body
    assert "Серверы не найдены" in body
    assert 'href="?page=1"' in body
    assert 'hx-get="?page=1"' in body


@pytest.mark.django_db
def test_catalog_uses_local_htmx_and_accessible_controls(client):
    for index in range(1, 22):
        make_server(f"server-{index:02d}", name=f"Server {index:02d}")

    response = client.get("/catalog/")
    body = response.content.decode()

    assert response.status_code == 200
    assert '<script src="/static/core/js/htmx.min.js" defer></script>' in body
    assert body.count("<script") == 1
    assert finders.find("core/js/htmx.min.js") is not None
    assert '<form class="card catalog-filters" method="get" action="/catalog/"' in body
    assert 'hx-get="/catalog/"' in body
    assert 'hx-target="#catalog-results-region"' in body
    assert 'hx-swap="outerHTML"' in body
    assert 'hx-push-url="true"' in body
    assert 'hx-disabled-elt="find button[type=\'submit\']"' in body
    assert 'id="catalog-loading"' in body
    assert 'role="status"' in body
    assert 'aria-live="polite"' in body
    for control_id in ("id_edition", "id_minecraft_version", "id_loader", "id_mod"):
        assert f'for="{control_id}"' in body
        assert f'id="{control_id}"' in body
    assert 'type="submit"' in body
    assert ".htmx-indicator { display: none; }" in body
    assert "@media (max-width: 480px)" in body
    assert "grid-template-columns: minmax(0, 1fr);" in body
    assert "overflow-wrap: anywhere" in body


@pytest.mark.django_db
def test_catalog_htmx_post_is_still_rejected(client):
    assert client.post("/catalog/", HTTP_HX_REQUEST="true").status_code == 405
