from django.conf import settings


def test_core_app_is_installed():
    assert "apps.core" in settings.INSTALLED_APPS


def test_time_zone_is_utc():
    assert settings.TIME_ZONE == "UTC"
    assert settings.USE_TZ is True
