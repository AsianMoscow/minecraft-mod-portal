from datetime import UTC, datetime

import pytest
from django.test import Client

from apps.catalog.models import (
    Endpoint,
    GameFeature,
    MediaAsset,
    Mod,
    Modpack,
    Server,
    ServerLink,
    ServerMod,
    WipeEvent,
)
from apps.catalog.reader import (
    MonitoringInfo,
    NotFound,
    ServerReader,
    StatusInfo,
    StatusPoint,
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


@pytest.mark.django_db
def test_server_detail_wipes_block_shows_history_last_and_confirmed_next(client):
    server = make_server("wipes")
    older = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=datetime(2026, 1, 10, 12, 0, tzinfo=UTC),
        wipe_type="Полный",
        note="Первый вайп",
    )
    latest = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=datetime(2026, 2, 10, 12, 0, tzinfo=UTC),
        wipe_type="Модовый",
        note="Второй вайп",
        source_ref="https://example.com/wipe?x=1&y=2",
    )
    later_announced = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.ANNOUNCED,
        announced_for=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        wipe_type="Летний",
    )
    next_announced = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.ANNOUNCED,
        announced_for=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        wipe_type="Весенний",
    )
    unknown = WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.UNKNOWN,
        wipe_type="Неизвестный",
        note="Дата не подтверждена",
    )

    response = client.get("/servers/wipes/")
    body = response.content.decode()

    assert response.status_code == 200
    assert 'id="vaipy"' in body
    assert "Вайпы" in body
    assert "Последний вайп" in body
    assert "Модовый" in body
    assert "2026-02-10 12:00 UTC" in body
    assert "Второй вайп" in body
    assert "Следующий вайп" in body
    assert "Весенний" in body
    assert "2026-04-01 12:00 UTC" in body
    assert "Летний" in body
    assert "2026-05-01 12:00 UTC" in body
    assert "История вайпов" in body
    assert "Прошедший" in body
    assert "Объявленный" in body
    assert "Неизвестный" in body
    assert "дата неизвестна" in body
    assert "Первый вайп" in body
    assert "Источник: https://example.com/wipe?x=1&amp;y=2" in body
    assert "Изменения модпака" in body
    assert "Данные об изменениях модпака не заполнены." in body

    detail = ServerReader.get_server_detail("wipes")
    assert detail.last_wipe is not None and detail.last_wipe.id == latest.id
    assert detail.next_wipe is not None and detail.next_wipe.id == next_announced.id
    assert [wipe.id for wipe in detail.wipes] == [
        latest.id,
        older.id,
        later_announced.id,
        next_announced.id,
        unknown.id,
    ]


