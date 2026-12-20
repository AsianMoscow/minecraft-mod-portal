"""Настройки Django для Minecraft Mod Portal.

Значения читаются из переменных окружения. В production обязательны
DJANGO_SECRET_KEY и DJANGO_DEBUG=0 (см. docs/OPERATIONS.md).
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEBUG = _env_bool("DJANGO_DEBUG", True)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY обязателен при DJANGO_DEBUG=0")
    SECRET_KEY = "dev-insecure-secret-key-change-me"

ALLOWED_HOSTS = _env_list(
    "DJANGO_ALLOWED_HOSTS",
    "localhost,127.0.0.1,mmp.big-black.store",
)

CSRF_TRUSTED_ORIGINS = _env_list(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    "https://mmp.big-black.store" if not DEBUG else "",
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "apps.core",
    "apps.accounts",
    "apps.catalog",
    "apps.audit",
    "apps.backup",
    "apps.monitoring",
    "apps.crawler",
    "apps.moderation",
    "apps.community",
    "apps.knowledge",
    "apps.dashboard",
]

AUTH_USER_MODEL = "accounts.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "mmp"),
        "USER": os.environ.get("POSTGRES_USER", "mmp"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": int(os.environ.get("DJANGO_DB_CONN_MAX_AGE", "60")),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ru-ru"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

LOGIN_URL = "/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/login/"

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", str(BASE_DIR / "media")))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Celery (Redis). Значения задаются окружением; в тестах задачи не уходят в брокер.
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://127.0.0.1:6379/1")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://127.0.0.1:6379/2")
CELERY_TIMEZONE = "UTC"
CELERY_TASK_ALWAYS_EAGER = _env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CRAWLER_TASK_TIMEOUT_SECONDS = int(os.environ.get("CRAWLER_TASK_TIMEOUT_SECONDS", "120"))
CRAWLER_TASK_HARD_TIMEOUT_SECONDS = int(
    os.environ.get("CRAWLER_TASK_HARD_TIMEOUT_SECONDS", "150")
)
CRAWLER_MANUAL_REFRESH_COOLDOWN_SECONDS = int(
    os.environ.get("CRAWLER_MANUAL_REFRESH_COOLDOWN_SECONDS", "600")
)
COMMUNITY_REVIEW_RATE_LIMIT = int(os.environ.get("COMMUNITY_REVIEW_RATE_LIMIT", "5"))
COMMUNITY_REVIEW_RATE_WINDOW_SECONDS = int(
    os.environ.get("COMMUNITY_REVIEW_RATE_WINDOW_SECONDS", "3600")
)
COMMUNITY_REPORT_RATE_LIMIT = int(os.environ.get("COMMUNITY_REPORT_RATE_LIMIT", "10"))
COMMUNITY_REPORT_RATE_WINDOW_SECONDS = int(
    os.environ.get("COMMUNITY_REPORT_RATE_WINDOW_SECONDS", "3600")
)
DASHBOARD_BATCH_MAX_ITEMS = int(os.environ.get("DASHBOARD_BATCH_MAX_ITEMS", "50"))

# Мониторинг: экспоненциальный backoff при повторных сбоях опроса endpoint.
MONITORING_BACKOFF_BASE_SECONDS = int(
    os.environ.get("MONITORING_BACKOFF_BASE_SECONDS", "600")
)
MONITORING_BACKOFF_MAX_SECONDS = int(
    os.environ.get("MONITORING_BACKOFF_MAX_SECONDS", "3600")
)
# Ограничение частоты задач проверки endpoint (Celery rate_limit). Точное
# значение зависит от замера VPS и числа endpoint; default консервативен.
MONITORING_CHECK_RATE_LIMIT = os.environ.get("MONITORING_CHECK_RATE_LIMIT", "12/m")

# HTTPS/безопасность включаются в production через окружение.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = _env_bool("DJANGO_SECURE_COOKIES", not DEBUG)
CSRF_COOKIE_SECURE = _env_bool("DJANGO_SECURE_COOKIES", not DEBUG)
SECURE_SSL_REDIRECT = _env_bool("DJANGO_SSL_REDIRECT", not DEBUG)
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS", "0" if DEBUG else "31536000"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = _env_bool("DJANGO_HSTS_PRELOAD", not DEBUG)
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {
            "()": "config.logging.JsonFormatter",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
        },
    },
    "root": {"handlers": ["console"], "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO")},
}
CELERY_BEAT_SCHEDULER = "config.celery:HealthScheduler"
CELERY_BEAT_SCHEDULE = {
    "worker-progress": {
        "task": "config.celery.worker_probe",
        "schedule": 15,
        "options": {"expires": 25},
    },
    "monitoring-dispatch-due": {
        "task": "monitoring.dispatch_due_endpoints",
        "schedule": 300,
        "options": {"expires": 240},
    },
    "crawler-schedule-due": {
        "task": "crawler.schedule_due",
        "schedule": 300,
        "options": {"expires": 240},
    },
}


BACKUP_STORAGE_ROOT = Path(
    os.environ.get("BACKUP_STORAGE_ROOT", str(BASE_DIR / ".private" / "backups"))
)
BACKUP_DUMP_TIMEOUT_SECONDS = int(os.environ.get("BACKUP_DUMP_TIMEOUT_SECONDS", "300"))
BACKUP_JOB_STALE_SECONDS = int(os.environ.get("BACKUP_JOB_STALE_SECONDS", "3600"))
APP_VERSION = "0.2.0"
