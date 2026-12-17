from unittest.mock import patch

import pytest
from django.test import Client


@pytest.fixture
def client():
    return Client()


def test_live_returns_ok(client):
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_live_rejects_post(client):
    response = client.post("/health/live")
    assert response.status_code == 405


@patch("apps.core.views.health.check_redis", return_value=True)
@patch("apps.core.views.health.check_database", return_value=True)
def test_ready_returns_200_when_all_checks_pass(check_database, check_redis, client):
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": True, "redis": True}}


@patch("apps.core.views.health.check_redis", return_value=False)
@patch("apps.core.views.health.check_database", return_value=True)
def test_ready_returns_503_when_redis_is_down(check_database, check_redis, client):
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["redis"] is False


@patch("apps.core.views.health.check_redis", return_value=True)
@patch("apps.core.views.health.check_database", return_value=False)
def test_ready_returns_503_when_database_is_down(check_database, check_redis, client):
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": False, "redis": True}
