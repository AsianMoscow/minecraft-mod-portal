import pytest
from django.test import Client

from apps.catalog.models import Endpoint, Mod, Modpack, Server, ServerMod
from apps.catalog.reader import NotFound, ServerReader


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
def test_server_detail_returns_200_with_main_block_and_primary_endpoint(client):
    server = make_server(
        "alpha",
        name="Alpha",
        edition=Server.Edition.BEDROCK,
        minecraft_version="1.21.1",
        description="Описание сервера",
        logo="/static/logo.png",
    )
    Endpoint.objects.create(
        server=server,
        hostname="secondary.example",
        port=25566,
        edition=Server.Edition.JAVA,
        is_primary=False,
    )
    Endpoint.objects.create(
        server=server,
        hostname="primary.example",
        port=25565,
        edition=Server.Edition.JAVA,
        is_primary=True,
    )

    response = client.get("/servers/alpha/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Alpha" in body
    assert "primary.example:25565" in body
    assert "secondary.example" not in body
    assert "1.21.1" in body
    assert "Bedrock" in body
    assert "Описание сервера" in body
    assert '<img class="server-logo" src="/static/logo.png"' in body
    assert 'id="osnovnoe"' in body
    assert "onclick=" not in body.lower()
    assert "<script src=" not in body.lower()


@pytest.mark.django_db
def test_server_detail_formats_ipv6_endpoint_and_escapes_logo_url(client):
    server = make_server(
        "ipv6",
        logo="https://cdn.example/logo.png?x=1&y=2",
    )
    Endpoint.objects.create(
        server=server,
        hostname="2001:db8::1",
        port=25565,
        edition=Server.Edition.JAVA,
        is_primary=True,
    )

    response = client.get("/servers/ipv6/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "[2001:db8::1]:25565" in body
    assert 'src="https://cdn.example/logo.png?x=1&amp;y=2"' in body


@pytest.mark.django_db
def test_server_detail_empty_state_has_no_invented_data(client):
    make_server("empty")

    response = client.get("/servers/empty/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Адрес сервера" in body
    assert "не указано" in body
    assert "Описание не указано." in body
    assert "<img" not in body
    assert "25565" not in body


@pytest.mark.django_db
@pytest.mark.parametrize("visibility", [Server.Visibility.HIDDEN, Server.Visibility.ARCHIVED])
def test_server_detail_hides_non_published_servers(client, visibility):
    make_server("hidden", visibility=visibility)

    response = client.get("/servers/hidden/")

    assert response.status_code == 404


@pytest.mark.django_db
def test_server_detail_missing_returns_404_and_post_requires_get(client):
    assert client.get("/servers/missing/").status_code == 404
    make_server("alpha")
    assert client.post("/servers/alpha/").status_code == 405


@pytest.mark.django_db
def test_server_detail_escapes_name_and_description(client):
    make_server(
        "xss",
        name='<script>alert("x")</script>',
        description="<b>bad</b>",
    )

    response = client.get("/servers/xss/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "<script>alert" not in body
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in body
    assert "<b>bad</b>" not in body
    assert "&lt;b&gt;bad&lt;/b&gt;" in body


@pytest.mark.django_db
@pytest.mark.parametrize(
    "logo",
    [
        "javascript:alert(1)",
        "data:image/svg+xml,<svg onload=alert(1)>",
        "//evil.example/logo.png",
        "/static/../secret.png",
        "https://user:pass@example.com/logo.png",
    ],
)
def test_server_detail_does_not_render_unsafe_logo(client, logo):
    make_server("unsafe", logo=logo)

    response = client.get("/servers/unsafe/")

    assert response.status_code == 200
    assert "<img" not in response.content.decode()


@pytest.mark.django_db
def test_server_detail_reader_contract():
    server = make_server(
        "reader",
        minecraft_version=" 1.20.1 ",
        description="  ",
        logo="javascript:alert(1)",
    )

    detail = ServerReader.get_server_detail("reader")

    assert detail.id == server.id
    assert detail.minecraft_version == "1.20.1"
    assert detail.description is None
    assert detail.logo_url is None
    assert detail.endpoint is None
    assert detail.modpacks == ()
    assert detail.mods == ()
    with pytest.raises(NotFound):
        ServerReader.get_server_detail("missing")


@pytest.mark.django_db
def test_server_detail_mods_and_builds_block_with_data(client):
    server = make_server("modded")
    pack = Modpack.objects.create(
        server=server,
        name="Fabric Pack",
        loader="Fabric",
        loader_version="0.16.0",
        version="2.1",
        download_url="https://example.com/pack?x=1&y=2",
    )
    Modpack.objects.create(server=server, name="Neo Pack", loader="NeoForge")
    zeta = Mod.objects.create(canonical_name="zeta mod")
    alpha = Mod.objects.create(canonical_name="alpha mod")
    ServerMod.objects.create(
        server=server,
        modpack=pack,
        mod=zeta,
        mod_version="0.6.1",
    )
    ServerMod.objects.create(server=server, mod=alpha)
    other = make_server("other")
    other_mod = Mod.objects.create(canonical_name="other server secret mod")
    ServerMod.objects.create(server=other, mod=other_mod)

    response = client.get("/servers/modded/")
    body = response.content.decode()

    assert response.status_code == 200
    assert 'id="modi-i-sborki"' in body
    assert "Моды и сборки" in body
    assert "Fabric Pack" in body
    assert "Fabric" in body
    assert "NeoForge" in body
    assert "0.16.0" in body
    assert "2.1" in body
    assert 'href="https://example.com/pack?x=1&amp;y=2"' in body
    assert "alpha mod" in body
    assert "zeta mod" in body
    assert "0.6.1" in body
    assert "Сборка: Fabric Pack" in body
    assert "Без привязки к сборке" in body
    assert body.index("alpha mod") < body.index("zeta mod")
    assert "other server secret mod" not in body
    assert "noopener noreferrer" in body

    detail = ServerReader.get_server_detail("modded")
    assert [item.name for item in detail.modpacks] == ["Fabric Pack", "Neo Pack"]
    assert detail.modpacks[0].download_url == "https://example.com/pack?x=1&y=2"
    assert [(item.canonical_name, item.mod_version) for item in detail.mods] == [
        ("alpha mod", None),
        ("zeta mod", "0.6.1"),
    ]


@pytest.mark.django_db
def test_server_detail_mods_empty_states_differ(client):
    with_pack = make_server("with-pack")
    Modpack.objects.create(server=with_pack, name="Pack", loader="Fabric")
    make_server("no-mod-data")

    with_pack_body = client.get("/servers/with-pack/").content.decode()
    no_data_body = client.get("/servers/no-mod-data/").content.decode()

    assert "Список модов пуст." in with_pack_body
    assert "Данные о модах не заполнены." not in with_pack_body
    assert "Сборки модов не указаны." in no_data_body
    assert "Данные о модах не заполнены." in no_data_body
    assert "Список модов пуст." not in no_data_body


@pytest.mark.django_db
def test_server_detail_mods_escape_and_hide_unsafe_download_url(client):
    server = make_server("unsafe-mods")
    pack = Modpack.objects.create(
        server=server,
        name="<b>Pack</b>",
        loader="Fabric&Co",
        download_url="https://example.com/ok.zip",
    )
    Modpack.objects.filter(pk=pack.pk).update(
        download_url="https://user:pass@example.com/pack.zip"
    )
    mod = Mod.objects.create(canonical_name="<script>Sodium</script>")
    ServerMod.objects.create(server=server, modpack=pack, mod=mod, mod_version="<b>1</b>")

    response = client.get("/servers/unsafe-mods/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "<b>Pack</b>" not in body
    assert "&lt;b&gt;Pack&lt;/b&gt;" in body
    assert "Fabric&amp;Co" in body
    assert "<script>sodium</script>" not in body
    assert "&lt;script&gt;sodium&lt;/script&gt;" in body
    assert "&lt;b&gt;1&lt;/b&gt;" in body
    assert "user:pass@" not in body
    detail = ServerReader.get_server_detail("unsafe-mods")
    assert detail.modpacks[0].download_url is None
