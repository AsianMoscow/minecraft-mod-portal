from django.conf import settings


def test_core_app_is_installed():
    assert "apps.core" in settings.INSTALLED_APPS


def test_time_zone_is_utc():
    assert settings.TIME_ZONE == "UTC"
    assert settings.USE_TZ is True


def test_media_root_can_be_overridden_for_isolated_tests(monkeypatch, tmp_path):
    import importlib

    import config.settings as settings_module

    monkeypatch.setenv("MEDIA_ROOT", str(tmp_path / "media"))
    reloaded = importlib.reload(settings_module)
    try:
        assert str(reloaded.MEDIA_ROOT) == str(tmp_path / "media")
    finally:
        monkeypatch.delenv("MEDIA_ROOT", raising=False)
        importlib.reload(settings_module)
