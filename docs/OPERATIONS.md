# OPERATIONS.md — один Linux VPS, Docker Compose, релизы

## REV-12 — заголовки nginx

После merge и согласования сохранить закрытую копию файла сайта вне каталогов nginx.
Только в location приложения перед proxy_pass добавить:

```nginx
proxy_hide_header X-Content-Type-Options;
proxy_hide_header X-Frame-Options;
proxy_hide_header Referrer-Policy;
```

Сохранить серверные add_header always. Выполнить `nginx -t`, затем `systemctl reload nginx`.
GET главной, входа, отсутствующей страницы и CSS админки: 200/200/404/200,
по одному nosniff, DENY и same-origin. Сравнить HSTS с исходным ответом каждого URL
(статика без HSTS), HTTP → HTTPS 301. При ошибке восстановить файл из копии,
повторить проверку конфигурации и плавную перезагрузку.

## Организация окружений

Целевая схема по ADR-0008: разработка ведётся на отдельном dev-хосте, production — на отдельном изолированном VPS. Для разработки не нужен SSH к production.

- `portal-prod` — production на `https://portal.example.org` (`compose.prod.yaml`, `.env`, web на `localhost:<prod-port>`, образ `mmp-web:<MMP_IMAGE_TAG>`) на production VPS.
- `portal-dev` — dev-стенд на dev-хосте (`compose.dev.yaml`, `.env.dev`, web только на `127.0.0.1:8002`, БД `mmp_dev`). Для изолированных проверок без Docker из корня: `bash scripts/check-local.sh apps/core` или без аргументов для полного набора. Нужны `.venv` с dev-зависимостями, PostgreSQL с `pg_virtualenv`, `pg_dump`, `psql` и `redis-server`; при отсутствии системных пакетов допустимы пользовательские обёртки в `PATH`. Изоляция dev-контура от production проверяется `bash scripts/check-dev-isolation.sh` без вывода секретов.

У каждого проекта собственные сеть, volume PostgreSQL, файл окружения и тестовые данные. nginx на production-хосте терминирует HTTPS и проксирует запросы на loopback-порт web. Эксплуатационные реквизиты обоих хостов хранятся в приватной ops-документации вне публичного репозитория.

## Секреты и сеть

- Наружу публикуются только 80/443 (nginx). БД и Redis не публикуют порты на хост.
- Секреты — `.env` только на VPS, `.env.dev` только на локальной машине (`chmod 600`), вне Git. В репозитории — `.env.example` и `.env.dev.example` с заглушками.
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

Только после merge и разрешения владельца. S13 заблокирован: текущий production 0.1.0 без revision label не подходит для этой процедуры. Для первого перехода отдельно подготовить и проверить возврат исходного Compose, окружения и образа по ID. Не присваивать старому образу фиктивный SHA.

Для двух совместимых версий без изменения схемы и статики: из доверенного checkout передать `git -c core.autocrlf=false archive --format=tar "$sha"` (полный SHA) в приватный каталог релизов как `$sha.tar`. Git на сервере не требуется. Для каждой версии один раз из этого каталога:

```bash
set -euo pipefail
umask 077
[[ $sha =~ ^[0-9a-f]{40}$ ]]
mkdir "$sha"
tar -xf "$sha.tar" -C "$sha" compose.prod.yaml
install -m 600 "$RELEASE_ENV" "$sha/.env"
tag="mmp-web:git-$sha"
docker build --target prod --label "org.opencontainers.image.revision=$sha" -t "$tag" - < "$sha.tar"
sum=$(sha256sum "$sha/compose.prod.yaml")
id=$(docker image inspect -f '{{.Id}}' "$tag")
printf '%s %s\n' "${sum%% *}" "$id" > "$sha.manifest"
```

Сохранить оба комплекта. В чистом окружении выполнить `bash scripts/switch.sh portal-prod "$new" "$old"` из корня релизов с проверенной копией скрипта. Проверить readiness и вход; при сбое после начала переключения вручную вернуть прежний комплект. Миграции и collectstatic требуют отдельного плана.

## Откат

```bash
set -euo pipefail
bash scripts/switch.sh portal-prod "$old" "$new"
curl -fsS "${PORTAL_URL:?set HTTPS origin}/health/ready"
```

Откат кода не откатывает миграции БД: миграции проектировать expand/contract; при рискованных изменениях схемы — отдельный согласованный план восстановления. Запрещены `docker compose down -v`, удаление volume и `--force` без согласования.

## Резервное копирование и восстановление

- Ручной логический бэкап БД: создать новый каталог вне проекта `mkdir -m 700 "$BACKUP_DIR"`, затем `bash scripts/backup.sh "$BACKUP_DIR" -p portal-prod -f compose.prod.yaml`. Архив `backup.sql.gz` (0600) заменяется атомарно после успешного дампа и `gzip -t`. Для сохранения поколений использовать разные каталоги. Владельцы и ACL не переносятся.
- REV-04: только изолированный тест, новая пустая БД под другой ролью. `set -eo pipefail`, `gzip -t "$dump"`, затем `gzip -dc "$dump" | psql -X -v ON_ERROR_STOP=1 -U "$role" -d "$db"`. Направить тестовое приложение на эту БД, проверить `python manage.py migrate --check`, маркер через ORM и контрольные суммы пользователей и миграций. При ошибке не использовать частичный результат.
- Полноценный экспорт данных по кнопке (модуль `backup`): `/control/backup/`, кнопка «Скачать все данные»; проверка и восстановление — в `docs/BACKUP_RESTORE.md`.
- S08: в dev после `--force-recreate` изменился ID контейнера БД, том и маркер сохранились.

## Надёжность и наблюдение

- Web — `/health/live`; `/health/ready` проверяет PostgreSQL и Redis (503 при отказе). Production 0.1.0 проверяет процессы Celery; целевой Compose проверяет свежесть тика beat и выполнения задачи worker, стартовый период 150 с. Остановка beat может сделать обе пробы отрицательными.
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
# Тесты — отдельный каталог и окружение по TESTING.md.
```

## Неприкосновенные сервисы VPS

На VPS работают сторонние сервисы вне проекта; их конфигурации и данные не изменять. Изменение портов/сертификатов nginx или остановка чужих сервисов — только по отдельному согласованию владельца.
