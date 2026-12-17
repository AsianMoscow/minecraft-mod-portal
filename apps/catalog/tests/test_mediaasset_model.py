import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import MediaAsset, Server


def make_server(slug="media-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


def media_data(server, **overrides):
    data = {
        "server": server,
        "media_type": MediaAsset.MediaType.IMAGE,
        "file_or_external_url": "https://cdn.example.com/screens/one.webp",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_create_mediaasset_defaults_and_relation():
    server = make_server()
    asset = MediaAsset.objects.create(**media_data(server))

    assert asset.server == server
    assert list(server.media_assets.all()) == [asset]
    assert asset.sort_order == 0
    assert asset.attribution is None
    assert str(asset) == f"{server.pk}: image #0"


@pytest.mark.django_db
def test_mediaasset_normalizes_external_url():
    asset = MediaAsset.objects.create(
        **media_data(
            make_server(),
            media_type=MediaAsset.MediaType.VIDEO,
            file_or_external_url="  HTTPS://CDN.Example.COM:8443/clip.mp4?q=1#t=2  ",
            attribution="  Автор ролика  ",
            sort_order=3,
        )
    )
    asset.refresh_from_db()

    assert asset.media_type == "video"
    assert asset.file_or_external_url == "https://cdn.example.com:8443/clip.mp4?q=1#t=2"
    assert asset.attribution == "Автор ролика"
    assert asset.sort_order == 3


@pytest.mark.django_db
def test_mediaasset_empty_attribution_is_null():
    asset = MediaAsset.objects.create(**media_data(make_server(), attribution="   "))
    asset.refresh_from_db()
    assert asset.attribution is None


@pytest.mark.django_db
@pytest.mark.parametrize("media_type", ["image", "video"])
def test_mediaasset_allows_known_media_types(media_type):
    asset = MediaAsset.objects.create(**media_data(make_server(), media_type=media_type))
    assert asset.media_type == media_type


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:image/svg+xml,<svg onload=alert(1)>",
        "file:///etc/passwd",
        "/media/screens/local.webp",
        "../secret.webp",
        "ftp://cdn.example.com/one.png",
        "//cdn.example.com/one.png",
        "https://",
        "https://user:pass@cdn.example.com/one.png",
        "https://cdn.example.com\\@evil.example/one.png",
        "https://cdn.example.com/one.png bad",
        "",
        "   ",
    ],
)
def test_mediaasset_rejects_unsafe_or_invalid_source(url):
    asset = MediaAsset(**media_data(make_server(), file_or_external_url=url))

    with pytest.raises(ValidationError):
        asset.full_clean()
    with pytest.raises(ValidationError):
        asset.save()
    assert not MediaAsset.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "/media/local.png", "ftp://cdn.example.com/one.png", ""],
)
def test_mediaasset_database_rejects_unsafe_source_bypassing_save(url):
    asset = MediaAsset.objects.create(**media_data(make_server()))

    with pytest.raises(IntegrityError), transaction.atomic():
        MediaAsset.objects.filter(pk=asset.pk).update(file_or_external_url=url)
    asset.refresh_from_db()
    assert asset.file_or_external_url == "https://cdn.example.com/screens/one.webp"


@pytest.mark.django_db
def test_mediaasset_database_rejects_unknown_type_bypassing_save():
    asset = MediaAsset.objects.create(**media_data(make_server()))

    with pytest.raises(IntegrityError), transaction.atomic():
        MediaAsset.objects.filter(pk=asset.pk).update(media_type="audio")
    asset.refresh_from_db()
    assert asset.media_type == "image"


@pytest.mark.django_db
def test_mediaasset_rejects_negative_sort_order():
    asset = MediaAsset(**media_data(make_server(), sort_order=-1))

    with pytest.raises(ValidationError):
        asset.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        asset.save()
    assert not MediaAsset.objects.exists()


@pytest.mark.django_db
def test_mediaasset_stable_order_at_equal_sort_order():
    server = make_server()
    first = MediaAsset.objects.create(**media_data(server, sort_order=1))
    second = MediaAsset.objects.create(**media_data(server, sort_order=0))
    third = MediaAsset.objects.create(
        **media_data(server, media_type="video", sort_order=0),
    )
    fourth = MediaAsset.objects.create(**media_data(server, sort_order=1))

    assert list(server.media_assets.all()) == [second, third, first, fourth]
    assert list(MediaAsset.objects.filter(server=server)) == [second, third, first, fourth]


@pytest.mark.django_db
def test_mediaasset_isolated_per_server():
    first_server = make_server("first")
    second_server = make_server("second")
    first_asset = MediaAsset.objects.create(**media_data(first_server, sort_order=2))
    second_asset = MediaAsset.objects.create(**media_data(second_server, sort_order=0))

    assert list(first_server.media_assets.all()) == [first_asset]
    assert list(second_server.media_assets.all()) == [second_asset]
