# OPERATIONS.md — один Linux VPS, Docker Compose, релизы

## Утверждено

**Один Linux VPS; разработка сразу в целевом окружении.** Чтобы изменения не ломали живой сайт, на том же VPS используются **изолированные Compose-проекты** development и production. Не требуется переносить проект с ноутбука на сервер.

## Предлагаемая организация

```text
/srv/minecraft-portal/
  repo/                   # Git checkout; здесь работают агенты
  env/                    # НЕ в Git: prod.env, dev.env (chmod 600)
  deploy/                 # скрипты деплоя после реализации
  # Docker named volumes: отдельные для portal-prod и portal-dev
```

Пути — предложение, не обязаловка; переносимость поддерживается Compose/env/volumes. Запретить доступ к dev из интернета (VPN/BasicAuth/IP allowlist), не использовать production cookie/keys в dev. На VPS достаточно ресурсов для двух окружений — проверить перед выбором размеров worker.

## Секреты и сеть

Только proxy публикует 80/443. Django/DB/Redis не публикуются наружу. HTTPS и DNS задаются администратором; домен в интервью не определён — не выдумывать. Секреты вне Git, минимальные права файлов, separate database credentials. Опционально выпуск сертификата proxy через ACME.

## Release pipeline

1. Feature → develop с тестами и review.
2. Release branch → dev deployment на том же VPS, миграции и smoke tests.
3. Подтверждение владельца: версия, миграции, риски, возможный простой и откат.
4. Git Flow merge/tag; production deployment version-pinned image/commit, отдельные миграции, readiness checks, переключение proxy при необходимости.
5. Проверка главной, каталога, логина, админки, чтения БД, работы worker/beat, будущего scheduled crawl и status poll.
6. Зафиксировать release/commit, результаты проверок и инструкции отката в HANDOFF/CHANGELOG.

## Принципы отката

Откатить образ проще, чем схему/содержимое БД: проектировать expand/contract миграции. Рискованное изменение данных требует согласованной проверенной ручной копии и downtime/restore-плана. `docker compose down -v` и чистка volume без approval запрещены.

## Надёжность и наблюдение

Healthchecks web/db/redis/worker/beat, рестарт-политики, лимиты памяти/CPU, логирование с ротацией, пространство диска, queue depth, долгие job, Mongo? **Нет**: не добавлять ненужные базы. На начальном этапе необходимы резервные экспортные проверки и оповещение хотя бы в dashboard; внешние Telegram-уведомления только после отдельного решения пользователя.

## Конфигурация окружения (фактические имена переменных)

Полный шаблон без секретов — `.env.example` в корне репозитория. Рабочий `.env` создаётся на сервере вручную (`chmod 600`) и в Git не попадает.

| Переменная | Назначение | Пример (prod) |
|---|---|---|
| `DJANGO_DEBUG` | Режим отладки; в production `0` | `0` |
| `DJANGO_SECRET_KEY` | Секретный ключ Django (обязателен при `DJANGO_DEBUG=0`) | случайная строка |
| `DJANGO_ALLOWED_HOSTS` | Разрешённые Host через запятую | `mmp.big-black.store` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Доверенные origins для CSRF | `https://mmp.big-black.store` |
| `DJANGO_SECURE_COOKIES` | Secure-cookie для сессий/CSRF | `1` |
| `DJANGO_SSL_REDIRECT` | Редирект HTTP→HTTPS на уровне Django (за nginx уже редиректит nginx) | `1` |
| `DJANGO_HSTS_SECONDS` | HSTS | `31536000` |
| `DJANGO_LOG_LEVEL` | Уровень логов | `INFO` |
| `DJANGO_DB_CONN_MAX_AGE` | Время жизни соединения с БД, сек | `60` |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Учётные данные PostgreSQL | `mmp` / `mmp` / секрет |
| `POSTGRES_HOST`, `POSTGRES_PORT` | Адрес БД внутри Compose-сети | `db` / `5432` |
| `REDIS_URL` | Общий Redis URL (резерв под кэш/очереди) | `redis://redis:6379/0` |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Брокер/результаты Celery | `redis://redis:6379/1`, `/2` |
| `WEB_PORT` | Порт приложения на `127.0.0.1` для nginx | `8001` |

Фактическое размещение на VPS: приложение — `/opt/mmp/app`, статика — `/opt/mmp/staticfiles`, медиа — `/opt/mmp/media`, nginx-сайт — `/etc/nginx/sites-available/mmp.big-black.store`, секреты — `/opt/mmp/.env` (вне Git).

## Эксплуатационные команды

Документировать после создания реальных Compose-файлов: `up -d`, `ps`, `logs`, `exec web manage.py migrate`, `collectstatic`, `pytest` в dev, `backup export`, `restore verify`, `rollback`. **Не подставлять вымышленные рабочие команды** в продуктивные инструкции до существования скриптов.
