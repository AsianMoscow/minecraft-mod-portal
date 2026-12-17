# OPERATIONS.md — один Linux VPS, Docker Compose, релизы

## Организация окружений

На одном Linux VPS работают два изолированных Compose-проекта:

- `portal-prod` — production на `https://portal.example.org` (`compose.prod.yaml`, `.env`, web на `localhost:<prod-port>`, образ `mmp-web:<MMP_IMAGE_TAG>`).
- `portal-dev` — разработка и тесты (`compose.dev.yaml`, `.env.dev`, web на `localhost:<dev-port>`, образ `mmp-web:dev`, БД `mmp_dev`).

У каждого проекта собственные сеть, volume PostgreSQL, файл окружения и тестовые данные. nginx на хосте терминирует HTTPS и проксирует запросы на loopback-порт web. Эксплуатационные реквизиты VPS хранятся в приватной ops-документации вне публичного репозитория.

## Секреты и сеть

- Наружу публикуются только 80/443 (nginx). БД и Redis не публикуют порты на хост.
- Секреты — только в `.env`/`.env.dev` на сервере (`chmod 600`), вне Git. В репозитории — `.env.example` и `.env.dev.example` с заглушками.
- Образы с фиксированными версиями зависимостей (`constraints.txt`, `PIP_CONSTRAINT` в `Dockerfile`); приложение работает под непривилегированным пользователем `app` (UID 10001).

## Конфигурация окружения

Полный шаблон без секретов — `.env.example` (prod) и `.env.dev.example` (dev).

| Переменная | Назначение | Пример (prod) |
|---|---|---|
| `DJANGO_DEBUG` | Режим отладки; в production `0` | `0` |
| `DJANGO_SECRET_KEY` | Секретный ключ Django (обязателен при `DJANGO_DEBUG=0`) | случайная строка |
| `DJANGO_ALLOWED_HOSTS` | Разрешённые Host через запятую | `portal.example.org,127.0.0.1,localhost` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Доверенные origins для CSRF | `https://portal.example.org` |
| `DJANGO_SECURE_COOKIES` | Secure-cookie для сессий/CSRF | `1` |
| `DJANGO_SSL_REDIRECT` | HTTPS в production; nginx передаёт X-Forwarded-Proto | `1` |
| `DJANGO_HSTS_SECONDS` | HSTS | `31536000` |
| `DJANGO_LOG_LEVEL` | Уровень логов | `INFO` |
| `DJANGO_DB_CONN_MAX_AGE` | Время жизни соединения с БД, сек | `60` |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Учётные данные PostgreSQL | `mmp` / `mmp` / секрет |
| `POSTGRES_HOST`, `POSTGRES_PORT` | Адрес БД внутри Compose-сети | `db` / `5432` |
| `REDIS_URL` | Общий Redis URL (резерв под кэш/очереди) | `redis://redis:6379/0` |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | Брокер/результаты Celery | `redis://redis:6379/1`, `/2` |
| `WEB_PORT` | Порт приложения на `127.0.0.1` для nginx | `8001` |
| `MMP_IMAGE_TAG` | Тег образа приложения (`mmp-web:<tag>`) | `git-<full-sha>` |

## Развёртывание production (воспроизводимая процедура)

Выполнять после merge в `develop` (и релизного merge/тега, когда появится релизный цикл). Образ версионируется по Git-коммиту:

```bash
cd <каталог приложения>
set -eo pipefail
unset MMP_IMAGE_TAG
sha=$(git rev-parse HEAD)
tag="git-$sha"
test "$(grep -c '^MMP_IMAGE_TAG=' .env)" = 1
git archive "$sha" | docker build --target prod --label "org.opencontainers.image.revision=$sha" -t "mmp-web:$tag" -
test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "mmp-web:$tag")" = "$sha"
sed -i "s|^MMP_IMAGE_TAG=.*|MMP_IMAGE_TAG=$tag|" .env
docker compose -p portal-prod -f compose.prod.yaml config --images | grep -Fx "mmp-web:$tag"
docker compose -p portal-prod -f compose.prod.yaml up -d --no-build
docker compose -p portal-prod -f compose.prod.yaml exec -T web python manage.py migrate --noinput
docker compose -p portal-prod -f compose.prod.yaml exec -T web python manage.py collectstatic --noinput
docker compose -p portal-prod -f compose.prod.yaml ps
curl -fsS "${PORTAL_URL:?set HTTPS origin}/health/ready"
```

