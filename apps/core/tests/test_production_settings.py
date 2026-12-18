import os
import subprocess
import sys


def test_production_environment_sets_secure_cookie_flags():
    env = os.environ.copy()
    env.update(
        {
            "DJANGO_DEBUG": "0",
            "DJANGO_SECRET_KEY": "test-secret-key-for-settings-check-only",
            "DJANGO_SECURE_COOKIES": "1",
            "DJANGO_SSL_REDIRECT": "1",
            "DJANGO_HSTS_SECONDS": "31536000",
            "DJANGO_HSTS_PRELOAD": "1",
            "DJANGO_ALLOWED_HOSTS": "mmp.big-black.store",
            "POSTGRES_PASSWORD": "test-only",
        }
    )
    code = (
        "from django.conf import settings\n"
        "assert settings.DEBUG is False\n"
        "assert settings.SESSION_COOKIE_SECURE is True\n"
        "assert settings.CSRF_COOKIE_SECURE is True\n"
        "assert settings.SESSION_COOKIE_HTTPONLY is True\n"
        "assert settings.SESSION_COOKIE_SAMESITE == 'Lax'\n"
        "assert settings.CSRF_COOKIE_SAMESITE == 'Lax'\n"
        "assert settings.SECURE_SSL_REDIRECT is True\n"
        "assert settings.SECURE_HSTS_SECONDS > 0\n"
        "assert settings.SECURE_HSTS_PRELOAD is True\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=os.getcwd(),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