@pytest.mark.django_db
def test_server_detail_wipes_empty_state_has_no_invented_dates(client):
    make_server("no-wipes")

    response = client.get("/servers/no-wipes/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Подтверждённых прошедших вайпов нет." in body
    assert "Подтверждённых анонсов следующего вайпа нет." in body
    assert "Данные о вайпах не заполнены." in body
    assert " UTC" not in body

    detail = ServerReader.get_server_detail("no-wipes")
    assert detail.wipes == ()
    assert detail.last_wipe is None
    assert detail.next_wipe is None


@pytest.mark.django_db
def test_server_detail_wipes_unknown_is_not_last_or_next_and_other_server_isolated(client):
    server = make_server("only-unknown")
    WipeEvent.objects.create(server=server, status=WipeEvent.Status.UNKNOWN)
    other = make_server("other-wipes")
    WipeEvent.objects.create(
        server=other,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=datetime(2026, 3, 1, 12, 0, tzinfo=UTC),
        wipe_type="Чужой",
    )

    response = client.get("/servers/only-unknown/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Подтверждённых прошедших вайпов нет." in body
    assert "Подтверждённых анонсов следующего вайпа нет." in body
    assert "Чужой" not in body
    date_text = "2026-03-01 12:00 UTC"
    assert date_text not in body
    detail = ServerReader.get_server_detail("only-unknown")
    assert detail.last_wipe is None
    assert detail.next_wipe is None
    assert len(detail.wipes) == 1


@pytest.mark.django_db
def test_server_detail_wipes_escape_fields_and_source(client):
    server = make_server("unsafe-wipes")
    WipeEvent.objects.create(
        server=server,
        status=WipeEvent.Status.OCCURRED,
        occurred_at=datetime(2026, 2, 10, 12, 0, tzinfo=UTC),
        wipe_type="<b>Тип</b>",
        note="<script>alert('x')</script>",
        source_ref="<img src=x onerror=alert(1)>",
    )

    response = client.get("/servers/unsafe-wipes/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "<b>Тип</b>" not in body
    assert "&lt;b&gt;Тип&lt;/b&gt;" in body
    assert "<script>alert('x')</script>" not in body
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;" in body
    assert "<img src=x" not in body
    assert "&lt;img src=x onerror=alert(1)&gt;" in body


@pytest.mark.django_db
def test_server_detail_monitoring_empty_state_is_honest(client):
    make_server("no-monitoring")

    response = client.get("/servers/no-monitoring/")
    body = response.content.decode()

    assert response.status_code == 200
    assert 'id="monitoring"' in body
    assert "Мониторинг" in body
    assert "Текущий статус неизвестен." in body
    assert "Онлайн за 24 часа" in body
    assert "Онлайн за 7 дней" in body
    assert "Онлайн за 30 дней" in body
    assert body.count("Данных пока нет.") == 3
    assert "В сети" not in body
    assert "Не в сети" not in body
    assert "0 /" not in body

    detail = ServerReader.get_server_detail("no-monitoring")
    assert detail.monitoring is None


@pytest.mark.django_db
def test_server_detail_features_block_and_empty_state(client):
    make_server("no-features").save()
    empty_body = client.get("/servers/no-features/").content.decode()
    assert 'id="osobennosti"' in empty_body
    assert "Особенности" in empty_body
    assert "Особенности сервера: нет данных." in empty_body

    server = make_server("features")
    GameFeature.objects.create(server=server, key="PvP", value="Разрешён")
    GameFeature.objects.create(server=server, key="Экономика", value="<script>alert(1)</script>")
    other = make_server("other-features")
    GameFeature.objects.create(server=other, key="Чужая", value="Секрет")

    response = client.get("/servers/features/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "pvp" in body
    assert "Разрешён" in body
    assert "экономика" in body
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "Чужая" not in body
    assert body.index("pvp") < body.index("экономика")
    detail = ServerReader.get_server_detail("features")
    assert [(f.key, f.value) for f in detail.features] == [
        ("pvp", "Разрешён"),
        ("экономика", "<script>alert(1)</script>"),
    ]


@pytest.mark.django_db
def test_server_detail_media_and_links_order_types_and_empty_state(client):
    make_server("no-media").save()
    empty_body = client.get("/servers/no-media/").content.decode()
    assert 'id="media"' in empty_body
    assert "Медиа: нет данных." in empty_body
    assert "Ссылки: нет данных." in empty_body

    server = make_server("media")
    MediaAsset.objects.create(
        server=server,
        media_type=MediaAsset.MediaType.IMAGE,
        file_or_external_url="https://cdn.example/second.png",
        attribution="<b>Автор</b>",
        sort_order=2,
    )
    MediaAsset.objects.create(
        server=server,
        media_type=MediaAsset.MediaType.VIDEO,
        file_or_external_url="https://video.example/watch?v=1&t=2",
        sort_order=1,
    )
    MediaAsset.objects.create(
        server=server,
        media_type=MediaAsset.MediaType.IMAGE,
        file_or_external_url="https://cdn.example/first.png?x=1&y=2",
        sort_order=0,
    )
    ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://example.com/?a=1&b=2",
        is_official=True,
    )
    ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.DISCORD,
        url="https://discord.example/invite",
    )
    ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.TELEGRAM,
        url="https://t.me/example",
    )
    other = make_server("other-media")
    MediaAsset.objects.create(
        server=other,
        media_type=MediaAsset.MediaType.IMAGE,
        file_or_external_url="https://cdn.example/other.png",
    )
    ServerLink.objects.create(
        server=other,
        link_type=ServerLink.LinkType.VK,
        url="https://vk.example/other",
    )

    response = client.get("/servers/media/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Изображение" in body and "Видео" in body
    assert 'src="https://cdn.example/first.png?x=1&amp;y=2"' in body
    assert 'href="https://video.example/watch?v=1&amp;t=2"' in body
    assert "&lt;b&gt;Автор&lt;/b&gt;" in body
    assert "<b>Автор</b>" not in body
    assert body.index("first.png") < body.index("video.example") < body.index("second.png")
    assert "Сайт" in body and "Discord" in body and "Telegram" in body
    assert 'href="https://example.com/?a=1&amp;b=2"' in body
    assert "Официальная" in body
    assert "noopener noreferrer" in body
    assert "other.png" not in body
    assert "vk.example/other" not in body
    detail = ServerReader.get_server_detail("media")
    assert [(m.media_type, m.url) for m in detail.media] == [
        ("image", "https://cdn.example/first.png?x=1&y=2"),
        ("video", "https://video.example/watch?v=1&t=2"),
        ("image", "https://cdn.example/second.png"),
    ]
    assert [link.link_type for link in detail.links] == ["discord", "telegram", "website"]


@pytest.mark.django_db
def test_server_detail_hides_unsafe_media_and_links(client):
    server = make_server("unsafe-media")
    MediaAsset.objects.create(
        server=server,
        media_type=MediaAsset.MediaType.IMAGE,
        file_or_external_url="https://cdn.example/ok.png",
    )
    unsafe_asset = MediaAsset.objects.create(
        server=server,
        media_type=MediaAsset.MediaType.VIDEO,
        file_or_external_url="https://video.example/ok",
    )
    MediaAsset.objects.filter(pk=unsafe_asset.pk).update(
        file_or_external_url="https://user:pass@video.example/secret"
    )
    ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.WEBSITE,
        url="https://example.com/ok",
    )
    unsafe_link = ServerLink.objects.create(
        server=server,
        link_type=ServerLink.LinkType.VK,
        url="https://vk.example/ok",
    )
    ServerLink.objects.filter(pk=unsafe_link.pk).update(
        url="https://user:pass@vk.example/secret"
    )

    response = client.get("/servers/unsafe-media/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "ok.png" in body
    assert "example.com/ok" in body
    assert "user:pass@" not in body
    assert "video.example/secret" not in body
    assert "vk.example/secret" not in body
    detail = ServerReader.get_server_detail("unsafe-media")
    assert len(detail.media) == 1
    assert [link.link_type for link in detail.links] == ["website"]


@pytest.mark.django_db
def test_server_detail_community_block_is_honest_placeholder(client):
    make_server("community")

    response = client.get("/servers/community/")
    body = response.content.decode()

    assert response.status_code == 200
    assert 'id="soobshchestvo"' in body
    assert "Сообщество" in body
    assert "Раздел ещё не подключён: данные сообщества отсутствуют." in body
    for heading in ("Оценки и отзывы", "Комментарии", "Жалобы", "История модерации"):
        assert heading in body
    assert "Отзывов пока нет" in body
    assert "Комментариев пока нет" in body
    assert "Жалоб пока нет" in body
    assert "История модерации отсутствует" in body
    assert "★" not in body
    assert "0 / 5" not in body
    assert "рейтинг" not in body.lower()


@pytest.mark.django_db
def test_server_detail_sources_block_is_honest_placeholder(client):
    make_server("sources")

    response = client.get("/servers/sources/")
    body = response.content.decode()

    assert response.status_code == 200
    assert 'id="istochniki"' in body
    assert "Источники" in body
    assert "Изменения веб-паука: нет данных." in body
    assert "Ссылка-источник: нет данных." in body
    assert "Даты обнаружения и одобрения: нет данных." in body


@pytest.mark.django_db
def test_server_detail_all_eight_sections_no_js(client):
    make_server("all-sections")

    response = client.get("/servers/all-sections/")
    body = response.content.decode()

    assert response.status_code == 200
    section_ids = (
        "osnovnoe",
        "modi-i-sborki",
        "vaipy",
        "monitoring",
        "media",
        "osobennosti",
        "soobshchestvo",
        "istochniki",
    )
    positions = [body.index(f'id="{section_id}"') for section_id in section_ids]
    assert positions == sorted(positions)
    assert "<script" not in body.lower()
    assert "onclick=" not in body.lower()
    assert "hx-" not in body.lower()


@pytest.mark.django_db
def test_server_detail_monitoring_filled_status_and_series(client, monkeypatch):
    server = make_server("monitored")
    checked = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    point = StatusPoint(
        checked_at=datetime(2026, 12, 17, 9, 55, tzinfo=UTC),
        players_online=12,
        players_max=40,
    )
    monitoring = MonitoringInfo(
        status=StatusInfo(
            server_id=server.id,
            checked_at=checked,
            availability="online",
            players_online=12,
            players_max=40,
            latency_ms=45,
            error_code=None,
        ),
        series_24h=(point,),
        series_7d=(),
        series_30d=None,
    )
    calls = []

    def fake_monitoring(server_id):
        calls.append(server_id)
        return monitoring

    monkeypatch.setattr("apps.catalog.views.get_monitoring_info", fake_monitoring)

    response = client.get("/servers/monitored/")
    body = response.content.decode()

    assert response.status_code == 200
    assert calls == [server.id]
    assert "В сети" in body
    assert "2026-12-17 10:00 UTC" in body
    assert "12 / 40" in body
    assert "45 мс" in body
    assert "Онлайн за 24 часа: игроки онлайн" in body
    assert "Онлайн за 7 дней: игроки онлайн" not in body
    assert "Данных пока нет." in body
    assert "Онлайн за 30 дней" in body
    assert body.count("Данные недоступны.") == 1


@pytest.mark.django_db
def test_server_detail_monitoring_unknown_counts_and_escapes(client, monkeypatch):
    server = make_server("monitoring-unsafe")
    monitoring = MonitoringInfo(
        status=StatusInfo(
            server_id=server.id,
            checked_at=datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
            availability="error<script>",
            players_online=None,
            players_max=None,
            latency_ms=None,
            error_code="<b>timeout</b>",
        ),
        series_24h=None,
        series_7d=None,
        series_30d=None,
    )
    monkeypatch.setattr(
        "apps.catalog.views.get_monitoring_info",
        lambda _server_id: monitoring,
    )

    response = client.get("/servers/monitoring-unsafe/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Статус неизвестен" in body
    assert "неизвестно" in body
    assert "0 /" not in body
    assert "<script>" not in body
    assert "<b>timeout</b>" not in body
    assert "&lt;b&gt;timeout&lt;/b&gt;" in body
    assert body.count("Данные недоступны.") == 3