Перед обновлением фиксировать предыдущий `MMP_IMAGE_TAG` (он остаётся в локальном Docker-кэше как `mmp-web:<old-tag>`).

## Откат

```bash
cd <каталог приложения>
docker image ls 'mmp-web'                       # выбрать предыдущий тег
set -eo pipefail
unset MMP_IMAGE_TAG
tag=${OLD_TAG:?Указать сохранённый тег в OLD_TAG}
[[ $tag =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ ]]
docker image inspect -f '{{.Id}}' "mmp-web:$tag"
sed -i "s|^MMP_IMAGE_TAG=.*|MMP_IMAGE_TAG=$tag|" .env
docker compose -p portal-prod -f compose.prod.yaml config --images | grep -Fx "mmp-web:$tag"
docker compose -p portal-prod -f compose.prod.yaml up -d --no-build
curl -fsS "${PORTAL_URL:?set HTTPS origin}/health/ready"
```

Откат кода не откатывает миграции БД: миграции проектировать expand/contract; при рискованных изменениях схемы — отдельный согласованный план восстановления. Запрещены `docker compose down -v`, удаление volume и `--force` без согласования.

## Резервное копирование и восстановление

- Ручной логический бэкап БД: создать новый каталог вне проекта `mkdir -m 700 "$BACKUP_DIR"`, затем `bash scripts/backup.sh "$BACKUP_DIR" -p portal-prod -f compose.prod.yaml`. Архив `backup.sql.gz` (0600) заменяется атомарно после успешного дампа и `gzip -t`. Для сохранения поколений использовать разные каталоги. Владельцы и ACL не переносятся.
- Проверенное восстановление (2026-12-17): дамп prod восстановлен в отдельную scratch-БД внутри контейнера PostgreSQL, проверено число применённых миграций, scratch-БД удалена. Production-БД не затрагивалась.
- Полноценный экспорт данных по кнопке (модуль `backup`) — отдельная будущая задача; до его реализации ручной `pg_dump` + инструкция восстановления.
- Сохранность данных при пересоздании контейнеров проверена: перезапуск контейнера БД в `portal-dev` не теряет записи (PostgreSQL volume).

## Надёжность и наблюдение

- Healthchecks: web — `/health/live`; db — `pg_isready`; redis — `redis-cli ping`; worker/beat — проверка наличия процесса Celery в `/proc` (лёгкая, без внешних вызовов); read-only `/health/ready` проверяет PostgreSQL и Redis и возвращает 503 при отказе.
- Лимиты ресурсов и ротация логов Docker (`json-file`, `max-size`/`max-file`) заданы в обоих compose-файлах.
- Аудит ресурсов (2026-12-17): VPS 1 CPU, ~2 GiB RAM, swap 2G, диск 15 GB (свободно ~4.9 GB после очистки dangling-образов); нагрузка высокая — при росте проекта пересмотреть лимиты/частоту мониторинга или ресурсы VPS.
- JSON-логи приложения выводятся в stdout контейнеров и доступны через `docker compose logs`.

## Эксплуатационные команды

```bash
# статус и логи
docker compose -p portal-prod -f compose.prod.yaml ps
docker compose -p portal-prod -f compose.prod.yaml logs -f web
# проверка конфигурации без запуска
docker compose -p portal-prod -f compose.prod.yaml config -q
# тесты — только в dev
docker compose -p portal-dev -f compose.dev.yaml build web
docker compose -p portal-dev -f compose.dev.yaml run --rm web pytest
docker compose -p portal-dev -f compose.dev.yaml run --rm web ruff check .
docker compose -p portal-dev -f compose.dev.yaml run --rm web python manage.py makemigrations --check --dry-run
```

## Неприкосновенные сервисы VPS

На VPS работают сторонние сервисы вне проекта; их конфигурации и данные не изменять. Изменение портов/сертификатов nginx или остановка чужих сервисов — только по отдельному согласованию владельца.
