from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.catalog.models import Endpoint, Server
from apps.catalog.monitoring import STALE_AFTER, get_monitoring_info
from apps.catalog.templatetags.monitoring_charts import monitoring_chart
from apps.monitoring.models import StatusSample


def make_server(slug="monitored"):
    return Server.objects.create(
        slug=slug,
        name=f"Сервер {slug}",
        edition=Server.Edition.JAVA,
        visibility=Server.Visibility.PUBLISHED,
    )


def make_endpoint(server):
    return Endpoint.objects.create(
        server=server,
        hostname="play.example",
        port=25565,
        edition=Server.Edition.JAVA,
        is_primary=True,
    )


def add_sample(endpoint, checked_at, availability="online", **kwargs):
    values = {"checked_at": checked_at, "availability": availability}
    if availability == "online":
        values.setdefault("players_online", 0)
        values.setdefault("players_max", 20)
    values.update(kwargs)
    return StatusSample.objects.create(endpoint=endpoint, **values)


@pytest.fixture
def client():
    return Client()


@pytest.mark.django_db
def test_server_detail_monitoring_online_with_real_samples(client):
    server = make_server()
    endpoint = make_endpoint(server)
    checked = timezone.now() - timedelta(minutes=1)
    add_sample(
        endpoint,
        checked,
        players_online=12,
        players_max=40,
        latency_ms=45,
    )

    response = client.get(f"/servers/{server.slug}/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "В сети" in body
    assert "12 / 40" in body
    assert "45 мс" in body
    assert "Данные устарели" not in body
    assert 'class="server-chart-svg"' in body
    assert 'class="server-chart-bar"' in body
    assert checked.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC") in body


@pytest.mark.django_db
def test_server_detail_monitoring_unknown_stays_empty_without_zero(client):
    server = make_server("unknown")
    make_endpoint(server)

    response = client.get(f"/servers/{server.slug}/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "Текущий статус неизвестен." in body
    assert body.count("Данных пока нет.") == 3
    assert "Данные мониторинга недоступны: сервис опроса ещё не подключён." not in body
    assert '<rect class="server-chart-bar"' not in body
    assert "0 /" not in body


@pytest.mark.django_db
def test_server_detail_monitoring_stale_is_marked(client):
    server = make_server("stale")
    endpoint = make_endpoint(server)
    checked = timezone.now() - timedelta(minutes=20)
    add_sample(endpoint, checked, players_online=5, players_max=20)

    response = client.get(f"/servers/{server.slug}/")
    body = response.content.decode()

    assert response.status_code == 200
    assert "В сети" in body
    assert "Данные устарели" in body
    assert "Последняя проверка была более 15 минут назад" in body
    assert "5 / 20" in body


@pytest.mark.django_db
def test_server_detail_chart_skips_missing_values_without_invented_zero(client, monkeypatch):
    server = make_server("gaps")
    endpoint = make_endpoint(server)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    monkeypatch.setattr("apps.catalog.monitoring.timezone.now", lambda: now)
    add_sample(endpoint, now - timedelta(minutes=20), players_online=10)
    add_sample(endpoint, now - timedelta(minutes=10), availability="offline")
    add_sample(endpoint, now - timedelta(minutes=5), players_online=0)

    response = client.get(f"/servers/{server.slug}/")
    body = response.content.decode()

    assert response.status_code == 200
    info = get_monitoring_info(server.id, now=now)
    chart = monitoring_chart(info.series_24h)
    # В серии 24ч три точки, но столбцов только два: пропуск не нарисован как 0.
    assert len(info.series_24h) == 3
    assert len(chart["bars"]) == 2
    assert all("неизвестно" not in bar["label"] for bar in chart["bars"])
    assert "неизвестно" in body
    assert "server-chart-svg" in body
    assert "server-chart-scroll" in body
    assert 'name="viewport"' in body
    assert "width: 100%; overflow-x: auto" in body


@pytest.mark.django_db
def test_monitoring_adapter_windows_and_stale_flag():
    server = make_server("windows")
    endpoint = make_endpoint(server)
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    add_sample(endpoint, now - timedelta(hours=2), players_online=1)
    add_sample(endpoint, now - timedelta(days=2), players_online=2)
    add_sample(endpoint, now - timedelta(days=10), players_online=3)
    add_sample(endpoint, now - timedelta(days=31), players_online=4)

    info = get_monitoring_info(server.id, now=now)

    assert info is not None
    assert len(info.series_24h) == 1
    assert len(info.series_7d) == 2
    assert len(info.series_30d) == 3
    # Последний замер двухчасовой давности уже считается устаревшим.
    assert info.status is not None
    assert info.status.is_stale is True
    assert STALE_AFTER == timedelta(minutes=15)

    stale = get_monitoring_info(server.id, now=now + timedelta(days=1))
    assert stale is not None
    assert stale.status is not None
    assert stale.status.is_stale is True
    assert stale.series_24h == ()


@pytest.mark.django_db
def test_monitoring_adapter_unknown_server_returns_empty_info():
    info = get_monitoring_info(999999, now=datetime(2026, 12, 17, 12, 0, tzinfo=UTC))

    assert info is not None
    assert info.status is None
    assert info.series_24h == ()
    assert info.series_7d == ()
    assert info.series_30d == ()
