import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.catalog.models import GameFeature, Server


def make_server(slug="feature-server"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.HIDDEN,
    )


@pytest.mark.django_db
def test_game_feature_saves_and_reads_value_by_server_and_key():
    server = make_server()

    feature = GameFeature.objects.create(server=server, key=" PvP ", value="  разрешён  ")

    feature.refresh_from_db()
    assert feature.key == "pvp"
    assert feature.value == "разрешён"
    assert GameFeature.objects.get(server=server, key="pvp").value == "разрешён"
    assert list(server.game_features.all()) == [feature]


@pytest.mark.django_db
def test_game_feature_keys_do_not_mix_between_servers():
    first = make_server("first")
    second = make_server("second")
    GameFeature.objects.create(server=first, key="economy", value="валюта")
    GameFeature.objects.create(server=second, key="economy", value="бартер")
    GameFeature.objects.create(server=second, key="quests", value="есть")

    assert GameFeature.objects.get(server=first, key="economy").value == "валюта"
    assert list(second.game_features.values_list("key", "value")) == [
        ("economy", "бартер"),
        ("quests", "есть"),
    ]
    assert first.game_features.count() == 1


@pytest.mark.django_db
def test_game_feature_duplicate_key_same_server_rejected():
    server = make_server()
    GameFeature.objects.create(server=server, key="pvp", value="да")
    duplicate = GameFeature(server=server, key=" PVP ", value="нет")

    with pytest.raises(ValidationError):
        duplicate.full_clean()
    with pytest.raises(IntegrityError), transaction.atomic():
        GameFeature.objects.create(server=server, key="pvp", value="нет")
    assert GameFeature.objects.get(server=server, key="pvp").value == "да"


@pytest.mark.django_db
def test_game_feature_rejects_empty_key_or_value():
    server = make_server()
    for kwargs in (
        {"key": "", "value": "да"},
        {"key": "   ", "value": "да"},
        {"key": "x" * 65, "value": "да"},
        {"key": "pv\x00p", "value": "да"},
        {"key": "pvp", "value": ""},
        {"key": "pvp", "value": "   "},
    ):
        feature = GameFeature(server=server, **kwargs)
        with pytest.raises(ValidationError):
            feature.full_clean()
        with pytest.raises(ValidationError):
            feature.save()
    assert not GameFeature.objects.exists()
    valid = GameFeature.objects.create(server=server, key="ok", value="да")
    with pytest.raises(IntegrityError), transaction.atomic():
        GameFeature.objects.filter(pk=valid.pk).update(value="")
