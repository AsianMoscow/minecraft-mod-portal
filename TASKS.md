# TASKS.md — атомарный backlog для ИИ-агентов

## PRODUCTION-HOT — единый production-сервер (20.12.2026)

Владелец вывел старые серверы (`poland2` удалён физически, старый production и `fix-vpn` очищены от проекта) и постановил работать **только с единым production-сервером «Minecraft-Mod-Portal» «на горячую»**: отдельной dev-архитектуры нет (ADR-0009). Разделы MVP/VPS/MIGRATE/LOCAL ниже — исторический контекст.

| ID | MODEL | PRIORITY | После | Модуль / результат и приёмка | Проверка | Статус |
|---|---|---|---|---|---|---|
| PH-01 | STRONG | P0 | решение владельца | deploy: подготовить новый сервер `Minecraft-Mod-Portal` (Debian 13, 1 CPU / 2 GB / 40 GB, Docker Compose, Caddy, UFW) и развернуть чистый production `0.2.0` (`portal-prod`: db/redis/web/worker/beat) из коммита `a1dc275` | Образ `mmp-web:git-a1dc2751661599b235fcdea8001ed676d709df0b`; миграции и `collectstatic` (129 файлов) OK; 5 контейнеров healthy; `curl` smoke `/`, `/catalog/`, `/login/`, `/django-admin/login/`, `/sitemap.xml`, `/static/admin/css/base.css`, `/health/live`, `/health/ready` — 200, `/control/` — 403, `/servers/nonexistent/` — 404; вход `admin` POST `/login/` → 302, `/control/` и `/django-admin/` → 200; DNS `mmp.big-black.store` указывает на новый сервер, HTTPS валиден; пароль только в root-only файле на сервере, в чат не выводился | DONE (20.12.2026) |
| PH-02 | STRONG | P0 | PH-01 | docs: зафиксировать режим «только production на горячую», заменить ADR-0008 на ADR-0009, удалить dev-артефакты и обновить AGENTS/ARCHITECTURE/README/OPERATIONS/WORKFLOW/TESTING/HANDOFF/TASKS | `git diff --check`, secret scan; `git grep` не находит действующих инструкций `portal-dev`/dev-хоста; ADR-0009 на месте | DONE (20.12.2026) |
| PH-03a | STRONG | P1 | PH-01 | security: сменить стартовый пароль `admin` на новый случайный, заменить `/root/mmp-admin-initial-password.txt` (0600), проверить вход старым и новым паролем без вывода пароля в чат/логи | `manage.py shell` set_password → `password_updated`; старый пароль POST `/login/` → 200 (отклонён), новый → 302 `/control/` и GET `/control/` → 200; файл 0600 (35 байт) | DONE (20.12.2026) |
| PH-03b | STRONG | P1 | PH-01 | ops: проверить ручной backup — `scripts/backup.sh` и `/control/backup/` (Celery-задание), SHA256/манифест архива, восстановление на временной БД без изменения production, admin-only скачивание | `backup.sql.gz` 14199 байт, `gzip -t` OK, SHA256 `dac5e30b…`; restore temp DB: 0 ошибок, `accounts_user=1`, `django_migrations=43`, `catalog_server=0`, admin суперпользователь=1, временная БД удалена; UI backup: `/control/backup/` 200, POST export → 202 job #1 ready, download 200 (14821 байт), manifest v1 app 0.2.0 files=1 SHA256 OK, guest download 403 | DONE (20.12.2026) |
| PH-03c | STRONG | P1 | PH-01 | content: наполнить каталог реальными данными владельца (серверы, версии, моды, вайпы, ссылки; не выдумывать), затем проверить публичные страницы и backup с данными | DONE (20.12.2026): PH-04 наполнил каталог 7 published-серверами LoliLand (227 модов, 7 вайпов `2026-10-17`, описания, версии 1.7.10), публичный smoke всех 7 `/servers/<slug>/` — 200; backup `/opt/mmp/backups/ph03c-20261220112831/backup.sql.gz` (99045 байт, `gzip -t` OK, SHA256 `bb656f16efc065727375006f0a0e049df7b3b1d8d0a6b9b0cf46336b23ae1456`), restore на временную БД без ошибок: `catalog_server=7`, `published=7`, `catalog_servermod=227`, `catalog_wipeevent=7`, `accounts_user=1`, `django_migrations=43`, `moderation_changeproposal=75`, `accepted=41` — совпало с production; временная БД удалена | DONE (20.12.2026) |
| PH-04a | STRONG | P0 | решение владельца | test/fixtures: офлайн-фикстуры публичных страниц `loliland.ru` (2 карточки серверов и новость вайпа) для адаптера веб-паука | Файлы в `apps/crawler/tests/fixtures/loliland/`: `server_hitech.html`, `server_poke_storm.html`, `news_wipe_autumn_2026.html`; тесты не обращаются к сети | DONE (20.12.2026) |
| PH-04b | STRONG | P0 | PH-04a | crawler: адаптер `loliland.ru` — разбор Nuxt payload, извлечение `name`, `minecraft_version`, `description`, `gameplay.category`, `gameplay.pvp`, `mods.list` (корневые моды и аддоны без дублей), `wipe.last` из новости вайпа; диспетчер в `default_runner` | `apps/crawler/tests/test_loliland.py` + весь `apps/crawler`: **127 passed** (локальный временный PostgreSQL, без production env/сети); Ruff OK; факты не меняют каталог до модерации | DONE (20.12.2026) |
| PH-04c | STRONG | P0 | PH-04b, деплой на production | production: создать через админку 7 hidden-каркасов серверов `loliland.ru` (`dark-galaxy`, `hitech`, `magic-rpg`, `poke-storm`, `techno-magic-rpg`, `techno-magic-sky`, `ultra-tech`) с названиями и `edition=java` | Созданы 7 hidden `catalog_server` через `catalog.editor.create_server` с аудитом; публично не видны до модерации | DONE (20.12.2026) |
| PH-04d | STRONG | P0 | PH-04c | crawler/moderation: одобренные `CrawlSource` для 7 страниц серверов и страницы новости вайпа, ручной обход; факты `DiscoveredFact` и `pending`-предложения без изменения каталога | 14 одобренных источников (7 server-страниц + 7 новостей `wipe-autumn-2026`), 14 `CrawlRun` succeeded, 269 `DiscoveredFact`, 41 `pending`-предложение; `robots_state=allowed` у всех; каталог до решений не менялся | DONE (20.12.2026) |
| PH-04e | STRONG | P0 | PH-04d | moderation: принять предложения по 7 серверам (описания, версии, моды, особенности, вайпы), опубликовать карточки | 7 карточек `published`; 41 предложение принято (по одному полю; 34 промежуточных отклонены как superseded и перепредложены на актуальной версии), `pending=0/conflicted=0`; 227 связей модов, 7 вайпов (2026-10-17), описания/версии 1.7.10; `/servers/<slug>/` — 200 для всех 7, в `/catalog/` все 7 названий, моды и дата вайпа видны | DONE (20.12.2026) |
| PH-04f | STRONG | P1 | PH-04e | docs/ops: обновить CHANGELOG/HANDOFF/документацию адаптера, зафиксировать hot-деплой и smoke | Production hot-деплой `mmp-web:git-3e95781bc669cb8336ea8587b537529041d4688b` (revision `3e95781`), web/worker/beat пересозданы, код в `/opt/mmp/app`; коммиты и push, документы актуальны | DONE (20.12.2026) |

## MVP — минимально рабочий production на VPS (18.12.2026, история)

Согласовано владельцем: цель — VPS (Docker уже есть, развёрнут `0.1.0`), обязательный объём — каталог + карточки + мониторинг и админка серверов/модерации; гейт — целевые тесты MVP-модулей и smoke (полный регресс и Playwright E2E вне гейта). Один шаг — один проверенный коммит; production `0.1.0` не менять до отдельного согласования деплоя; `MIGRATE-TO-RPI.md` не трогать.

| ID | MODEL | PRIORITY | После | Модуль / результат и приёмка | Проверка | Статус |
|---|---|---|---|---|---|---|
| MVP-01 | STRONG | P0 | решение владельца | test/monitoring: целевой гейт MVP-модулей на Pi; исправить регрессию `monitoring.reader.overview` после AUD-03.4 (число запросов KPI зависело от наличия опубликованных серверов) без ослабления теста | `bash scripts/check-local.sh apps/catalog apps/monitoring apps/dashboard apps/moderation apps/audit apps/core apps/accounts --tb=short` — **632 passed in 347.72s**; focused `apps/dashboard/tests/test_kpi.py apps/monitoring` — 89 passed in 17.37s; Ruff/check/миграции/diff/scan OK | DONE |
| MVP-02 | STRONG | P0 | MVP-01 | git/release: merge `feature/catalog-foundation` → `develop`, ветка `release/0.2.0`, `APP_VERSION=0.2.0`, merge в `main`, тег `v0.2.0`, обратный merge в `develop`; обновить CHANGELOG/HANDOFF | `git status`, `git log --oneline --decorate`, значение `APP_VERSION`, `git tag`; проверки release-ветки | DONE: `feature/catalog-foundation` смержен в `develop` (`983121d`); release-коммит `443f7dc` (версия `0.2.0` в settings/pyproject/compose/.env.example, CHANGELOG `[0.2.0] - 2026-12-18`); merge в `main` (`316a740`), аннотированный тег `v0.2.0`, обратный merge в `develop` (`cafdc7d`); проверки release-ветки: `check`, миграции, Ruff, diff, secret scan OK, `apps/backup/tests/test_archive.py apps/core` — 17 passed in 11.51s |
| MVP-03 | STRONG | P0 | MVP-02, доступ к VPS | deploy: на VPS собрать/поднять Compose `0.2.0`, выполнить `migrate`, `collectstatic`, smoke `/`, `/catalog/`, `/servers/<slug>/`, `/health/ready`, вход в админку | Вывод `docker compose -f compose.prod.yaml ps`, HTTP-коды smoke, `migrate --check`; откат — прежний Compose `0.1.0` | DONE: на VPS собран образ `mmp-web:git-316a74084a2d0dc421178c3a0a50004c0c742020` (ID `sha256:f296812bafeb657f05289acc8c34602fc1bea4eab2950aac13be4d1ee47e6fd0`, label revision `316a740…`), исходники из `git archive 316a740…` в `/opt/mmp/releases/0.2.0`, `/opt/mmp/app` обновлён на 0.2.0 с прежним `.env` и `MMP_IMAGE_TAG=git-316a740…`; backup БД `/opt/mmp/backups/pre-0.2.0-20261218-012245/backup.sql.gz` (gzip OK), копии старого кода `/opt/mmp/app-rollback-0.1.0-20261218-012259` и `/opt/mmp/app-pre-0.2.0-20261218-012540`; `migrate --noinput` применил миграции (audit/backup/catalog/community/crawler/knowledge/moderation/monitoring), `migrate --check` OK; `collectstatic --noinput --clear` — 129 файлов в `/opt/mmp/staticfiles`; smoke до переключения на temp-контейнере 127.0.0.1:18001 — основные URL 200/403/404 как ожидалось; после переключения все 5 контейнеров portal-prod `healthy` (web, worker, beat, db, redis), публичный HTTPS smoke с VPS: `/`, `/catalog/`, `/health/live`, `/health/ready`, `/login/`, `/django-admin/login/`, `/sitemap.xml` — 200, `/control/` — 403, `/static/admin/css/base.css` — 200; внутренний smoke 127.0.0.1:8001: `/servers/nonexistent/` — 404 (серверов в БД пока нет); создан суперпользователь `admin` (`admin@mmp.big-black.store`), начальный пароль записан только в root-only файл на VPS `/root/mmp-admin-initial-password.txt` (0600, 28 байт, в чат/логи не выводился); фактический HTTPS-вход проверен: POST `/login/` — 302, затем `GET /control/` — 200 и `GET /django-admin/` — 200; серверов в БД 0, карточка сервера проверена на несуществующем slug (404), создание контента — за владельцем |
| MVP-04 | STRONG | P0 | MVP-03 | production: выкладка T-057 только после отдельного согласования владельца; зафиксировать SHA, smoke и откат в HANDOFF | отдельное подтверждение владельца; smoke после деплоя; отметка в HANDOFF | DONE: владелец согласовал деплой T-057 после зелёного smoke («Да, деплоить после зелёного smoke») и добавление SSH-ключа с Pi; portal-prod переключён на `mmp-web:git-316a740…`; откат — вернуть прежний Compose/`.env` из `/opt/mmp/app-pre-0.2.0-20261218-012540` (или `/opt/mmp/app-rollback-0.1.0-20261218-012259`) с `MMP_IMAGE_TAG=0.1.0` и перезапустить web/worker/beat (образ `mmp-web:0.1.0` сохранён, миграции без плана не откатывать); push `main`/`develop` напрямую отклонён GitHub rules (нужен PR и 3 проверки); тег `v0.2.0` отправлен, ветка `release/0.2.0` запушена через SSH-ключ Pi, владелец создал PR #9 `release/0.2.0` → `develop` |
| MVP-05 | STRONG | P0 | MVP-04, PR #9 CI | test/ci: изолировать тесты `backup` и `monitoring` от реального Celery-брокера, чтобы `pytest -q` в CI без Redis не падал (в `test_http_export_admin_202_and_no_path_or_public_archive_link` и `test_scheduler_task_and_beat_schedule_are_configured` подменять `default_enqueue`/`check_endpoint_task.delay`) | В CI-подобном окружении (недоступный Redis `127.0.0.1:6399`, без `CELERY_TASK_ALWAYS_EAGER`): `pytest -q apps/backup/tests/test_export.py apps/monitoring/tests/test_scheduler.py` — 20 passed; Ruff/diff OK; локальный полный `check-local.sh` — 902 passed in 676.36s | DONE (коммит `761d405`, запушен в `release/0.2.0`; CI на нём всё ещё failure — см. MVP-06) |
| MVP-06a | STRONG | P0 | MVP-05 | ci/debug: добавить diagnostics-шаг Pytest, публикующий вывод упавшего прогона через `::error::` аннотации GitHub Actions (без изменения условий тестов и маскировки кода возврата) | Локально скрипт на падающем запуске печатает `::error::` с выводом и возвращает исходный код; после пуша в PR #9 аннотации читаются через публичный API `check-runs/<id>/annotations` | DONE: `.github/scripts/run_pytest_ci.sh` (вывод чанками до 3500 символов), шаг Pytest в CI использует скрипт; коммиты `5cfc03d`, `6ea51d8`; fake-pytest — 4 аннотации, exit 1; `check_leaks.sh` OK; по аннотациям установлено падение `test_restore_rehearsal_server_history_and_media_match` |
| MVP-06b | STRONG | P0 | MVP-06a | ci/debug: по аннотациям установить и исправить оставшееся падение job `lint-test`/Pytest в GitHub Actions; локально не воспроизводится (check-local 902 passed; CI-подобно с dead Redis и TZ=UTC — 901 passed, 1 skipped на Python 3.13.5 и 3.12.16) | Зелёный `lint-test` (Ruff/Django check/migrations/Pytest) на PR #9 после пуша фикса | DONE: причина — `ubuntu-latest` перешёл на Ubuntu 26.04 с `pg_dump`/`psql` 18, а сервис — `postgres:16-alpine`; дамп PG18 содержит `SET transaction_timeout = 0;`, который PG16 отклоняет (`restore_failed`). Исправлено: `lint-test` закреплён на `ubuntu-24.04` с клиентом PostgreSQL 16 и проверкой мажорной версии `psql`/`pg_dump`; коммиты `e7bbc7a` (плюс диагностические `d35f941`, `0a727c7`); run `50225756292`: `lint-test`, `secret-scan`, `dependency-audit` — success |
| MVP-06c | STRONG | P0 | MVP-06b | git/release: merge PR #9 → `develop`, затем PR `release/0.2.0` → `main`, синхронизировать локальные ветки, обновить TASKS/HANDOFF | PR merge выполнен, все 3 проверки зелёные, ветки синхронизированы | DONE: PR #9 `release/0.2.0` → `develop` смержен (`822c5f4`); создан и смержен PR #10 `release/0.2.0` → `main` (`ba89cfa`), проверки PR #10 (run `50227525598`: `lint-test`, `secret-scan`, `dependency-audit`) — success; локальные `main`=`ba89cfa`, `develop`=`822c5f4` синхронизированы с `origin`; `release/0.2.0`=`8231266`; деревья `main`/`develop`/`release/0.2.0` совпадают |

## VPS — адаптация после переезда OpenCode (18.12.2026)

| ID | MODEL | PRIORITY | После | Модуль / результат и приёмка | Проверка | Статус |
|---|---|---|---|---|---|---|
| VPS-01 | LIGHT | P0 | переезд OpenCode | инфраструктура: аудит нового окружения OpenCode (ОС, CPU/RAM/swap/диск, Python, инструменты, Docker, SSH, sudo, расположение проекта и production, состояние Git) | Вывод команд `uname`, `free`, `df`, `command -v`, `git status/log`, `systemctl --failed`; секреты не выводить | DONE: `fix-vpn`, Ubuntu 24.04, 1 CPU, 961 MiB RAM, swap 2.5 GiB, диск 20G (свободно 12G), Python 3.12.3, нет Docker/pip/pytest/ruff/gh/uv/.venv и SSH-ключей, sudo без пароля недоступен, `/opt/mmp` отсутствует; репозиторий в `/opt/projects/minecraft-mod-portal-agent-kit`, ветка `release/0.2.0` с локальными `5cfc03d` и `a936fc8`, кроме пользовательского `MIGRATE-TO-RPI.md` чисто; `cloud-init.service` failed; расхождение с `.private/INFRASTRUCTURE.md` (VPS `poland2` с Docker и `/opt/mmp`) — нужен ответ владельца |
| VPS-02 | LIGHT | P0 | VPS-01 | git: проверить целостность репозитория, ветки, remotes и сохранность пользовательских файлов после переезда | `git fsck`, `git status`, `git branch -vv`, `git remote -v`, `git log`; `MIGRATE-TO-RPI.md` не трогать | DONE: `git fsck --full` — только безвредный `dangling blob 2d762ee…`; 322 отслеживаемых файла; дерево чистое кроме пользовательского `?? MIGRATE-TO-RPI.md` (владелец `opencode:opencode`, `644`), stash пуст; `origin` — `git@github.com:AsianMoscow/minecraft-mod-portal.git`; ветка `release/0.2.0` без настроенного upstream, локально впереди `origin/release/0.2.0` на 3 коммита (`5cfc03d`, `a936fc8`, `d80b43d`), `main`/`develop` на месте |
| VPS-03 | STRONG | P0 | VPS-01, ответ владельца | инфраструктура: определить расположение production относительно нового окружения OpenCode и согласовать схему доступа, не меняя production | Сверка с владельцем и приватной ops-документацией; без SSH/деплоя до согласования | DONE: владелец подтвердил, что `fix-vpn` — отдельный dev-хост только для OpenCode и разработки; production VPS `poland2` остаётся отдельным и с этого хоста не затрагивается; доступ к production — только через отдельное согласование и согласованный канал |
| VPS-04 | STRONG | P0 | VPS-03 | архитектура: согласовать новую схему изолированной dev/test-среды на VPS с учётом ресурсов, безопасности и ограничений AGENTS | Утверждённое владельцем описание среды и границ; при изменении правил — ADR | DONE: владелец выбрал оба варианта — сначала `.venv` + `scripts/check-local.sh` (временные PostgreSQL/Redis, без Docker), затем Docker + `compose.dev.yaml` (`portal-dev`) для runtime; для установки пакетов владелец обеспечивает root/sudo; границы — dev-хост `fix-vpn` изолирован от production `poland2`, production не затрагивается |
| VPS-05 | STRONG | P0 | VPS-04 | доступ: настроить GitHub SSH-доступ с нового окружения без копирования приватных ключей и без отключения проверки host key | `ssh -T git@github.com`, `git ls-remote origin`, отпечаток ключа подтверждён | DONE: создан новый ключ `~/.ssh/id_ed25519_github_mmp` (Ed25519, fingerprint `SHA256:2VOkHy2hKxDUCKMGvSodh5HMd9i371rGd6m/YJm+xFE`); host keys GitHub сверены с `api.github.com/meta`, `StrictHostKeyChecking yes`; владелец добавил публичный ключ в GitHub; `ssh -T git@github.com` — `Hi AsianMoscow! You've successfully authenticated`; `git ls-remote origin` OK; ветка `release/0.2.0` запушена (`e87b320..29c3a8e`), upstream настроен на `origin/release/0.2.0` |
| VPS-06a | STRONG | P0 | VPS-04, VPS-05 | dev/env: подготовить локальную изолированную test-среду без root (`.venv` Python 3.12, PostgreSQL 16, Redis 7, временные БД/каталоги, без production env) | Запуск целевых тестов в изолированной среде; проверка отсутствия доступа к production env/network/БД | DONE: `.venv` Python 3.12.3 с зависимостями из `constraints.txt`; PostgreSQL 16.16 и Redis 7.0.15 развёрнуты без root в `~/.local/mmp-env` с обёртками `~/.local/mmp-env/bin`; `PATH="$HOME/.local/mmp-env/bin:$PATH" bash scripts/check-local.sh apps/core -x --tb=short` — 12 passed in 15.41s; `... apps/backup/tests/test_restore_rehearsal.py --tb=short` — 5 passed in 19.73s; `... apps/core apps/monitoring/tests/test_scheduler.py -x --tb=short` — 19 passed in 10.10s; проверки check/migrations/Ruff внутри check-local OK; полный `check-local.sh --tb=short` прерван по таймауту 1500 с на 63% без зафиксированных падений (не засчитан как полный); `.env` и production-переменные отсутствуют, `/opt/mmp` отсутствует, временные PostgreSQL/Redis локальные |
| VPS-06b | STRONG | P0 | VPS-06a | dev/env: получить доступ к Docker Engine и запустить `compose.dev.yaml` (`portal-dev`) в изолированной среде | `docker info`, `docker compose --env-file .env.dev -f compose.dev.yaml ps`; healthy db/redis/web/worker/beat; smoke `curl -f http://127.0.0.1:8002/health/live` | DONE: владелец добавил `opencode` в группу `docker`, сервис OpenCode перезапущен; `docker info` — Docker 29.1.3. Исправлен `Dockerfile` (`COPY --chown=app:app`, иначе при `umask 0077` исходники в образе были `root:root` 600/700 и uid 10001 не читал `/app`); `docker compose --env-file .env.dev -f compose.dev.yaml build web`; `up -d --no-build`; миграции dev-БД применены (`migrate --noinput`, 43 миграции) и `migrate --check` OK. `docker compose ... ps`: `db`, `redis`, `web`, `worker`, `beat` — все `healthy`, web только на `127.0.0.1:8002`; `curl -fsS http://127.0.0.1:8002/health/live` — `{"status":"ok"}`, `/health/ready` — `{"status":"ready","checks":{"database":true,"redis":true}}`. Production не затрагивался. |
| VPS-07 | STRONG | P0 | VPS-06b | безопасность: проверить разделение dev и production (сеть, БД, volumes, переменные, права) | Список сервисов/сетей/volume без вывода секретов; тест изоляции | DONE: добавлен `scripts/check-dev-isolation.sh` (проверка без вывода секретов) и пройден: `.env.dev` 600 и только dev-настройки, `.env` отсутствует; на `fix-vpn` нет контейнеров/сетей/volume `portal-prod`; 5 сервисов `portal-dev` (`db/redis/web/worker/beat`) running&healthy в изолированной сети `portal-dev_default`; опубликован только `web` на `127.0.0.1:8002 -> 8000/tcp`; bind-mount отсутствует, используются только volume `portal-dev_pgdata`/`portal-dev_media`/`portal-dev_backup_storage`; `web`/`worker`/`beat` работают как `app` uid 10001; env и БД соответствуют dev-контуру (`mmp_dev|mmp_dev`), `/health/live` и `/health/ready` — 200; production не затрагивался |
| VPS-08 | LIGHT | P1 | VPS-04, VPS-07 | docs: обновить AGENTS.md, ARCHITECTURE.md, HANDOFF.md, TASKS.md и ADR под новую инфраструктуру | `git diff --check`, secret scan; сверка документации с фактической средой | DONE: STRONG принял (19.12.2026): добавлен `docs/decisions/ADR-0008-separate-dev-host.md` (заменяет ADR-0007; dev-хост, `portal-dev`, `check-local.sh`, `check-dev-isolation.sh`); обновлены `AGENTS.md`, `ARCHITECTURE.md`, `README.md`, `docs/OPERATIONS.md`, `docs/WORKFLOW.md`, `docs/TESTING.md`, статусы ADR-0007/0002/0004; сверено с фактической средой, `git diff --check` и `bash .github/scripts/check_leaks.sh` — OK; production не затрагивался |
| VPS-09 | LIGHT | P0 | VPS-06a, VPS-08 | test: проверить работоспособность локального запуска целевых тестов в новой изолированной среде | `pytest` целевого набора в dev-окружении; зафиксировать команду и результат | DONE: STRONG принял (19.12.2026): `PATH="$HOME/.local/mmp-env/bin:$PATH" bash scripts/check-local.sh apps/core apps/monitoring/tests/test_scheduler.py apps/backup/tests/test_restore_rehearsal.py --tb=short` — 24 passed in 17.38s (повторная проверка STRONG — 24 passed in 14.77s); system check OK, `No changes detected`, Ruff `All checks passed!`; временные PostgreSQL/Redis созданы и очищены скриптом, production не затрагивался |

## MIGRATE — перенос production на новый VPS (19.12.2026)

Согласованный план: production `poland2` заменить на новый VPS, перенести данные полностью, домен `mmp.big-black.store` переключить только после проверок нового хоста; старый production и бэкапы сохранять до отдельного согласования. Секреты, пароли и приватные ключи не попадают в чат, Git и логи.

| ID | MODEL | PRIORITY | После | Модуль / результат и приёмка | Проверка | Статус |
|---|---|---|---|---|---|---|
| MIGRATE-01 | STRONG | P0 | решение владельца о смене production-хоста | infra: получить параметры нового VPS, согласованный SSH-доступ к новому и старому production, доступ к DNS, окно миграции; зафиксировать инвентарь без секретов | Подтверждённые доступы и чек-лист; `git diff --check`, secret scan; production пока не меняется | BLOCKED (19.12.2026): владелец выбирает новый VPS (нужны рекомендации по параметрам); доступ к старому production для backup будет выдан отдельным каналом/ключом; DNS `mmp.big-black.store` владелец переключит A/AAAA вручную после проверки нового хоста; production не затрагивался |
| MIGRATE-02 | STRONG | P0 | MIGRATE-01 | backup: снять полный backup старого production (PostgreSQL, media, `.env`, compose/nginx/TLS), checksum, проверить восстановление dump на изолированной временной БД | Backup читается, checksum совпадают, тестовый restore успешен; секреты не выводятся | TODO |
| MIGRATE-03 | STRONG | P0 | MIGRATE-01 | infra: подготовить новый VPS — Ubuntu 24.04, Docker/Compose, deploy-пользователь, `/opt/mmp`, firewall 80/443 + SSH по ключу, отдельные сеть/volumes | `docker info`, `docker compose config -q`, проверка портов и SSH host key | TODO |
| MIGRATE-04 | STRONG | P0 | MIGRATE-02, MIGRATE-03 | deploy: перенести `.env`/секреты безопасным каналом, восстановить БД и media, развернуть production `0.2.0`, выполнить `migrate --check` и `collectstatic --noinput` | Все 5 контейнеров healthy, `/health/live` и `/health/ready` — 200, данные и администратор на месте, секреты не в Git/чате | TODO |
| MIGRATE-05 | STRONG | P0 | MIGRATE-04 | test: проверить новый хост до переключения DNS — `/`, `/catalog/`, `/login/`, `/django-admin/login/`, `/sitemap.xml`, `/static/...`, health, 403 `/control/`, 404 неизвестный сервер, вход администратора и HTTPS без вывода пароля | Smoke-чек-лист полностью зелёный; старый production не изменён | TODO |
| MIGRATE-06 | STRONG | P0 | MIGRATE-05 | cutover: финальная синхронизация, переключение DNS `mmp.big-black.store` на новый IP, публичный HTTPS smoke и проверка логов | Новый IP обслуживает сайт, сертификат валиден, все проверки зелёные | TODO |
| MIGRATE-07 | STRONG | P0 | MIGRATE-06 | rollback: сохранить старый production и бэкапы в окне наблюдения; при сбое вернуть DNS на старый IP; вывод старого хоста — только после отдельного решения владельца | Новый хост стабилен, rollback описан и проверен, старые данные/образы сохранены | TODO |
| MIGRATE-08 | LIGHT | P1 | MIGRATE-07 | docs: обновить `TASKS.md`, `HANDOFF.md`, приватную ops-документацию вне Git; при смене правил — ADR | `git diff --check`, secret scan; сверка с фактической средой, production-реквизиты не в публичном Git | TODO |

## LOCAL — переход обеих очередей на Raspberry Pi (18.12.2026)

Согласованное продолжение организации среды Q-02 в `feature/catalog-foundation`. Все шаги STRONG P0. Только локальные ресурсы, без SSH, переноса production-данных и правок VPS. Откат — revert отдельного шага, остановка только созданных dev-сервисов с сохранением томов; не переключаться автоматически на VPS.

| ID | После | Модуль / результат и приёмка | Проверка | Статус |
|---|---|---|---|---|
| LOCAL-01 | Q-02 | workflow: ADR и инструкции обеих очередей предписывают локальный dev, VPS только для production | `git grep -l 'Raspberry Pi'` — 5 инструкций, `grep -l ADR-0007 docs/decisions/*.md` — 3 ADR, diff/scan OK | DONE |
| LOCAL-02 | LOCAL-01 | test: проверить изоляцию локальных PostgreSQL, Redis, media, архивов и Celery без VPS | `bash scripts/check-local.sh apps/core -x --tb=short` — 12 passed с подставными PGHOSTADDR и Celery read/write; проверены БД, Unix socket DB 0/1/2, временные каталоги | DONE |
| LOCAL-03 | LOCAL-01 | infra: локальный Compose и отдельный dev env, доступ к локальному engine | `docker compose --env-file .env.dev -f compose.dev.yaml config -q` OK, `.env.dev` 600; `docker -H unix:///var/run/docker.sock info` — нет локального daemon | BLOCKED |
| LOCAL-04 | LOCAL-03 | dev: миграции, web только loopback, db/redis/worker/beat здоровы | После доступа к engine: `docker compose --env-file .env.dev -f compose.dev.yaml ps`, `curl -f http://127.0.0.1:8002/health/live`, Celery inspect ping | BLOCKED |
| LOCAL-05 | LOCAL-01 | browser: локальные библиотеки без root, Chromium открывает синтетическую страницу; не закрывает T-054 | Playwright headless 160.0.8195.19: Tab, Enter, viewport 360px offline OK; см. docs/ACCESSIBILITY_SEO_REPORT.md | DONE |
| LOCAL-06 | LOCAL-02 | test: базовый регресс обеих очередей на Pi, ошибки передать в AUD без ослабления тестов | `bash scripts/check-local.sh --tb=short` — сначала 848 passed, 2 failed; после AUD-09.6a и AUD-09.6 на `db7d3d3` — 851 passed за 619,34 с; check, миграции, Ruff OK, временный кластер удалён | DONE |

## Очереди разработки — организация текущего backlog `feature/catalog-foundation`

Согласовано 2026-12-18. Только документация, без изменения Git Flow и контрактов приложения. Для обоих шагов откат — revert соответствующего коммита в обратном порядке.

| ID | MODEL | PRIORITY | После | Модуль / результат и приёмка | Проверка | Статус |
|---|---|---|---|---|---|---|
| Q-01 | STRONG | P1 | решение владельца | workflow: единое правило выбора и передачи в AGENTS, WORKFLOW и шаблоне; один исполнитель, границы LIGHT, проверка STRONG | `git grep -lE 'STRONG|LIGHT'` — 3 документа; Python: передача формы при новом поле API, review; diff --check и scan OK | DONE |
| Q-02 | STRONG | P1 | Q-01 | backlog: два списка ID в TASKS, следующие ID в HANDOFF; все открытые задачи распределены однозначно, отложенные не выдаются в работу | Python: 93 STRONG + 10 LIGHT с учётом родителей и декомпозиции AUD, пропусков и пересечений нет, зависимости первых шагов DONE; `git diff --check` OK | DONE |
| Q-03 | STRONG | P1 | Q-02 | workflow: блок «Следующий запуск агента» в начале HANDOFF и обязательство агентов обновлять его и дублировать рекомендацию в ответе | `grep` блока в HANDOFF/AGENTS/WORKFLOW, Python: рекомендация STRONG P0 AUD-09.6a, доступность LIGHT AUD-01.2a, блокировки; `git diff --check`, scan OK | DONE |
| Q-04 | STRONG | P1 | Q-03, AUD-03.1 | workflow: пауза после `ed081f0`, в HANDOFF указаны проверенные коммиты и обе очереди; только документация, откат — revert шага | Python: SHA сверены с `git log`, ID с карточками; `git diff --check` и scan OK | DONE |

### Как брать задачу

Индексы ниже задают MODEL и PRIORITY для указанных ID. Статус и зависимости — в карточках ниже, порядок передачи — `docs/WORKFLOW.md`. Родители AUD и T — точки приёмки STRONG, не дублировать работу подшагов. Индекс включает распределение всех пунктов незакрытых AUD, в том числе уже реализованных частей: сверить доказательства, не повторять готовое. Закрытые AUD-00/02 и остальные DONE вне очередей. Исторический список S11 не задаёт текущих статусов.

Сначала брать готовый атомарный шаг. Для остальных перед стартом STRONG уточняет карточку по шаблону и зависимости; отсутствие карточки или готовой зависимости не разрешает начать. T-012–017 — только сверка через AUD-01.2, не повторная разработка. T-054 после браузерных проверок AUD-12, T-055 после AUD-13 и зависимостей карточки, T-056 после T-055 и T-053 в изолированном dev. Отложенные строки не выдавать.

### STRONG

| PRIORITY | ID в порядке выбора | Условие / результат |
|---|---|---|
| P0 | LOCAL-01 LOCAL-02 LOCAL-03 LOCAL-04 LOCAL-05 LOCAL-06 | Сначала переход на Pi, пропускать заблокированные шаги |
| P0 | AUD-09.6a AUD-09.6 | Доступ к списку, затем матрица административных маршрутов |
| P0 | AUD-05.2 AUD-05.3 AUD-05.1 AUD-05.4 AUD-05.5 AUD-05 | Исправить чтение модов и группировку; проверить передачу фактов, фильтры, дедупликацию и UI |
| P0 | AUD-03.1 AUD-03.2 AUD-03.3 AUD-03.4 AUD-03.5 AUD-03 | Сетевые ограничения, конкуренция и backoff |
| P1 | AUD-04.1 AUD-04.2 AUD-04.3 AUD-04.4 AUD-04.5 AUD-04.6 AUD-04.7 AUD-04 | Включая повтор при временной ошибке robots |
| P1 | AUD-06.1 AUD-06.2 AUD-06.3 AUD-06.4 AUD-06.5 AUD-06.6 AUD-06.7 AUD-06.8 AUD-06.9 AUD-06 | Связанные поля, применение и откат после согласования типов |
| P1 | AUD-07.1 AUD-07.2 AUD-07.3 AUD-07.4 AUD-07.5 AUD-07.6 AUD-07.7 AUD-07 | Включая running после восстановления |
| P1 | AUD-08.1 AUD-08.3 AUD-08.4 AUD-08.5 AUD-08 | После AUD-07, нужны Compose и фикстура до экспорта |
| P1 | AUD-09.1 AUD-09.2 AUD-09.3 AUD-09.4 AUD-09.5 AUD-09 | Админка, источники через сервис с аудитом |
| P1 | AUD-10.1 AUD-10.2 AUD-10.3 AUD-10.4 AUD-10.5 AUD-10.6 AUD-10 | Решения и права сообщества |
| P1 | AUD-11.1 AUD-11.2 AUD-11.3 AUD-11.4 AUD-11.5 AUD-11 | Проверка границ; 11.4 только сохраняет отсрочку |
| P1 | AUD-12.2 AUD-12.3 AUD-12.8 AUD-12 T-054 | Учесть LOCAL-05, закрепить зависимости и принять реальные E2E |
| P1 | AUD-13.1 AUD-13.2 AUD-13.3 AUD-13.5 AUD-13 T-055 | Финальный прогон на одном SHA после исправлений и T-054 |
| P2 | AUD-01.1 AUD-01.2 T-012 T-013 T-014 T-015 T-016 T-017 AUD-01.3 AUD-01 | Проверить статусы по доказательствам, финальная сверка после AUD-13 |
| P2 | T-056 | RC в dev |
| P2 | NET-01 REL-01 REL-02 FIX-040 S13 T-057 | Отложено: ops, до S13 проверить сеть, пути, revision и откат; production только по отдельному разрешению |
| P3 | T-044b1 | Отложено: решение об идемпотентности |

### LIGHT

| PRIORITY | ID в порядке выбора | Условие / результат |
|---|---|---|
| P1 | AUD-01.2a | DONE (REVIEW: принято STRONG; SHA результата `ccdd5d43c2b57c567157c7ed229f08c934673f7f`) |
| P1 | AUD-08.2 AUD-08.6 | Синтетическая фикстура по схеме после 08.1; инструкция по проверенному протоколу после 08.5 |
| P1 | AUD-12.1 AUD-12.4 AUD-12.5 AUD-12.6 AUD-12.7 | Диагностика, затем прогоны по выданным сценариям после 12.2 и 12.3 |
| P1 | AUD-13.4 AUD-13.6 | Статические проверки на целевом SHA и отчёт по результатам 13.1–5, без решения о выпуске |

### Первые независимые карточки

- **AUD-03.1** · MODEL STRONG · PRIORITY P0 · DONE · monitoring после AUD-02, T-020/021. Проверены все IP конечной цели (Java после SRV), запрет CGNAT, mapped и смешанных ответов до транспорта; закрепление IP, сохранение handshake и DTO. `bash scripts/check-local.sh apps/monitoring --tb=short` с подменённым DNS — 77 passed, после исправления E501 повтор зелёный. При регрессии остановить опрос до исправления, не обходить проверку.

- **AUD-03.2** · MODEL STRONG · PRIORITY P0 · DONE · monitoring после AUD-03.1. Исключить повторный сетевой опрос одного endpoint в одном 5-минутном окне при параллельных задачах из разных процессов Celery: локальный `LocMemCache` не синхронизирует процессы, поэтому вместо cache-блокировки используется advisory lock PostgreSQL `pg_advisory_xact_lock(hashtextextended(...))` по ключу `(endpoint, window_start)` внутри `transaction.atomic()` с повторной проверкой sample после захвата; unique `(endpoint, window_start)` остаётся. `bash scripts/check-local.sh apps/monitoring --tb=short` — 78 passed (включая новый конкурентный тест на двух подключениях: один ping, один sample), check/миграции/Ruff/diff/scan OK. Откат — revert кода; риск неверного ключа блокировки, при регрессии остановить опрос.

- **AUD-03.3** · MODEL STRONG · PRIORITY P0 · DONE · monitoring после AUD-03.2. Экспоненциальный backoff при повторных сбоях и ограничение частоты опроса: модель `PollBackoff(endpoint OneToOne, consecutive_failures, retry_at, updated_at)` + миграция `0004_pollbackoff`, настройки `MONITORING_BACKOFF_BASE_SECONDS=600`/`MONITORING_BACKOFF_MAX_SECONDS=3600`/`MONITORING_CHECK_RATE_LIMIT=12/m`, `sampler.backoff_retry_at(failures, now)=now+min(base*2**(failures-1), cap)`, `check_endpoint` под advisory lock сбрасывает backoff при online и инкрементит при offline/error, `scheduler.due_endpoints` исключает endpoint с `retry_at>now`, задача `monitoring.check_endpoint` получила Celery `rate_limit`. Точные значения rate/backoff требуют замера VPS — вынесены в настройки с консервативным default. `bash scripts/check-local.sh apps/monitoring --tb=short` — 83 passed, check/миграции/Ruff/diff/scan OK. Откат — revert; риск чрезмерно агрессивного опроса при неверной настройке, при регрессии остановить опрос.

- **AUD-03.4** · MODEL STRONG · PRIORITY P0 · DONE · monitoring после AUD-03.3. Убрать прямые импорты моделей каталога из мониторинга: `sampler`/`scheduler`/`reader` читают endpoint и опубликованные серверы через контракт `catalog.ServerReader.v1` — новые `get_published_endpoint(endpoint_id)`, `list_published_endpoints()`, `published_server_ids()` в `apps/catalog/reader.py` (+ в namespace `ServerReader`), `sampler.snapshot_from_sample` получил обязательный `server_id`, `_update_backoff`/`check_endpoint` работают по `endpoint_id` DTO, `scheduler.due_endpoints` возвращает `list[int]`, `reader.overview`/`latest`/`series` проверяют публикацию через `published_server_ids()`. `bash scripts/check-local.sh apps/monitoring --tb=short` — 83 passed, check/миграции/Ruff/diff/scan OK. Риск неверного refactor `overview`; откат — revert коммита.

- **AUD-03.5** · MODEL STRONG · PRIORITY P0 · DONE · monitoring после AUD-03.4. Финальная приёмка AUD-03: связанный прогон тестов каталога и мониторинга после переноса чтения каталога на контракт. `bash scripts/check-local.sh apps/monitoring apps/catalog --tb=short` — 387 passed in 156.32s, check/миграции/Ruff/diff/scan OK. Риск скрытой регрессии межмодульного чтения; откат — revert кода AUD-03.4.

- **AUD-06.1** · MODEL STRONG · PRIORITY P0 · DONE · moderation после AUD-05. Зафиксировать таксономию путей/типов для применения/отката связанных полей в `docs/modules/moderation/SPEC.md` §16 и карточки TASKS. Скалярные поля (`PATCHABLE_SERVER_FIELDS`: slug/name/edition/minecraft_version/description/logo/visibility) уже применяются через `apply_approved_patch`. Связанные: `mods.list` (kind=mods → ServerMod+Mod add/remove/replace по версии), `wipe.last`/`wipe.next` (kind=date → WipeEvent OCCURRED/ANNOUNCED), `gameplay.<key>` (kind=scalar → GameFeature add/replace/remove). Отложены как спорные (BLOCKED, требуют решения владельца): `modpack.name`/`modpack.loader` (семантика «primary modpack» при нескольких сборках и кросс-полевое создание, где loader обязателен), `source.link` (нет классификации link_type/is_official, шумный). Текущий дефект: `_server_current_value` для wipe.*/gameplay.* возвращает None → diff всегда add, нужен fix в 06.4/06.5. Проверка: `git diff --check`, scan; изменения только docs/TASKS. Откат — revert шага.

- **AUD-06.3** · MODEL STRONG · PRIORITY P0 · DONE · moderation после AUD-06.1. Применение и откат `mods.list`: `apply_approved_patch` разделяет скалярные поля и `mods.list`, применяет операции add/remove/replace по `Mod`+`ServerMod` (remove удаляет только связь, мод остаётся; replace обновляет версию), `_build_patch` формирует операции модов по `FieldDiff`, `revert_decision` обращает каждую операцию (`_reverse_mod_change`). `bash scripts/check-local.sh apps/moderation apps/catalog --tb=short` — 367 passed; тесты `test_decide_mods.py` (7 тестов add/remove/replace/revert) и `test_decide.py`+`test_lock_and_rollback.py` — 25 passed; Ruff/diff/scan OK. Риск ложного применения версии; откат — revert кода. modpack/links остаются BLOCKED.

- **AUD-06.4** · MODEL STRONG · PRIORITY P0 · DONE · moderation после AUD-06.3. Применение и откат `wipe.last`/`wipe.next` через `WipeEvent`: `_server_current_value` читает дату последнего прошедшего (OCCURRED, max occurred_at/pk) и ближайшего объявленного (ANNOUNCED, min announced_for/pk) вайпа через новые `catalog.reader.get_server_last_wipe_date`/`get_server_next_wipe_date` (гранулярность дня, согласовано с `normalize_date`); `apply_approved_patch` применяет add/replace/remove по `WipeEvent` (`_clean_wipe_patch`/`_apply_wipes` с UTC-aware datetime), `_build_patch`/`revert_decision` формируют и обращают операции вайпов (`_reverse_change`). Тесты `test_decide_wipes.py` (7 тестов add/replace/remove + revert для wipe.last/wipe.next). `bash scripts/check-local.sh apps/moderation apps/catalog --tb=short` — 374 passed; focused decide+mods+lock+wipes — 32 passed; Ruff/diff/scan OK. Риск неверной гранулярности даты; откат — revert кода. `source_ref` WipeEvent пока не заполняется (provenance на уровне proposal/source_run).

- **AUD-06.5** · MODEL STRONG · PRIORITY P0 · DONE · moderation после AUD-06.4. Применение и откат `gameplay.<key>` через `GameFeature`: `_server_current_value` читает значение особенности через новую `catalog.reader.get_server_feature_value(server_id, key)` (ключ нормализуется `normalize_feature_key`, невалидный → None), `apply_approved_patch` применяет add/replace/remove по `GameFeature` (`_clean_gameplay_patch`/`_apply_gameplay`; add/replace — `update_or_create` значения, remove — удаление), `_build_patch`/`revert_decision` формируют и обращают операции (`_reverse_change`). Тесты `test_decide_gameplay.py` (6 тестов add/replace/remove + revert). `bash scripts/check-local.sh apps/moderation apps/catalog --tb=short` — 380 passed; focused decide+mods+wipes+gameplay+lock — 38 passed; Ruff/diff/scan OK. Риск ложной перезаписи значения; откат — revert кода.

- **AUD-06.6** · MODEL STRONG · PRIORITY P0 · DONE · moderation после AUD-06.5. Частичное принятие связанных полей: подмножество `accepted_paths` применяет только одобренные типы изменений и не трогает остальные. Тесты `test_decide_partial.py` (6 тестов: только mods из mods+wipe, только wipe, только gameplay из mods+gameplay, один из двух gameplay-ключей, скаляр из scalar+mods, полное принятие смешанного предложения). `bash scripts/check-local.sh apps/moderation apps/catalog --tb=short` — 386 passed; focused — 6 passed; Ruff/diff/scan OK. Риск неверного частичного применения; откат — revert тестов (код не менялся, функциональность уже была общей). Блокировки связанных полей — AUD-06.7.

- **AUD-06.7** · MODEL STRONG · PRIORITY P0 · DONE · moderation после AUD-06.6. Ручные блокировки связанных полей: `_normalize_lock_path` расширена с `PATCHABLE_SERVER_FIELDS` на `mods.list`, `wipe.last`, `wipe.next` и `gameplay.<key>` (ключ нормализуется `normalize_feature_key` и приводится к нижнему регистру, чтобы блокировка `gameplay.PvP` ловила путь `gameplay.pvp`); `decide_proposal` поднимает `FieldLocked` при блокировке связанного пути, частичное принятие незаблокированных полей не блокируется; `lock_field`/`unlock_field` работают для связанных путей. Тесты `test_lock_related.py` (6 тестов: приём/откат блокировок 4 связанных путей, нормализация ключа gameplay, недопустимые пути, FieldLocked при decide связанного пути, permission для связанных путей); `test_lock_and_rollback.py` — путь `mods.list` теперь допустим (недопустимый пример заменён на `modpack.name`). Проверка: focused `test_lock_related.py test_lock_and_rollback.py test_decide.py` — 24 passed in 41.18s; Ruff OK; `apps/moderation apps/catalog` — 392 passed in 246.82s. Риск неверной блокировки; откат — revert кода. Без миграций.

- **AUD-05.5** · STRONG P0 · DONE · moderation после AUD-05.1–4. В очереди и карточке показать фактические URL обхода после редиректа через crawler.reader, несколько страниц обозначить как источники обхода, не приписывать конкретному факту. Проверено на штатном runner с локальным HTML: ссылка из очереди, время, источник, добавления, запрет гостю, каталог неизменён. `bash scripts/check-local.sh apps/crawler apps/moderation apps/dashboard --tb=short` — 203 passed, check/миграции/Ruff OK после исправления HTML фикстуры и E501. Без миграций, внешних запросов и применения изменений (AUD-06); риск неверной атрибуции, откат — revert шага.

- **AUD-05.4** · STRONG P0 · DONE · moderation после AUD-05.1/3. Две одновременные отправки одного факта на PostgreSQL дают один ID, один набор diff и один Duplicate; новая версия допускает новое предложение. `bash scripts/check-local.sh apps/moderation apps/crawler --tb=short` — 175 passed, check/миграции/Ruff OK. Без изменения схемы и ключа; риск потери повторных изменений, откат — revert кода с сохранением истории.

- **AUD-05.1** · STRONG P0 · DONE · moderation после AUD-05.2/3. ProposalService предоставляет создание и страницы очереди с фильтрами, сохранив модульный QuerySet. Проверены порядок, границы страниц, исключение закрытых и неверные параметры: `bash scripts/check-local.sh apps/moderation apps/crawler apps/dashboard --tb=short` — 201 passed, check/миграции/Ruff OK. Без изменения прав и схемы; риск пропуска записей, откат — revert шага.

- **AUD-05.3** · STRONG P0 · DONE · crawler→moderation после AUD-05.2. Строковые упоминания модов одного обхода, сервера и URL объединены в одно предложение только добавлений. Сохранены исходные факты, исключены ложные удаления, сброс версий и дубли; полные снимки и каталог не изменены. `bash scripts/check-local.sh apps/crawler apps/moderation --tb=short`: после уточнения ожидания JEI → Just Enough Items 168 passed, включая повтор и изоляцию источников, check/миграции/Ruff OK. Риск ложного diff; откат — revert кода, историю не удалять.

- **AUD-05.2** · STRONG P0 · DONE · moderation после LOCAL-06, T-034. Сравнение полного списка модов через внутренний reader каталога, связь с обходом, фильтр URL по нему. Проверены replace/add/remove, отсутствие изменений и изоляция двух источников одного сервера: `bash scripts/check-local.sh apps/moderation apps/crawler apps/catalog/tests/test_server_detail_views.py --tb=short` — 197 passed, затем Ruff E501 в тесте; после переноса строки `bash scripts/check-local.sh apps/moderation/tests/test_propose.py --tb=short` — 3 passed, Ruff/check/миграции OK. Без записи в каталог и изменения публичной видимости; группировка одиночных фактов — AUD-05.3. Риск ложных изменений, откат — revert шага.

Проверка AUD-09.6a на Pi: `test_audit_users_edit.py` — 6 passed, Ruff OK; `apps/dashboard` — 25 passed, 1 failed только на старом тексте заглушки (`test_control_layout.py:78`). Повтор с AUD-09.6: 226 passed (200,93 с) в dashboard, backup, moderation, crawler; 19 маршрутов, check, миграции, Ruff, diff и scan OK. Защита — `ab697ef`.

- **AUD-09.6** · MODEL STRONG · PRIORITY P0 · DONE · dashboard · после восстановления защиты AUD-09.6a. Проверить GET для гостя, пользователя и администратора, запрет неподдерживаемых методов и POST без CSRF; вместо заглушки проверить форму источников и активную навигацию. `bash scripts/check-local.sh apps/dashboard apps/backup apps/moderation apps/crawler --tb=short`; не менять контракты и роли. При сбое оставить открытым, откат только тестового коммита.

- **AUD-09.6a** · MODEL STRONG · PRIORITY P0 · DONE · dashboard · после Q-01 и AUD-02. В `apps/dashboard/views.py` восстановить у `server_list` действующие `catalog.manage` и GET-only; в `apps/dashboard/tests/` проверить скрытый сервер: гость и обычный пользователь GET 403 без раскрытия, администратор GET 200, POST 405. Не менять роли. `bash scripts/check-local.sh apps/dashboard/tests/test_audit_users_edit.py` и тесты списка; затем `bash scripts/check-local.sh apps/dashboard`. Устаревшее ожидание заглушки crawler в `test_control_layout.py` учесть отдельным шагом AUD-09.6, не ослаблять проверку 403. При падении оставить IN_PROGRESS. Риск — раскрытие скрытых данных; при регрессии остановить выпуск, исправлять в dev, не возвращать открытый маршрут.
- **AUD-01.2a** · MODEL LIGHT · PRIORITY P1 · DONE (REVIEW: принято STRONG 18.12.2026, SHA результата `ccdd5d43c2b57c567157c7ed229f08c934673f7f`) · docs · после Q-01. Только `docs/CATALOG_STATUS_EVIDENCE.md` и служебные записи своего ID в TASKS/HANDOFF. По `git show 2b84ebe:TASKS.md` составить шесть строк T-012–017: статус родителя, все дочерние ID из §0.4 со статусами, ссылки на строки исходного снимка, расхождения. Не менять статусы каталога и не объявлять приёмку. Проверка: `git show 2b84ebe:TASKS.md | grep -nE '^(### T-01[2-7] |[|] T-01[2-7])'` — шесть родителей и 17 подшагов; `git diff --check`. Откат — revert документа. **РЕЗУЛЬТАТ LIGHT:** создан `docs/CATALOG_STATUS_EVIDENCE.md` (6 родителей, 17 подшагов, ссылки на строки снимка, расхождения: все подшаги DONE при родителях TODO; T-018 DONE при зависимостях-родителях TODO); проверка снимка — 6 заголовков и 17 строк подшагов (23 строки), `git diff --check` и `secret-scan` OK; статусы каталога не менялись; ветка `feature/aud-01-2a-evidence`. **ПРИЁМКА STRONG:** сверены строки 62–81 и 338–394 снимка `2b84ebe`, все 6 родителей и 17 подшагов/статусы/ссылки совпали с `docs/CATALOG_STATUS_EVIDENCE.md`; критерий выполнен, статусы каталога не менялись; принято с первой передачи. PR #12 `feature/aud-01-2a-evidence` → `develop` смержен 18.12.2026 (`6f2b82f31e2d738d9b4b2b3382ad8851d458f05a`); проверки run `50228688088` и `50228682620` (`lint-test`, `secret-scan`, `dependency-audit`) — success.

**Актуальное состояние (2026-12-17):** REV-01..REV-12 завершены, PR #8 слит в `develop` (`5c187a3`). Владелец разрешил продолжить T-012 и следующие задачи каталога **только в изолированном dev/test**; мелкие замечания отложены. Production оставлен на `0.1.0`: S13 BLOCKED, FIX-040 IN_PROGRESS, разрешения на выкладку нет.

## 0.5 — окружение Raspberry Pi (подготовка, только dev/test)

| ID | После | Результат, критерии и проверка | Статус |
|---|---|---|---|
| ENV-01 | — | Нормализовать рабочие переносы строк без изменения содержимого Git и закрепить LF: добавить `.gitattributes` (`* text=auto eol=lf`), перевести локальный `core.autocrlf` на `false`, нормализовать отслеживаемые файлы с CRLF/mixed. Проверка: `git ls-files --eol` без crlf/mixed, `git status` без изменённых файлов кроме `.gitattributes`/TASKS, `bash .github/scripts/check_leaks.sh` — `secret scan: OK`, `git diff --check`. Риск/откат: только окончания строк; содержимое blob в HEAD не меняется, откат — revert `.gitattributes`. **DONE:** нормализовано 53 отслеживаемых файла, `git ls-files --eol` показывает только `i/lf`/`i/none` и `w/lf`/`w/none`, blob-хеши HEAD совпадают, `check_leaks.sh` — `secret scan: OK`, `git diff --check` OK. | DONE |
| ENV-02 | ENV-01 | Дать воспроизводимый изолированный запуск полного `pytest`, `manage.py check` и `makemigrations --check --dry-run` на Raspberry Pi без Docker/root и без production-БД: временный PostgreSQL через `pg_virtualenv` и временный Redis; скрипт и команда документированы в `docs/TESTING.md`. Проверка: полный `pytest` проходит, check/migrations OK, временные кластеры и сокеты удаляются; production-службы и `.env` не затрагиваются. Риск/откат: только dev/test-скрипт и документация; удаление шага откатывает ENV-02. **DONE:** добавлен `scripts/check-local.sh`, `docs/TESTING.md` обновлён; `bash scripts/check-local.sh` — `check` OK, `No changes detected`, `396 passed in 176.17s`, Ruff `All checks passed!`; временный кластер удалён, системные PostgreSQL/Redis не затронуты. | DONE |
| ENV-03 | ENV-02 | Проверить полный набор (pytest, Ruff, check, makemigrations, scan, git diff --check) и зафиксировать фактическое состояние Pi в HANDOFF/TESTING. Проверка: все команды выполнены с указанными результатами, рабочее дерево чистое, `MIGRATE-TO-RPI.md` не добавлен в Git. **DONE:** полный `bash scripts/check-local.sh` — 396 passed, Ruff/check/миграции OK; `bash .github/scripts/check_leaks.sh` — `secret scan: OK`; `git diff --check` OK; HANDOFF/TESTING обновлены; неотслеживаемый `MIGRATE-TO-RPI.md` сохранён вне Git. | DONE |

## 0.6 — AUD: исправление результатов аудита (только dev/test)

Один атомарный шаг — один проверенный коммит. Статус DONE только после фактического выполнения критериев; спорные вопросы — отдельная карточка BLOCKED, независимые задачи продолжаются. Production не деплоить; `MIGRATE-TO-RPI.md` не трогать.

| ID | Цель и проверка | Статус |
|---|---|---|
| AUD-00 | Сверить Git/документацию и зарегистрировать AUD-00–AUD-13 с декомпозицией; проверка: `git status`, `git log`, карточки в TASKS, diff --check. | DONE |
| AUD-01 | Синхронизировать HANDOFF/TASKS/CONTRACTS/SPEC с фактом: Git ahead, Playwright, незавершённые интеграции; перепроверить DONE-статусы. | IN_PROGRESS (финальная сверка после AUD-13) |
| AUD-02 | Полная изоляция тестов: `CELERY_BROKER_URL`/`CELERY_RESULT_BACKEND`/eager, temp media/backups, тесты изоляции, базовый полный прогон. | DONE (полный базовый `bash scripts/check-local.sh` — 836 passed in 610.32s; часть AUD-изменений внесена после старта прогона, финальный полный прогон — в AUD-13) |
| AUD-03 | Мониторинг: DNS/IP/SRV, атомарный sampler и backoff. | DONE (AUD-03.1–03.5 проверены: apps/monitoring 83 passed, apps/monitoring apps/catalog 387 passed) |
| AUD-04 | Веб-паук: Scrapy в зависимостях, штатный runner вместо RunnerUnavailable, хранение DiscoveredFact, исправить Celery timeout/time_limit, интеграционный тест с фикстурой. | IN_PROGRESS (штатный SafeFetcher-runner, DiscoveredFact, time_limit и тесты готовы: test_runs 25 passed; Scrapy-адаптер ещё не добавлен) |
| AUD-05 | Модерация: propose_change/list_pending, crawler→moderation, дедупликация и provenance. | DONE (AUD-05.1–5, 203 passed; применение связанных полей отдельно в AUD-06) |
| AUD-06 | Применение/откат: mods, modpack, wipes, gameplay, links; частичное принятие, блокировки, массовые dry-run/execute. | IN_PROGRESS (AUD-06.1 таксономия, AUD-06.3–06.9 применены/откат/частичное принятие/блокировки/batch DONE; `test_decide_mods.py test_decide_wipes.py test_decide_gameplay.py test_batch.py` — 26 passed; modpack/links отложены как спорные и требуют решения владельца) |
| AUD-07 | Backup: pg_dump/psql в образе, общие private/media volumes web+worker, согласованный manifest, конкурентный экспорт, зависшие задания, очистка. | DONE (20.12.2026): Dockerfile/Compose volumes, manifest/checksums, атомарное задание и ошибка enqueue подтверждены; зависшие `queued`/`running` старше `BACKUP_JOB_STALE_SECONDS` переводятся в `failed` (`export_timeout`) и разблокируют экспорт (AUD-07.6), очистка истёкших архивов работает (AUD-07.7); `test_stale_jobs.py test_export.py test_status_download.py` — 23 passed, Ruff OK) |
| AUD-08 | Восстановление: отдельный Compose, сквозной экспорт worker→web, restore БД+media, повторный экспорт, инструкция. | DONE (20.12.2026): single-host production по ADR-0009; фактический restore production-dump в temp DB выполнен в PH-03c (counts совпали: 7 серверов/227 модов/7 вайпов/75 предложений, temp DB удалена), инструкция `docs/BACKUP_RESTORE.md`; archive-тесты 4 passed, restore-rehearsal с pg_dump локально не запускался из-за отсутствия бинарника pg_dump вне контейнера |
| AUD-09 | Админка: создание серверов/endpoint/связей, управление источниками и одобрением, предложения, права/CSRF/HTTP. | IN_PROGRESS (формы создания и источников есть; защита server_list восстановлена, матрица AUD-09.6 прошла; AUD-09.3 — прямые формы связей модов/вайпов/особенностей/ссылок/медиа/сборок добавлены в `/control/servers/<id>/edit/`, сервис `edit_server_relations`, аудит и тесты `test_server_relations.py` 2 passed) |
| AUD-10 | Сообщество: модерация отзывов/жалоб, рейтинг только approved, Comments.v1 и UI, экранирование/rate limits. | DONE (20.12.2026): сервисы/админ-UI/рейтинг только approved/жалобы/Comments.v1/UI/защита подтверждены `apps/community` — 71 passed (локальная временная PostgreSQL) |
| AUD-11 | Аудит/контракты: событие moderation decision/reject, проверка всех admin-операций, транзакционность, убрать нарушения границ модулей. | DONE (20.12.2026): `apps/audit` 68 passed (включая test_integration: create/update/conflict/archive/accept/reject/backup/validation), reject-событие `moderation.decision.rejected.v1`, откат при ошибке аудита в catalog create/update/archive, транзакционные тесты lock/rollback и batch; T-044b1 идемпотентность реализована и покрыта тестами (6662ec8) |
| AUD-12 | Playwright/T-054: библиотеки Chromium проверены в LOCAL-05; остаются фиксация зависимостей и реальные keyboard/mobile/no-JS/SEO проверки. | IN_PROGRESS |
| AUD-13 | Регрессия/T-055: полный pytest, миграции, security, ruff/scan, E2E-01..24, `docs/REGRESSION_REPORT.md`. | IN_PROGRESS (20.12.2026): отчёт `docs/REGRESSION_REPORT.md` создан; модульные прогоны passed (audit 68, dashboard relations 12, catalog/moderation/backup/dashboard 452 passed + env-only restore-rehearsal, community 71, crawler 127), ruff/scan OK; полный pytest одним запуском и E2E-01..24 остаются из-за ограничений локальной среды (нет pg_dump/playwright) |
| T-056 | Release candidate в изолированном dev Compose: build/start/migrate/health/smoke/persistence/backup restore, checklist. | TODO |
| T-057 | Production только после отдельного согласования владельца; не выполнять. | BLOCKED |

### Декомпозиция AUD-00–AUD-13

- **AUD-00.1** Сверить Git status/log/branches/ahead и не трогать `MIGRATE-TO-RPI.md`; **AUD-00.2** прочитать AGENTS/PROJECT/ARCHITECTURE/DESIGN/SECURITY/CONTRACTS/SPEC; **AUD-00.3** зарегистрировать карточки; **AUD-00.4** каждый шаг: IN_PROGRESS → реализация → целевые+смежные тесты → docs → diff/scan → DONE → отдельный коммит → HANDOFF.
- **AUD-01.1** Исправить HANDOFF Git/ahead/Playwright/блокеры; **AUD-01.2** перепроверить T-020–054; **AUD-01.3** синхронизировать CONTRACTS/SPEC/CHANGELOG/ACCESSIBILITY_SEO_REPORT, вернуть зависимости T-054, зарегистрировать CRAWLER-07/09 и admin-сценарии.
- **AUD-02.1** Изолировать env в check-local.sh/config; **AUD-02.2** изолировать Celery broker/result/eager; **AUD-02.3** temp media/backups; **AUD-02.4** тесты изоляции; **AUD-02.5** полный базовый `bash scripts/check-local.sh` с фиксацией результатов.
- **AUD-03.1** Проверка DNS/IP/SRV и закрепление адреса в Java/Bedrock; **AUD-03.2** атомарный sampler без гонки; **AUD-03.3** backoff и concurrency limit; **AUD-03.4** границы модулей; **AUD-03.5** тесты `apps/monitoring apps/catalog`.
- **AUD-04.1** Инвентаризация crawler; **AUD-04.2** добавить Scrapy и сохранить SSRF/robots/лимиты; **AUD-04.3** штатный runner/процесс; **AUD-04.4** исправить `hard_time_limit`→`time_limit` и зависшие running; **AUD-04.5** миграция/хранение DiscoveredFact; **AUD-04.6** обработка ошибок/повторов; **AUD-04.7** сквозной интеграционный тест с подменой только транспорта.
- **AUD-05.1** Реализовать `propose_change`/`list_pending`; **AUD-05.2** сравнение с каталогом и provenance; **AUD-05.3** группировка diff; **AUD-05.4** дедупликация без блокировки повторных изменений; **AUD-05.5** связать crawler→moderation→UI.
- **AUD-06.1** Описать пути и типы изменений (DONE); **AUD-06.2** modpack (BLOCKED — спорная семантика primary-modpack и кросс-поля); **AUD-06.3** mods add/remove/version (DONE); **AUD-06.4** wipes (DONE); **AUD-06.5** gameplay (DONE; links BLOCKED — нет классификации link_type); **AUD-06.6** частичное принятие (DONE); **AUD-06.7** блокировки для связанных полей (DONE); **AUD-06.8** откат каждого типа (DONE: revert-тесты mods/wipes/gameplay); **AUD-06.9** batch preview/execute единые проверки и тесты (DONE: `test_batch.py`, 6 тестов).
- **AUD-07.1** pg_dump/psql в Dockerfile; **AUD-07.2** общие private/media volumes; **AUD-07.3** media worker; **AUD-07.4** согласованный manifest/checksums; **AUD-07.5** атомарный BackupJob и ошибка брокера; **AUD-07.6** зависшие задания; **AUD-07.7** очистка; тесты `apps/backup apps/audit`.
- **AUD-08.1** отдельный Compose; **AUD-08.2** синтетические данные; **AUD-08.3** экспорт через HTTP/worker; **AUD-08.4** restore+verify; **AUD-08.5** повторный экспорт; **AUD-08.6** BACKUP_RESTORE.md.
- **AUD-09.1** создание серверов; **AUD-09.2** endpoint; **AUD-09.3** modpack/mods/wipes/gameplay/links/media; **AUD-09.4** источники и одобрение; **AUD-09.5** UI предложений; **AUD-09.6** матрица 403/успех и CSRF/HTTP.
- **AUD-10.1** сервис решений отзывов; **AUD-10.2** admin UI; **AUD-10.3** рейтинг после модерации; **AUD-10.4** жалобы; **AUD-10.5** Comments.v1/UI; **AUD-10.6** XSS/rate limits/ownership/CSRF.
- **AUD-11.1** событие решения модерации включая reject; **AUD-11.2** аудит всех admin-операций; **AUD-11.3** транзакционность; **AUD-11.4** T-044b1 отдельно не ломать; **AUD-11.5** границы модулей через сервисы и контрактные тесты.
- **AUD-12.1** проверить Playwright/Chromium/ldd; **AUD-12.2** user-space библиотеки без root; **AUD-12.3** playwright в test-зависимостях/constraints; **AUD-12.4** keyboard; **AUD-12.5** 360/390/768/1024/1440; **AUD-12.6** HTMX/no-JS; **AUD-12.7** SEO; **AUD-12.8** закрыть T-054 только после реальных проверок.
- **AUD-13.1** полный pytest; **AUD-13.2** миграции; **AUD-13.3** безопасность; **AUD-13.4** ruff/diff/scan; **AUD-13.5** E2E-01..24; **AUD-13.6** REGRESSION_REPORT.

## 0.4 — каталог (текущий этап, только dev/test)

Согласованные правила: ветка от актуальной `origin/develop`; синтетические данные, отдельные сеть, БД и `.env.dev`; не использовать production `.env`; не менять действующие стеки, ключи, парольный вход и согласованные исключения. Рискованные действия на VPS — отдельное согласование. `Endpoint.hostname` хранит DNS-имя, IPv4 или IPv6, порт отдельно; при сохранении никаких сетевых запросов. Один шаг — один проверенный коммит; DONE только после фактического прохождения критерия и обновления HANDOFF. Откат — обратный PR через рабочую ветку; обратимость миграций проверять на пустой тестовой БД, при наличии важных данных остановиться. Для моделей в том же шаге: миграция, `migrate`, `makemigrations --check --dry-run` и `pytest apps/catalog` (для audit — `apps/audit`) на PostgreSQL; перед PR — полный `pytest`, `ruff check .`, `manage.py check`, review diff и CI.

| ID | После | Результат и критерий проверки | Статус |
|---|---|---|---|
| T-012.0 | T-009 | Ветка от `origin/develop`; карточки перенесены, запрет T-012 заменён разрешением только для dev/test; `hostname` согласован в SPEC, DATA_MODEL, TASKS. Проверка: `git merge-base --is-ancestor 5c187a3 HEAD`, `git diff --check`, согласованность документов, чистое дерево после коммита. | DONE |
| T-012a | T-012.0 | Зарегистрировать `apps.catalog`, создать `Server` по DATA_MODEL со slug, `java`/`bedrock`, версией и видимостью. Проверить создание, отказ дубликату slug на уровне БД, невалидную edition, сохранение архивной записи. Проверено на PostgreSQL в dev: `apps.catalog` 6 passed, `makemigrations --check --dry-run` — No changes detected, `migrate catalog zero` и повторный `migrate` на пустой временной БД успешны, Ruff OK. | DONE |
| T-012b | T-012a | `Endpoint`: FK, `hostname`, порт, edition, `is_primary`. Проверить DNS, IPv4, IPv6; отклонить пустой адрес, URL, порты 0/65536; принять 1/65535. Повтор нормализованных `hostname`+`port` того же сервера запрещён, у другого разрешён; без сетевого опроса. Проверено в PostgreSQL portal-dev: `apps/catalog` 30 passed, `makemigrations --check --dry-run` — No changes detected, `catalog.0002` применяется, откатывается в zero и применяется снова на пустой временной БД, `check` и Ruff OK. | DONE |
| T-013a | T-012b | `Modpack`: FK сервера, name, loader, необязательные version/loader_version и URL. Проверить связь, NULL-версию, отклонение опасной схемы URL. Проверено в PostgreSQL portal-dev: `apps/catalog` 44 passed, `check` и `makemigrations --check --dry-run` OK; миграция `catalog.0003` применена, откатана в zero и применена снова на пустой временной БД; `http/https` нормализуются, `javascript/data/file/ftp` и URL с учётными данными отклоняются валидацией и DB check; Ruff OK. | DONE |
| T-013b | T-013a | `Mod`: нормализованное имя, поиск по имени. Тест: дубль нормализованного имени отклонён, поиск находит ожидаемый мод. Проверено в PostgreSQL portal-dev: `apps/catalog` — 49 passed, `check` и `makemigrations --check --dry-run` OK; миграция `catalog.0004` применена, откатана в zero и применена снова на пустой временной БД; дубль после NFKC/casefold/пробелов отклонён валидацией и БД, поиск `search_by_name` находит ожидаемый мод; Ruff OK. | DONE |
| T-013c | T-013b | `ServerMod`: привязка мода со сборкой и без неё. Проверить повторную связь, сборку другого сервера и удаление связи без удаления мода. Проверено в PostgreSQL portal-dev: `apps/catalog` — 55 passed, `check` и `makemigrations --check --dry-run` OK; миграция `catalog.0005` применена, откатана в zero и применена снова на пустой временной БД; повтор связи с модпаком и без него отклонён валидацией и БД, модпак другого сервера отклонён, удаление связи сохраняет мод; Ruff и `git diff --check` OK. | DONE |
| T-014a | T-012b | `WipeEvent`: прошедший, объявленный, неизвестный. Проверить историю и отсутствие выдуманной даты при NULL. Проверено в PostgreSQL portal-dev: `apps/catalog` — 62 passed, `check` и `makemigrations --check --dry-run` OK; миграция `catalog.0006` применена, откатана в zero и применена снова на пустой временной БД; прошедший требует `occurred_at`, объявленный — `announced_for` без `occurred_at`, неизвестный хранит обе даты NULL, порядок истории проверен; Ruff и `git diff --check` OK. | DONE |
| T-014b | T-014a | `GameFeature`: сохранить и прочитать значение по серверу и ключу; два сервера не смешиваются. Проверено в PostgreSQL portal-dev: `apps/catalog` — 66 passed, `check` и `makemigrations --check --dry-run` OK; миграция `catalog.0007` применена, откатана в zero и применена снова на пустой временной БД; ключ нормализуется, дубль в пределах сервера отклонён валидацией и БД, одинаковый ключ у разных серверов изолирован, пустые ключ и значение отклонены; Ruff и `git diff --check` OK. | DONE |
| T-014c | T-014b | `ServerLink`: нормализация допустимого URL и отказ опасной схеме. Проверено в PostgreSQL portal-dev: `apps/catalog` — 88 passed, `check` и `makemigrations --check --dry-run` OK; миграция `catalog.0008` применена, откатана в zero и применена снова на пустой временной БД; `http/https` нормализуются, `javascript/data/file/ftp`, пустой URL и URL с учётными данными отклоняются валидацией и DB check; типы website/discord/telegram/vk поддерживаются, изоляция по серверам проверена; Ruff и `git diff --check` OK. | DONE |
| T-014d | T-014c | `MediaAsset`: сохранение тестового медиа, стабильная сортировка при равном порядке, отказ недопустимому источнику. Проверено в PostgreSQL portal-dev: `apps/catalog` — 114 passed, `check` и `makemigrations --check --dry-run` OK; миграция `catalog.0009` применена, откатана в zero (0 таблиц catalog) и применена снова (9 таблиц) на пустой временной БД; внешний http/https URL нормализуется, `javascript/data/file/ftp`, локальные пути и URL с учётными данными отклоняются валидацией и DB check; типы image/video и стабильный порядок при равном `sort_order` проверены; Ruff и `git diff --check` OK. | DONE |
| T-016a | T-012–014 | `ServerReader.v1` get/endpoint/public version. Контрактные тесты опубликованной, скрытой, архивной и отсутствующей записи; unknown не путать с пустым значением. Проверено в PostgreSQL portal-dev: `apps/catalog` — 127 passed, `check` и `makemigrations --check --dry-run` OK; опубликованный сервер отдаёт `ServerSummary`/`EndpointInfo`/версию, скрытый, архивный и отсутствующий — `NotFound`; неизвестные поля равны `None`, а не пустым значениям; выбран основной endpoint; Ruff и `git diff --check` OK. | DONE |
| T-016b | T-016a | `list_servers`: фильтры, стабильная пагинация. Проверить границы страниц, пустой результат, исключение скрытых, отсутствие роста числа запросов на запись при росте страницы. Проверено в PostgreSQL portal-dev: `pytest apps/catalog` — 148 passed, `manage.py check` и `makemigrations --check --dry-run` OK; `ServerFilters` (edition, версия, loader, мод), порядок `(name, pk)`, пустой результат, страницы за пределами, отказ невалидным page/page_size и 5 запросов при page_size 1 и 10; Ruff и `git diff --check` OK. | DONE |
| T-017a | T-016b | Светлая страница списка с GET-фильтрами и пагинацией. Django client: 200, без JS фильтры сохраняются, пустое состояние, вывод экранирован. Реализованы `apps/catalog/views.py`, `apps/catalog/urls.py`, маршрут `/catalog/`, шаблон `server_list.html`, стили в `base.html`. Проверено в PostgreSQL portal-dev: `pytest apps/catalog/tests/test_catalog_views.py` — 7 passed, `pytest apps/catalog` — 155 passed, `manage.py check`, `makemigrations --check --dry-run`, Ruff и `git diff --check` OK. | DONE |
| T-017b | T-017a | HTMX-обновление результатов: одинаковые ID и порядок с GET, доступность клавиатурой, ширина 360 px. Реализован partial `_server_results.html` с `HX-Request`-ответом только области результатов и полным GET-fallback; форма и пагинация обновляют `#catalog-results-region`, сохраняют URL через `hx-push-url`, имеют локальный `htmx.min.js` (без CDN), `role=status`/`aria-live`, клавиатурные ссылки и адаптивные стили до 360 px. Проверено в PostgreSQL portal-dev: `pytest apps/catalog/tests/test_catalog_views.py` — 12 passed, полный `pytest` — 226 passed, `manage.py check`, `makemigrations --check --dry-run`, Ruff и `git diff --check` OK. | DONE |
| T-044a | T-009 | `AuditEvent` и миграция: запись/чтение, отсутствие редактирования на уровне UI. Реализовано приложение `apps.audit`: нейтральные actor_id/actor_type (user/system), verb, target_type/target_id, request_id/job_id, before_hash/after_hash, metadata_redacted (JSON-объект до 4096 байт), created_at; DB check constraints, индексы `(actor_id, -created_at)` и `(target_type, target_id, -created_at)`, append-only на уровне модели (изменение/удаление через save/delete запрещены), регистрация в Django admin отсутствует. Проверено в PostgreSQL portal-dev: `pytest apps/audit` — 18 passed, полный `pytest` — 244 passed, `manage.py check` и `makemigrations --check --dry-run` OK; миграция `audit.0001` применена, откатана в zero и применена снова на пустой временной БД; Ruff и `git diff --check` OK. | DONE |
| T-044b | T-044a | `AuditRecorder.v1.record_event`: EventId, контрактные тесты, исключение секретов из metadata_safe. Реализовано в `apps/audit/recorder.py`: system/user-актор (положительный int или `system`, bool и пустые строки отклоняются), EventId — int pk, только `AuditEvent` без импортов бизнес-моделей, рекурсивная редакция секретных ключей (`[REDACTED]`, исходный dict не меняется), проверка обязательных полей и лимита metadata. Проверено в PostgreSQL portal-dev: `pytest apps/audit` — 46 passed, полный `pytest` — 272 passed, `manage.py check` и `makemigrations --check --dry-run` OK; Ruff и `git diff --check` OK. | DONE |
| T-044b1 | T-044b | Идемпотентность `AuditRecorder.v1` по ключу request/job: повтор не создаёт дубль, коллизия возвращает существующий EventId. Реализовано: nullable unique `AuditEvent.idempotency_key` (миграция `audit.0002`), ключ SHA-256 из актора/verb/target/request_id/job_id, опциональный `job_id` в `record_event`; повтор и гонка возвращают существующий EventId. Проверка: `makemigrations --check` OK, `pytest apps/audit` — 68 passed, Ruff OK. | DONE |
| T-015a | T-011, T-016b, T-044b | `create_server`: только admin, сервер и событие атомарно. Отказ гостю, user, inactive; при ошибке аудита запись откатывается. Реализовано в `apps/catalog/editor.py`: `ServerEditor.v1.create_server` проверяет активного admin (`catalog.manage`), принимает whitelist полей, создаёт `Server` и событие `AuditRecorder` в одной транзакции (ошибка аудита откатывает запись). Проверено в PostgreSQL portal-dev: `pytest apps/catalog/tests/test_server_editor_create.py` — 30 passed, `pytest apps/catalog` — 190 passed, `manage.py check` и `makemigrations --check --dry-run` OK; Ruff и `git diff --check` OK. | DONE |
| T-015b | T-015a | `update_server`: expected_version, инкремент версии, событие. Две записи одной версии → один успех и один Conflict без перезаписи. Реализовано в `apps/catalog/editor.py`: `ServerEditor.v1.update_server` проверяет активного admin, whitelist patch, сравнивает `expected_version` и выполняет условный `UPDATE ... WHERE version=expected_version` в транзакции с `AuditRecorder` (`server.updated.v1`); ошибка аудита откатывает изменение, устаревшая версия/гонка даёт `Conflict(expected_version, current_version)` без перезаписи. Проверено в PostgreSQL portal-dev: `pytest apps/catalog/tests/test_server_editor_update.py` — 46 passed, полный `pytest` — 348 passed, `manage.py check` и `makemigrations --check --dry-run` OK; Ruff и `git diff --check` OK. | DONE |
| T-015c | T-015b | `archive_server`: только admin, запись и связи сохранены, публичное чтение скрывает архив, событие. `apply_approved_patch` не объявлять готовым до контекста одобренной модерации. Проверено в PostgreSQL portal-dev: `test_server_editor_archive.py` — 28 passed, полный `pytest` — 376 passed, `check` и `makemigrations --check --dry-run` OK; оптимистическая блокировка/конкурентный тест, откат при ошибке аудита, связи и скрытие из публичного чтения подтверждены; Ruff и `git diff --check` OK. `apply_approved_patch` остаётся нереализованным. | DONE |
| T-018a | T-015c, T-016a | Публичный detail reader и `/servers/<slug>/`: блок «Основное» (название, издание, версия, описание, безопасный логотип, основной IP:порт). Только published; hidden/archived/missing → 404, POST → 405, no-JS, экранирование; пустое состояние без фиктивных данных. Проверка: `pytest apps/catalog/tests/test_server_detail_views.py` — 13 passed, `pytest apps/catalog` — 277 passed в PostgreSQL portal-dev, `check`, `makemigrations --check --dry-run`, Ruff, `git diff --check` OK. Реализованы `ServerReader.get_server_detail`/`ServerDetail`, маршрут `/servers/<slug>/` и `server_detail.html`. Риск/откат: аддитивный DTO/шаблон/маршрут, revert шага. | DONE |
| T-018b | T-018a | Блок «Моды и сборки»: загрузчики/модпаки, список модов и ссылка на сборку; пустой список и отсутствие данных различаются, опасные URL не выводятся. Проверка: HTTP 200 с данными и пустое состояние, экранирование, `pytest apps/catalog`. **DONE:** `get_server_detail` расширен `ModpackInfo`/`ModInfo` (`modpacks`/`mods`), секция `#modi-i-sborki` в `server_detail.html`; `test_server_detail_views.py` — 16 passed, `pytest apps/catalog` — 280 passed, check/migrations OK. | DONE |
| T-018c | T-018b | Блок «Вайпы»: последний, история, следующий только при подтверждённом announced; изменения модпака только по данным. Проверка: статусы occurred/announced/unknown и пустое состояние без выдуманных дат. **DONE:** `ServerReader.get_server_detail` расширен `WipeInfo`, полями `wipes`/`last_wipe`/`next_wipe` (последний `occurred`, ближайший `announced`, история всех событий, `unknown` без дат); в `server_detail.html` секция `#vaipy` с последним/следующим/историей, статусами, экранированием и пустыми состояниями, «Изменения модпака» без данных; `test_server_detail_views.py` — 20 passed, `pytest apps/catalog` — 284 passed, check/migrations OK. | DONE |
| T-018d | T-018c | Блок «Мониторинг»: онлайн/оффлайн, игроки/максимум, графики 24ч/7д/30д; при отсутствии StatusReader — честное «нет данных», без вымышленных чисел. Проверка: HTTP 200 с пустым и заполненным статусом. | DONE |
| T-018e | T-018d | Блок «Особенности»: GameFeature key/value сервера, отсутствующие данные — «нет данных». Проверка: вывод значений, изоляция данных другого сервера, экранирование. | DONE |
| T-018f | T-018e | Блок «Медиа»: MediaAsset image/video в стабильном порядке и ссылки website/discord/telegram/vk; опасные источники не выводятся. Проверка: порядок, типы, пустое состояние. | DONE |
| T-018g | T-018f | Блок «Сообщество»: оценки/отзывы/комментарии/жалобы/история модерации; пока модули не реализованы — честное «раздел ещё не подключён/нет данных», без фиктивных значений. Проверка: HTTP 200 и отсутствие выдуманных чисел. | DONE |
| T-018h | T-018g | Блок «Источники»: изменения веб-паука, ссылка-источник, даты обнаружения/одобрения; при отсутствии данных — честное «нет данных». Итоговый UI-тест всех восьми секций и no-JS, закрытие T-018. Проверка: полный pytest catalog, check, миграции, Ruff, diff. | DONE |

T-018 декомпозирован на T-018a–T-018h без выдуманных данных. Отдельно вне каталога: NET-01 (внешняя доступность), REL-01/REL-02 (пути данных и первый откат с `0.1.0`) — до S13, но они не блокируют каталог в dev. S13 остаётся BLOCKED до отдельного разрешения на конкретный SHA.

## 0.3 — повторный аудит REV

Один ID — один проверенный коммит. Только изолированный test с синтетическими данными. Откат — revert своего изменения через PR, для стенда — предыдущий исправный комплект без удаления данных. Не менять существующие роли, секреты и production. FIX-041 подтверждён только для web, FIX-042 — только на синтетической таблице до REV-08/04.

| ID / модуль | После | Результат и критерий проверки | Статус |
|---|---|---|---|
| REV-01 Git | S14 | 2dedd18 и 04ffdc3: gh pr view 6 MERGED 458d806, 3 checks pass, git show origin/develop:HANDOFF.md и TASKS подтверждают S14 и блокировку S13 | DONE |
| REV-02 Docker | — | git check-ignore и Docker COPY: .private и *.sql.gz в корне и вложенный архив исключены, контрольный файл есть, оба примера env в Git | DONE |
| REV-03 backup | REV-02 | scripts/backup.sh: rev02 umask 022 stat 600, gzip -t OK, имитация частичного вывода с exit 9 сохраняет SHA256 старого архива | DONE |
| REV-04 backup | REV-03 | rev02: восстановление Django под другой ролью psql ON_ERROR_STOP, migrate --check, ORM OK, SHA256 пользователей и миграций совпал, gzip -t отклонил обрезанный поток | DONE |
| REV-05 dev | — | Код 59f48e5 без prod env; config -q, inspect revision, ps Networks rev02_default, pytest 49 passed, Ruff, check, makemigrations --check --dry-run OK | DONE |
| REV-06 deploy | REV-05 | git archive 506d91a без Git на цели: SHA256 Compose fc63eea8 совпал, inspect web/worker/beat git-506d91a… ID 0b21488a; bash -n OK, при неверной сумме и отсутствии манифеста отказ до up | DONE |
| REV-07 Celery | REV-06 | rev02 start_period 150s: up --force-recreate --wait --wait-timeout 300 OK; STOP 165с worker → unhealthy только worker, beat → оба (нет задач); после каждого CONT через 80с оба healthy | DONE |
| REV-08 deploy | REV-06/07 | rev02 switch.sh 506d91a→3ed053d→506d91a с разными образами и Compose: inspect web/worker/beat, curl ready и status ready, ORM rev04 сохранён; без прежнего Compose отказ до смены | DONE |
| REV-09 accounts | REV-05 | rev02 pytest apps/accounts/tests/test_user_model.py: 18 passed, четыре метода отклоняют отсутствующий, пустой и пробельный email до записи, валидный принят | DONE |
| REV-10 accounts | REV-05 | rev02 pytest 66 passed, Ruff OK: superuser admin, конфликт до записи, оба метода, флаги, полномочия, staff без повышения | DONE |
| REV-11 docs | REV-04/05/08 | TESTING, OPERATIONS, FIX-041/042, S08 сверены с журналом и origin/develop (20 с против целевых 150 с); bash -n, check и миграции OK | DONE |
| REV-12 nginx | merge | После a2d48b4 только nginx портала: nginx -t и reload OK, GET /, /login/, 404, CSS → 200/200/404/200, три заголовка по одному, HSTS сохранён, HTTP → HTTPS 301. Откат — закрытая копия после nginx -t | DONE |

## 0.2 — план повторной приёмки

Один шаг — один проверенный коммит. Если не указано иное, зависимость — предыдущий шаг; проверки только в изолированном dev, без изменения публичных контрактов. Откат кода — revert шага, данные не удалять.

| ID / модуль | Результат и проверка | Статус |
|---|---|---|
| S01 ops | По согласованию владельца после аудита: fstat подтвердил обычный файл проекта, владельца и одну ссылку; fchmod и повторный fstat: 0644 → 0600. Доступ обратно не расширять. | DONE |
| S02 ops | После S01 проверены метаданные через find -printf: 28 обычных файлов, дамп 0600, архив исходников и 26 скриптов 0644 (доступны для чтения другим локальным пользователям при доступе к каталогу). Содержимое не читали, удаление отдельно. | DONE |
| S03 docs | Матрица ниже; Python re.findall + assert по ID: 42 FIX без исключённых и 11 T, diff --check OK. | DONE |
| S04 CI | bash .github/scripts/check_leaks.sh: чистый репозиторий 0, Markdown и удалённый из HEAD тестовый токен 1 без значения, вне Git 2. | DONE |
| S05 accounts | pytest apps/accounts с обновлённым тестом в dev: 40 passed, Ruff OK, DTO сверен. | DONE |
| S06 celery | dev: STOP 165с → оба unhealthy, CONT → оба healthy; Ruff OK. | DONE |
| S07 backup | Две временные dev-БД: pg_dump → psql ON_ERROR_STOP, 100 строк и контрольная сумма совпали, БД удалены. | DONE |
| S08 db | up --wait --force-recreate --no-deps db: 9a6996f922cc → d54e282cd8ee, тот же portal-dev_pgdata, маркер совпал, тестовая таблица удалена. | DONE |
| S09 deploy | Исправлены SSL, приоритет env, сборка git archive с OCI revision. Dev inspect 2b029f3, config --images: три совпадения. | DONE |
| S10 deploy | Dev web f21fb572→ee0c95e2→f21fb572, inspect и ready 200 трижды. Web/worker/beat совпадают с тегом dev; после временного unhealthy при холодном старте все healthy. | DONE |
| S10a dev | Стартовый период Celery 150s; совместный up --force-recreate --wait worker beat → оба Healthy. | DONE |
| S11 docs | git grep без прежних маркеров, git log -G: пять исторических файлов, риск принят. TopologicalSorter: 57 карточек без циклов. | DONE |
| S12 QA | dev 49 passed, Ruff, check, миграции, review diff, scan OK; PR #5 на 8c61b3e все три checks pass. Merge после повторного CI. | DONE |
| S13 ops | Владелец отложил deploy. Для возобновления нужны разрешение, inspect SHA, check --deploy и HTTP; откат с прежним Compose и образом. | BLOCKED |
| S14 QA | По решению владельца без S13: gh pr view 5 MERGED e5995f4, git log подтвердил S01–S12, включая S10a; матрица и HANDOFF сверены. Старая версия: 5 healthy, HTTPS /, /login/, /health/ready → 200. Остановка. | DONE |

### S11 — уточнение составных карточек (историческая декомпозиция)

Слева направо — отдельные коммиты a,b,… после зависимостей карточки и предыдущего подшага. Модуль, границы и откат наследуются; каждый результат проверять отдельным сценарием ниже в dev плюс критерий родителя при закрытии.

- T-012: Server (дубликат slug запрещён); Endpoint (повтор пары адрес/порт одного сервера запрещён).
- T-013: Modpack (FK сервера); Mod (поиск по имени); ServerMod (нет повторной связи).
- T-014: WipeEvent (дата неизвестна); GameFeature (значение читается); ServerLink (опасная схема отклонена); MediaAsset (порядок стабилен).
- T-018: отдельный рендер каждого из восьми блоков по SPEC, для каждого HTTP 200 с данными и пустое состояние без вымышленных фактов.
- T-031: моды; сборки; особенности — сверить каждый список с фикстурой и пустой страницей.
- T-035: принять; отклонить; частично принять — сверить изменённые поля и журнал для каждого решения.
- T-036: конфликт версии (нет записи); блокировка поля (не изменено); откат (прежнее значение).
- T-038: Review; Report; Comment — для каждой сущности проверить начальный статус и запрет чужой правки.
- T-041: Category (связь); Article (скрытый draft); Revision (предыдущий текст сохранён).
- T-043: категории (фильтр); список (пагинация); поиск (нет черновиков); sitemap (только опубликованные).
- T-045: каталог; решения; экспорт — одно событие на каждое успешное действие.
- T-049: журнал; пользователи; ручная правка — каждый маршрут user 403, admin 2xx.
- T-051: дамп (читается); media (состав совпадает); manifest (подмена обнаружена).
- T-052: статус (переходы); скачивание (user 403); очистка (истёкший файл отсутствует).
- T-054: контраст (WCAG AA); no-JS и HTMX (одинаковый результат); 360px (нет горизонтальной прокрутки); SEO (canonical).
- T-057: разрешение (запись решения); релиз (тег у проверенного SHA); выкладка (ready 200).

## Строгие правила

- **При появлении любой задачи** разбить её на малые шаги; для каждого указать **действие, конкретный ожидаемый результат, критерии готовности, способ проверки, зависимости, риски/откат**. Нельзя писать просто «реализовать X».
- Каждому малому шагу соответствует **отдельный Git-коммит после успешных тестов**. Статус DONE только после проверки; в ходе работы заполнить фактические команды/коммиты.
- **Ни одно действие этого backlog не даёт права самостоятельно изменять production** — сначала согласовать общий план, production-деплой отдельно.
- Первые шаги ниже — seed backlog. Фактические названия тестовых команд, файлы и paths уточняются по реальному коду и появляются в карточках по `docs/templates/TASK_TEMPLATE.md`.
- Формат статусов: `[ ] TODO`, `[~] IN_PROGRESS`, `[!] BLOCKED`, `[x] DONE` (в Markdown отмечать понятным текстом).

## Приоритет на старт

**Текущий этап — 0.4 (каталог в dev/test).** Порядок: T-012 → T-013 → T-014 → T-016/T-017, T-044 → T-015; T-018 после моделей и reader. Custom User (T-009) уже выполнен до прикладных миграций; это правило сохраняется для всех будущих моделей.

## Инфраструктура VPS (выполнено 2026-12-17, детали — в приватной ops-документации вне Git)

- **I-001..I-004 (DONE):** доступ и HTTPS согласованы; детали вне Git.

## Этап 0.1 — стабилизация (FIX)

Правила этапа: один FIX = один проверенный коммит; проверки — только в изолированном dev/test-окружении.

| ID | Задача | Результат / проверка | Статус |
|---|---|---|---|
| FIX-001 | История Git | S04: все доступные ревизии без совпадений по сигнатурам | DONE |
| FIX-002 | Публичные документы | S11, история принята | DONE |
| FIX-003 | Приватная ops-документация вне Git | `.private/` в `.gitignore`, детали сохранены локально | DONE |
| FIX-004 | Удалить устаревший API-ключ Tokenator | `~/.config/opencode/opencode.json` без провайдера и ключа | DONE |
| FIX-006 | Проверить настройки Django production | чек-лист security settings, тесты secure-cookies | DONE |
| FIX-007 | Проверить порты и изоляцию контейнеров | с хоста опубликованы только loopback-порты web; БД/Redis без публикации | DONE |
| FIX-008 | Проверить nginx/HTTPS/сертификаты/заголовки | валидный сертификат, 301, HSTS/headers, renew dry-run | DONE |
| FIX-009 | Ревизия всех задач TASKS | граф S11 | DONE |
| FIX-010 | Перепроверить критерии приёмки T-001–T-011 | таблица соответствия, остаток — в IN_PROGRESS | DONE |
| FIX-011 | Вернуть незавершённые задачи из DONE | статусы исправлены | DONE |
| FIX-012 | Исправить зависимости и порядок задач | T-015 зависит от T-044 (AuditEvent) | DONE |
| FIX-013 | Декомпозировать крупные задачи | подшаги S11 | DONE |
| FIX-014 | Синхронизировать HANDOFF с фактом | ветка/коммит/статусы/тесты актуальны | DONE |
| FIX-015 | Актуализировать README/PROJECT/ARCHITECTURE | статусные строки «код не создан» исправлены | DONE |
| FIX-016 | SPEC/CONTRACTS/DATA_MODEL | PublicProfile или None, S05 | DONE |
| FIX-017 | Зафиксировать согласованные исключения в ADR | ADR: prod-разработка на одном VPS, доступ и HTTPS | DONE |
| FIX-018 | Синхронизировать CHANGELOG | границы восстановления S11 | DONE |
| FIX-019 | Исключить production-реквизиты в тестах | тесты не используют prod `.env`/сеть | DONE |
| FIX-020 | Отдельное тестовое окружение | `pytest` в `portal-dev` через dev-compose | DONE |
| FIX-021 | Негативные CSRF-тесты | POST без токена → 403 | DONE |
| FIX-022 | Тесты cookies/сессии | Secure/HttpOnly/SameSite проверены | DONE |
| FIX-023 | Проверка обязательности email | `create_user` без email → ошибка | DONE |
| FIX-024 | Матрица полномочий | все права/роли/аноним/неактивный S05 | DONE |
| FIX-026 | Health 503 интеграционно в dev | останов redis/dev → 503, запуск → 200 | DONE |
| FIX-028 | Зафиксировать версии зависимостей | точные версии в `pyproject.toml`, полный `constraints.txt` (+`PIP_CONSTRAINT` в Dockerfile); образ собирается | DONE |
| FIX-029 | Полный регрессионный прогон | `pytest`, `ruff`, `makemigrations --check` в dev | DONE |
| FIX-030 | GitHub Actions CI | workflow запускается на PR | DONE |
| FIX-031 | CI: pytest/ruff/migrations | job зелёный | DONE |
| FIX-032 | CI: проверка утечек секретов | S04: fetch-depth 0, негативные проверки прошли | DONE |
| FIX-033 | CI: аудит уязвимостей зависимостей | pip-audit job выполняется | DONE |
| FIX-034 | Обязательные checks в ruleset | PR не мержится при красном CI | DONE |
| FIX-035 | Git Flow/PR-шаблон | PR #5, gh pr view: 6 отметок | DONE |
| FIX-036 | Аудит ресурсов VPS | CPU/RAM/swap/disk отчёт и выводы | DONE |
| FIX-037 | Лимиты ресурсов контейнеров | mem/cpu limits в compose, стек healthy | DONE |
| FIX-038 | Ротация Docker-логов | json-file max-size/max-file | DONE |
| FIX-039 | Healthchecks worker/beat | S06: tick и исполнение задания, dev | DONE |
| FIX-040 | Образ по Git | нет revision, S09/S13 | IN_PROGRESS |
| FIX-041 | Deploy/rollback | REV-08: web/worker/beat A→B→A в test | DONE |
| FIX-042 | Backup/restore | REV-04: синтетическая Django БД, другая роль, ORM и SHA256 | DONE |
| FIX-043 | Сохранность данных | S08: recreate dev, маркер сохранён | DONE |
| FIX-044 | Усилить AGENTS/контекст | правила и обязательное сжатие контекста закреплены | DONE |
| FIX-045 | Итоговый аудит стабилизации | S14: результаты dev не перенесены на production, FIX-040 остаётся открытым | DONE |

Повторная приёмка S03 (доказательства относятся к PR4 и предыдущим прогонам):

- T-001–004: check и сборка без root по карточкам, оба стека healthy; T-005 требует исправления SSL в S09; T-006 — Redis 503→200; T-007 — 35 passed, Ruff и миграции; T-008 — повторить шаблон; T-009 — создание пользователей и чистая тестовая БД CI вместо старого запуска в prod-сети; T-010 — 8a6879a; T-011 — GET вместо POST, S05.
- FIX-003/004: ignored и проверка конфигурации; 006–008: bd824bc, проверка портов, HTTPS и целевой renew; 010/011/014: настоящая сверка и HANDOFF; 012/015/017: 602c27a и cbcd2b6.
- FIX-019/020/026/029: 5f9b3ca и финальный dev-прогон; 021–023: 8a6879a, 1557c51; 028: 915e4a4; 030/031/033/034: jobs PR4 и ruleset; 036–038: отчёт HANDOFF и eebef5b; 044: bde942d.

**Исключено владельцем:** FIX-005 (проверка SSH-конфигурации), FIX-025 (rate limit входа), FIX-027 (отдельная проверка миграций на чистой БД). Ключ постоянного канала — согласованное исключение.

## Шаги

### T-001 — Создать минимальный Django-проект с pyproject и модульной структурой apps/

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** —
- **Действие:** Создать минимальный Django-проект с pyproject и модульной структурой apps/.
- **Ожидаемый результат:** manage.py, settings, apps/, pytest config.
- **Критерий приёмки / проверка:** `python manage.py check` и `pytest --collect-only` завершаются 0.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** локально в `.venv` (Python 3.12, Django 5.2.20): `python manage.py check` → `System check identified no issues (0 silenced)`; `pytest --collect-only` → 2 tests collected, exit 0; `pytest` → 2 passed; `ruff check .` → All checks passed. Коммит: см. `git log` (`feat(foundation): bootstrap Django project [T-001]`).
- **Примечание:** settings читают `DJANGO_*`/`POSTGRES_*` из окружения; `AUTH_USER_MODEL` пока стандартный — T-009 должен быть выполнен до прикладных миграций.

### T-002 — Добавить Dockerfile для Django/worker с непривилегированным runtime

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** 001
- **Действие:** Добавить Dockerfile для Django/worker с непривилегированным runtime.
- **Ожидаемый результат:** Собираемый образ Django (`prod`/`dev` targets), пользователь `app` UID 10001.
- **Критерий приёмки / проверка:** `docker build` успешен, процесс не root.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** на VPS в каталоге приложения: `docker build --target prod -t mmp-web:0.1.0 .` → Successfully built/tagged; `docker run --rm mmp-web:0.1.0 id` → `uid=10001(app) gid=10001(app)`; `docker run --rm mmp-web:0.1.0 python manage.py check` → no issues. Коммит: `feat(foundation): add multi-stage Dockerfile [T-002]`.

### T-003 — Создать Compose development с web/db/redis/worker/beat

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** 002
- **Действие:** Создать Compose development с web/db/redis/worker/beat.
- **Ожидаемый результат:** `compose.dev.yaml` (project `portal-dev`, собственные network/volume, `localhost:<dev-port>`, `.env.dev` без production-секретов), `.env.dev.example`.
- **Критерий приёмки / проверка:** `docker compose -p portal-dev -f compose.dev.yaml config` и `up -d` успешны.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`. Откат: `docker compose -p portal-dev -f compose.dev.yaml down` (volume `portal-dev_pgdata` не удалять без согласования).
- **Фактические тесты / коммит:** на VPS: `docker compose -p portal-dev -f compose.dev.yaml config -q` → ok; `up -d --build` → 5 сервисов; `ps` → db/redis healthy, web/worker/beat Up; `migrate` → OK (accounts.0001 → admin/sessions); `curl localhost:<dev-port>/health/live` → 200; `/health/ready` → 200 (database/redis true); сети `portal-dev_default` и `portal-prod_default` раздельны, volume `portal-dev_pgdata` и `portal-prod_pgdata` раздельны. Production `.env`/БД/порт не затрагивались.

### T-004 — Создать production Compose с proxy, секретами и раздельными томами

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** 003
- **Действие:** Создать production Compose с proxy, секретами и раздельными томами.
- **Ожидаемый результат:** `compose.prod.yaml` (portal-prod: web, db, redis, worker, beat; БД/Redis без публикации портов; named volume `pgdata`; `.env` с секретами вне Git); на host опубликован только `localhost:<prod-port>` для nginx.
- **Критерий приёмки / проверка:** `docker compose -p portal-prod -f compose.prod.yaml config -q`; `docker compose ps` — healthy; нет публикаций 5432/6379.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** на VPS: `docker compose -p portal-prod -f compose.prod.yaml config -q` → ok; `up -d --build` → 5 сервисов; `ps` → db/redis healthy, web healthy (healthcheck `/health/live`), worker/beat Up; `migrate` — OK (auth/sessions/contenttypes); `collectstatic` — 127 файлов; `ss` публикует только `localhost:<prod-port>` (БД/Redis без host-портов). Примечание: `DJANGO_SSL_REDIRECT=0`, т.к. HTTP→HTTPS редиректит nginx; `DJANGO_ALLOWED_HOSTS` включает `127.0.0.1,localhost` для healthcheck; beat пишет schedule в `/tmp`; каталоги static/media принадлежат UID 10001.

### T-005 — Добавить env.example и документировать конфиг без секретов

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** 003,004
- S09/S12: SSL_REDIRECT=1 в инструкции и примере, dev startup и check OK, scan OK.
- **Действие:** Добавить env.example и документировать конфиг без секретов.
- **Ожидаемый результат:** Полный список имен переменных и defaults для dev.
- **Критерий приёмки / проверка:** `git grep` не находит реальные токены; startup с тестовыми env.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** добавлены `.env.example` (все имена переменных) и таблица в `docs/OPERATIONS.md`; `git grep` по реальным секретам (`sk-tkn`, `sk-`, приватные ключи) — пусто (проверено перед коммитом). Startup с тестовыми env проверяется при первом запуске compose (T-004).

### T-006 — Добавить health endpoints и структурированные логи

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** 003
- **Действие:** Добавить health endpoints и структурированные логи.
- **Ожидаемый результат:** `/health/live` и `/health/ready` без секретов; JSON-логи.
- **Критерий приёмки / проверка:** Интеграционный тест кодов 200/503 и `docker compose ps`.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** локально: `pytest` → 8 passed (live 200, POST 405, ready 200/503 через mock БД/Redis, JSON-форматтер); `manage.py check` → no issues; `ruff check .` → All checks passed. На VPS после запуска compose: `curl http://localhost:<prod-port>/health/live` → 200; `curl .../health/ready` → 200 `{"status":"ready","checks":{"database":true,"redis":true}}`; `curl --resolve portal.example.org:443:127.0.0.1 https://portal.example.org/health/live` → 200; `docker compose ps` → web `(healthy)`. Интеграционная проверка 503 на недоступной БД/Redis — не выполнялась (отдельный негативный сценарий).

### T-007 — Настроить pytest-django, lint, миграционные проверки

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** 003
- **Действие:** Настроить pytest-django, lint, миграционные проверки.
- **Ожидаемый результат:** Базовый quality gate (`dev`-образ с pytest/ruff; конфиг в `pyproject.toml`; кэши не пишутся в `/app`).
- **Критерий приёмки / проверка:** `pytest`, `ruff check`, `makemigrations --check --dry-run` проходят.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** на VPS в `dev`-образе `mmp-web:dev`: `docker run --rm mmp-web:dev pytest` → 8 passed; `docker run --rm mmp-web:dev ruff check .` → All checks passed; `docker run --rm mmp-web:dev python manage.py makemigrations --check --dry-run` → No changes detected; `manage.py check` → no issues. Команды зафиксированы в `docs/TESTING.md`.

### T-008 — Настроить Git Flow protected-branch process и шаблоны MR

- **Статус:** DONE · **Модуль:** `foundation` · **Зависит от:** 001
- S12: feature/stabilization-02 → develop, PR #5 по шаблону, обязательные проверки прошли.
- **Действие:** Настроить Git Flow protected-branch process и шаблоны MR.
- **Ожидаемый результат:** Договорённые правила и шаблон code-review.
- **Критерий приёмки / проверка:** Проверить структуру веток и чек-лист на тестовом feature.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** репозиторий `github.com/AsianMoscow/minecraft-mod-portal` создан и по решению владельца переведён в public; ветки `main`, `develop`, `feature/T-001-foundation` запушены. Ruleset `protect-main-develop` (id 29773745): active, `refs/heads/main` и `refs/heads/develop`, правила `deletion`, `non_fast_forward`, `pull_request` (0 обязательных approvals, bypass_actors пуст, `current_user_can_bypass=never`). Добавлен `.github/pull_request_template.md`. Первый PR feature → develop — см. журнал GitHub.

### T-009 — Создать custom User до миграций других приложений

- **Статус:** DONE · **Модуль:** `accounts` · **Зависит от:** 001
- **Действие:** Создать custom User до миграций других приложений.
- **Ожидаемый результат:** модель `accounts.User` (наследник `AbstractUser`, уникальные `username` и `email`), `AUTH_USER_MODEL=accounts.User`, миграция `accounts.0001_initial`, приложение `apps.accounts`.
- **Критерий приёмки / проверка:** Тест create_user/create_superuser, migrate пустой БД.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`. Смена `AUTH_USER_MODEL` после применённых `admin`/`auth` миграций требует чистой БД; сброс пустой БД `mmp` согласован владельцем через форму 2026-12-17 (volume не удалялся).
- **Фактические тесты / коммит:** в `dev`-образе на VPS с тестовой БД (`--network portal-prod_default`, `POSTGRES_HOST=db`): `pytest` → 12 passed (create_user/create_superuser, уникальность email, AUTH_USER_MODEL); `ruff check .` → ok; `makemigrations --check --dry-run` на чистой тестовой БД ошибок не даёт (на старой prod-БД была `InconsistentMigrationHistory`, исправлено согласованным пересозданием базы). На VPS после пересборки образа и пересоздания пустой БД: `migrate` → `accounts.0001_initial` применена до `admin.0001_initial`, все сервисы Up/healthy, `/health/ready` → 200.

### T-010 — Реализовать login/logout и session policy

- **Статус:** DONE · **Модуль:** `accounts` · **Зависит от:** 009
- **Действие:** Реализовать login/logout и session policy.
- **Ожидаемый результат:** Защищённые представления и CSRF формы.
- **Критерий приёмки / проверка:** Тест аноним/авторизован, cookie Secure на production.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** добавлены `/login/` (LoginView + `registration/login.html` с CSRF), `/logout/` (только POST), публичная главная `/` с шаблоном `base.html` (светлая тема), `LOGIN_URL`/`LOGIN_REDIRECT_URL`/`LOGOUT_REDIRECT_URL`, `SESSION_COOKIE_HTTPONLY=True`, `SameSite=Lax`, `SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE` = `not DEBUG` (в production `1` из `.env`). В `dev`-образе на тестовой БД: `pytest` → 25 passed (включая login/logout/CSRF/403); `ruff` ok; `makemigrations --check` — No changes. На VPS prod после пересборки и `migrate` (accounts.0002): `/` → 200, `/login/` → 200, `/health/ready` → 200.

### T-011 — Реализовать роли admin/user и permission guard

- **Статус:** DONE · **Модуль:** `accounts` · **Зависит от:** 010
- **Действие:** Реализовать роли admin/user и permission guard.
- **Ожидаемый результат:** Сервис проверки полномочий, матрица ролей.
- **Критерий приёмки / проверка:** Unit + HTTP 403 для пользователя при admin-action.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** модель `User.Role` (`user`/`admin`, по умолчанию `user`, индекс; `create_superuser` задаёт `admin`), миграция `accounts.0002`; `apps/accounts/permissions.py`: `PERMISSION_MATRIX` (`catalog.manage`, `moderation.decide`, `backup.export` — только admin; `profile.view_self` — user/admin; неизвестное право запрещено), `has_permission`, `require_permission`, декоратор `permission_required`, `PublicProfile`/`get_public_profile` (только id/username/date_joined; неактивный/отсутствующий → None). Тесты: unit-матрица, HTTP через тестовый URL (`user` POST/GET → 403, admin → 200, аноним → 403), публичный профиль не раскрывает email/password/flags. `pytest` в `dev`-образе → 25 passed; на VPS prod миграция `accounts.0002` применена, образ пересобран, стек healthy.

### T-012 — Создать Server, Endpoint и индексы/unique ограничения

- **Статус:** TODO · **Модуль:** `catalog` · **Зависит от:** 009
- **Действие:** Создать Server, Endpoint и индексы/unique ограничения (подшаги T-012a/b в разделе 0.4).
- **Ожидаемый результат:** Миграция с slug, name, edition, Endpoint.hostname (DNS/IPv4/IPv6) и port.
- **Критерий приёмки / проверка:** Тест уникальности slug, endpoint validation и migration.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-013 — Создать Modpack, Mod, ServerMod и constraints

- **Статус:** TODO · **Модуль:** `catalog` · **Зависит от:** 012
- **Действие:** Создать Modpack, Mod, ServerMod и constraints.
- **Ожидаемый результат:** Таблицы модпаков и модов.
- **Критерий приёмки / проверка:** Тест добавления/удаления мода, отсутствия дубликатов.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-014 — Создать WipeEvent, GameFeature, ServerLink, MediaAsset

- **Статус:** TODO · **Модуль:** `catalog` · **Зависит от:** 012
- **Действие:** Создать WipeEvent, GameFeature, ServerLink, MediaAsset.
- **Ожидаемый результат:** Таблицы событий, характеристик и ссылок.
- **Критерий приёмки / проверка:** Тест обязательных полей, нормализации URL, сохранения media.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-015 — Реализовать ServerEditor.v1 с admin-only доступом и optimistic lock

- **Статус:** TODO · **Модуль:** `catalog` · **Зависит от:** 012,011,044 (AuditEvent должен существовать до встраивания аудита)
- **Действие:** Реализовать ServerEditor.v1 с admin-only доступом и optimistic lock.
- **Ожидаемый результат:** create/update/archive сервис с AuditEvent.
- **Критерий приёмки / проверка:** Unit/permission тесты, версия при конфликте возвращает Conflict.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-016 — Реализовать ServerReader.v1 и опубликованный список

- **Статус:** TODO · **Модуль:** `catalog` · **Зависит от:** 012
- **Действие:** Реализовать ServerReader.v1 и опубликованный список.
- **Ожидаемый результат:** Пагинируемый selector с фильтрами.
- **Критерий приёмки / проверка:** Тест query params/пагинации, N+1 не выявлен на фикстуре.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-017 — Сверстать каталог HTMX + серверный fallback

- **Статус:** TODO · **Модуль:** `catalog` · **Зависит от:** 016
- **Действие:** Сверстать каталог HTMX + серверный fallback.
- **Ожидаемый результат:** Публичная страница со списком и фильтрами.
- **Критерий приёмки / проверка:** Тест HTML без JS и HTMX partial, доступность клавиатурой.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-018 — Сверстать карточку со всеми восемью информационными блоками

- **Статус:** DONE (T-018a–T-018h: все восемь блоков карточки, честные пустые состояния, no-JS; `pytest apps/catalog` — 293 passed, Ruff/check/миграции OK) · **Модуль:** `catalog` · **Зависит от:** 013,014,016
- **Действие:** Сверстать карточку со всеми восемью информационными блоками.
- **Ожидаемый результат:** Страница /servers/<slug>/ со статусами отсутствия данных.
- **Критерий приёмки / проверка:** Django client + UI тест все блоки, no-JS доступность.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-019 — Создать StatusSample модель с UTC/индексами и unknown

- **Статус:** DONE · **Модуль:** `monitoring` · **Зависит от:** 012
- **Действие:** Создать StatusSample модель с UTC/индексами и unknown.
- **Ожидаемый результат:** Таблица и миграция статусов.
- **Критерий приёмки / проверка:** pytest model tests: unknown != online=0; index check.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/monitoring/tests/test_models.py` — 16 passed в изолированном окружении `scripts/check-local.sh`; `check`, `makemigrations --check --dry-run`, Ruff — OK. Коммит T-019.

### T-020 — Создать адаптер Java status ping с таймаутом и SRV

- **Статус:** DONE · **Модуль:** `monitoring` · **Зависит от:** 019
- **Действие:** Создать адаптер Java status ping с таймаутом и SRV.
- **Ожидаемый результат:** DTO StatusSnapshot для Java.
- **Критерий приёмки / проверка:** Unit с fake TCP responses: online/offline/error.
- **Риски / откат:** сетевые вызовы изолированы инъекцией connector/SRV; production не затрагивается.
- **Фактические тесты / коммит:** `apps/monitoring/tests/test_java_adapter.py` — 14 passed в изолированном окружении `scripts/check-local.sh`; `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan OK. Коммит T-020.

### T-021 — Создать адаптер Bedrock UDP ping

- **Статус:** DONE · **Модуль:** `monitoring` · **Зависит от:** 019
- **Действие:** Создать адаптер Bedrock UDP ping.
- **Ожидаемый результат:** DTO StatusSnapshot для Bedrock.
- **Критерий приёмки / проверка:** Unit с mock UDP и timeout.
- **Риски / откат:** сетевой сокет изолирован инъекцией `socket_factory`; production не затрагивается.
- **Фактические тесты / коммит:** `apps/monitoring/tests/test_bedrock_adapter.py` — 18 passed, `apps/monitoring` — 48 passed в изолированном окружении `scripts/check-local.sh`; `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan OK. Коммит T-021.

### T-022 — Реализовать idempotent проверку endpoint

- **Статус:** DONE · **Модуль:** `monitoring` · **Зависит от:** 020,021
- **Действие:** Реализовать idempotent проверку endpoint.
- **Ожидаемый результат:** Celery task пишет один sample и код ошибки.
- **Критерий приёмки / проверка:** Integration с repeated job, timeout, invalid response.
- **Риски / откат:** добавлено nullable-поле `StatusSample.window_start` и частичный unique `(endpoint, window_start)` миграцией `monitoring.0002`; существующие строки не меняются, откат — удалить поле/constraint; production не затрагивается.
- **Фактические тесты / коммит:** `apps/monitoring/tests/test_sampler.py` — 7 tests; `apps/monitoring` — 55 passed в изолированном окружении `scripts/check-local.sh`; `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan OK. Коммит T-022.

### T-023 — Настроить интервал каждые 5 минут и расписание per endpoint

- **Статус:** DONE · **Модуль:** `monitoring` · **Зависит от:** 022
- **Действие:** Настроить интервал каждые 5 минут и расписание per endpoint.
- **Ожидаемый результат:** Планировщик без дублей задач.
- **Критерий приёмки / проверка:** Fake clock test: 5-минутные окна, нет двойного опроса.
- **Риски / откат:** добавлена модель `CheckDispatch` и unique `(endpoint, window_start)` миграцией `monitoring.0003_checkdispatch`; существующие строки не меняются, откат — удалить таблицу/модель; production не затрагивается.
- **Фактические тесты / коммит:** `apps/monitoring/tests/test_scheduler.py` — 6 tests (2 окна, рестарт, повтор до sample, ошибка постановки, только published, beat schedule/task); `apps/monitoring` — 61 passed в изолированном окружении `scripts/check-local.sh`; `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan OK. Коммит T-023.

### T-024 — Создать selector latest/series для 24ч/7д/30д

- **Статус:** DONE · **Модуль:** `monitoring` · **Зависит от:** 023
- **Действие:** Создать selector latest/series для 24ч/7д/30д.
- **Ожидаемый результат:** StatusReader.v1 с downsampling.
- **Критерий приёмки / проверка:** API/selector tests: интервалы, без данных, timezone.
- **Риски / откат:** миграций и внешних запросов нет; reader только читает `StatusSample`; откат — удалить `apps/monitoring/reader.py` и тесты; production не затрагивается.
- **Фактические тесты / коммит:** `apps/monitoring/tests/test_reader.py` — 9 tests (latest без данных/нескольких endpoint/UTC/скрытый сервер/error, series полуинтервал и таймзона, downsampling, отсутствие выдуманных точек, фильтр по серверу, пустой результат/ошибки аргументов); `apps/monitoring` — 70 passed в изолированном окружении `scripts/check-local.sh`; `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan OK. Коммит T-024.

### T-025 — Встроить индикатор и графики в карточку сервера

- **Статус:** DONE · **Модуль:** `monitoring` · **Зависит от:** 024,018
- **Действие:** Встроить индикатор и графики в карточку сервера.
- **Ожидаемый результат:** Читаемые графики без выдуманных 0.
- **Критерий приёмки / проверка:** UI test unknown/stale/online, мобильный экран.
- **Риски / откат:** миграций и внешних запросов нет; адаптер только читает `StatusSample` через `monitoring.StatusReader.v1`, откат — вернуть `apps/catalog/monitoring.py` к `None` и удалить фильтр графиков; production не затрагивается.
- **Фактические тесты / коммит:** `apps/catalog/monitoring.py` подключён к `monitoring.reader` (`latest` + серии 24ч/5m, 7д/1h, 30д/6h), статус старше 15 минут помечается `is_stale`; в шаблоне добавлены предупреждение «Данные устарели», SVG-графики без пропусков и сворачиваемая таблица; `apps/catalog/tests/test_monitoring_integration.py` — 6 tests (online/unknown/stale/пропуски/окна/пустой сервер), обновлён `test_server_detail_views.py`; в изолированном окружении `scripts/check-local.sh apps/catalog apps/monitoring` — 369 passed, `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan OK. Коммит T-025.

### T-026 — Создать CrawlSource и правила доступа URL

- **Статус:** DONE · **Модуль:** `crawler` · **Зависит от:** 014
- **Действие:** Создать CrawlSource и правила доступа URL.
- **Ожидаемый результат:** Таблица approved source, SSRF validator.
- **Критерий приёмки / проверка:** Security tests для localhost, private IP, redirect, DNS rebinding.
- **Риски / откат:** миграция `crawler.0001` добавляет только новую таблицу; внешних запросов нет, откат — миграция назад; production не затрагивается.
- **Фактические тесты / коммит:** созданы приложение `apps.crawler` (`CrawlSource`: server FK, уникальный нормализованный URL на сервер, `is_approved=false` по умолчанию, `enabled`, `robots_state`, `schedule_slot` 0–287, `next_due_at`, `last_checked_at`, `backoff_until`; миграция `crawler.0001_initial`) и `apps/crawler/ssrf.py` — строгая проверка URL (`http/https`, порты 80/443, без учётных данных, блокировка localhost/private/loopback/link-local/multicast/reserved IP, проверка всех DNS-ответов, `validate_redirect` с повторной валидацией, без кеша DNS). Тесты `test_ssrf.py` и `test_models.py` — 46 passed; в изолированном окружении `scripts/check-local.sh apps/crawler` — 46 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-026.

### T-027 — Создать модель CrawlRun и очередь задания с дедупликацией

- **Статус:** DONE · **Модуль:** `crawler` · **Зависит от:** 026
- **Действие:** Создать модель CrawlRun и очередь задания с дедупликацией.
- **Ожидаемый результат:** История запусков, unique active job.
- **Критерий приёмки / проверка:** Integration duplicate enqueue и timeout.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** добавлены модель `CrawlRun` (source FK, `started_at`, `completed_at?`, `outcome` queued/running/succeeded/failed/blocked, `pages_count`, `bytes_count`, `error_code`, `extractor_version`, timestamps; partial unique на один активный запуск источника, DB check согласованности outcome/completed_at, индексы source/-started_at и outcome/started_at; миграция `crawler.0002_crawlrun`), очередь `apps/crawler/queue.py` (`enqueue_crawl` с дедупликацией активного запуска и откатом отметки при ошибке брокера, `process_crawl_run` с атомарным claim и обработкой timeout/ошибок/некорректного результата, `SourceNotEligible`, `RunnerUnavailable`) и Celery tasks `apps/crawler/tasks.py` (`crawler.process_crawl_run` с soft/hard timeout из настроек, `crawler.enqueue_source`). Тесты `test_runs.py` — 20 tests; в изолированном окружении `scripts/check-local.sh apps/crawler` — 71 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-027.

### T-028 — Реализовать распределение суточных запусков

- **Статус:** DONE · **Модуль:** `crawler` · **Зависит от:** 027
- **Действие:** Реализовать распределение суточных запусков.
- **Ожидаемый результат:** Расписание ~24ч/site со слотами по суткам.
- **Критерий приёмки / проверка:** Fake clock test по 100 источникам: распределение без пика.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/crawler/scheduler.py` (`schedule_due`, `default_slot_for_source`, `next_run_for_source`), Celery task `crawler.schedule_due`, beat каждые 300с; слоты 0–287 с взаимно простым шагом 89 и стабильным jitter 0–239с, просроченные источники ставятся в очередь с дедупликацией, `next_due_at` переносится на следующий день, backoff/disallowed/неодобренные пропускаются; `test_scheduler.py` — 7 tests, `apps/crawler` — 78 passed, check/makemigrations/Ruff OK; `git diff --check`, secret scan OK. Коммит — при фиксации шага.

### T-029 — Реализовать Scrapy adapter с robots, rate limiting, квотами

- **Статус:** DONE · **Модуль:** `crawler` · **Зависит от:** 027
- **Действие:** Реализовать Scrapy adapter с robots, rate limiting, квотами.
- **Ожидаемый результат:** Безопасное извлечение страниц с журналом.
- **Критерий приёмки / проверка:** Fixture tests robots deny, 429/Retry-After, oversized body.
- **Риски / откат:** внешний сетевой адаптер с внедряемым транспортом; реальные запросы в тестах не выполняются; откат — удалить `apps/crawler/fetch.py` и тесты, production не затрагивается.
- **Фактические тесты / коммит:** `apps/crawler/fetch.py`: `SafeFetcher` (robots.txt с выбором конкретного User-agent, Allow/Disallow и Crawl-delay, лимит страниц/байт, минимальный интервал, пиннинг проверенного IP для HTTP/HTTPS, повторная SSRF-проверка redirect, ограничение тела; `FetchError` с кодами и `retry_after` для 429) и `parse_robots_txt`/`parse_retry_after`; `test_fetch.py` — 12 tests (robots deny, разрешённый агент, 429/Retry-After, oversized body, квоты, redirect на private, задержки, timeout); `apps/crawler` — 90 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-029.

### T-030 — Добавить извлечение вайпов и ссылок на источники

- **Статус:** DONE · **Модуль:** `crawler` · **Зависит от:** 029
- **Действие:** Добавить извлечение вайпов и ссылок на источники.
- **Ожидаемый результат:** DiscoveredFact(wipe) с evidence/fingerprint.
- **Критерий приёмки / проверка:** HTML fixture tests дата анонса vs факта, пустая страница.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/crawler/extract.py`: `DiscoveredFact`, `make_fact`, `compute_fingerprint`, `extract_wipe_facts`, `extract_source_link_facts`, `extract_discovered_facts`; даты из `<time datetime>`/ISO/`dd.mm.yyyy`/русских месяцев и относительных слов при `published_at`, различение `wipe.last` (состоялся) и `wipe.next` (анонс), неоднозначные/пустые страницы не дают фактов, ссылки нормализуются через SSRF-валидатор, дедуплицируются и ограничиваются; `apps/crawler/tests/fixtures/*.html`, `test_extract.py` — 11 tests; `apps/crawler` — 101 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-030.

### T-031 — Добавить извлечение модов/сборок/особенностей

- **Статус:** DONE · **Модуль:** `crawler` · **Зависит от:** 029
- **Действие:** Добавить извлечение модов/сборок/особенностей.
- **Ожидаемый результат:** Нормализованные факты modpack/mod/gameplay.
- **Критерий приёмки / проверка:** Fixture tests ложные упоминания, несовпадение алиасов.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/crawler/extract.py`: `extract_modpack_facts` (`modpack.name`, `modpack.loader` с нормализацией загрузчиков), `extract_mod_facts` (`mods.list`, NFKC/casefold/пробелы, известные алиасы JEI/REI/Fabric API, снятие версии, дедупликация, фильтр негативных формулировок), `extract_gameplay_facts` (`gameplay.<ключ>`), всё только из явных разделов, а не из новостей/планов; общий `extract_discovered_facts` включает новые экстракторы. Fixtures `modpack_features.html`, `mod_false_mentions.html`, `modcast_plans_only.html`; `test_extract.py` — 16 tests; `apps/crawler` — 106 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-031.

### T-032 — Добавить ручной refresh из админки с throttling

- **Статус:** DONE · **Модуль:** `crawler` · **Зависит от:** 027,011,029,046 (T-046 — layout/навигация ещё TODO; action пока доступен по защищённому `/manage/crawler/`)
- **Действие:** Добавить ручной refresh из админки с throttling.
- **Ожидаемый результат:** Защищённая action, job status.
- **Критерий приёмки / проверка:** HTTP 403 user; admin enqueue; повтор ограничен.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/crawler/manual.py` (`request_manual_crawl(actor, source_id, now?, enqueue?)`, `RateLimited(retry_after_seconds, latest_run)`, cooldown `CRAWLER_MANUAL_REFRESH_COOLDOWN_SECONDS` по умолчанию 600 с); `apps/crawler/views.py` и `urls.py`: POST `/manage/crawler/sources/<id>/refresh/` только admin (`catalog.manage`), редирект на статус задания, 429 + Retry-After при повторе, 409 для неодобренного/выключенного источника; GET `/manage/crawler/runs/<id>/` и `/manage/crawler/sources/<id>/status/` со статусом job. Тесты `test_manual_refresh.py` — 13 passed; `apps/crawler` — 119 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-032.

### T-033 — Создать Proposal/FieldDiff/Decision модели

- **Статус:** DONE · **Модуль:** `moderation` · **Зависит от:** 030,031
- **Действие:** Создать Proposal/FieldDiff/Decision модели.
- **Ожидаемый результат:** Миграция и version binding к catalog.
- **Критерий приёмки / проверка:** Unit data diff add/remove и replay/dedup.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** создано приложение `apps.moderation` с моделями `ChangeProposal` (FK server, nullable FK source_run, `base_version` версии catalog.Server, уникальный SHA-256 `fingerprint`, статусы pending/accepted/partially_accepted/rejected/conflicted и ограниченные переходы), `FieldDiff` (add/remove/replace с before/after JSON и nullable accepted, уникальный position в proposal) и `ModerationDecision` (append-only решение с проверяемыми accepted_paths, reviewer, версией сервера после решения), миграция `moderation.0001_initial`; тесты `test_models.py` — 10 passed; `bash scripts/check-local.sh apps/moderation` — 10 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-033.

### T-034 — Реализовать сравнение «было/стало» со списками модов

- **Статус:** DONE · **Модуль:** `moderation` · **Зависит от:** 033
- **Действие:** Реализовать сравнение «было/стало» со списками модов.
- **Ожидаемый результат:** Детерминированный typed diff.
- **Критерий приёмки / проверка:** Unit tests order-independent mod list and nullable dates.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/moderation/diff.py` — `DiffEntry`, `NormalizedMod`, `diff_field`, `compute_field_diffs`: скаляры, nullable-даты (date → ISO, timezone-aware datetime → UTC, пустое значение = None), списки модов как нормализованные множества с алиасами Unicode/case/пробелов и учётом версий (add/remove/replace, детерминированный порядок, конфликт версий — ошибка); `apps/moderation/tests/test_diff.py` — 8 tests; `bash scripts/check-local.sh apps/moderation` — 18 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-034.

### T-035 — Реализовать принять/отклонить/частично принять

- **Статус:** DONE · **Модуль:** `moderation` · **Зависит от:** 034,015
- **Действие:** Реализовать принять/отклонить/частично принять.
- **Ожидаемый результат:** ModerationService.v1, patch только одобренных полей.
- **Критерий приёмки / проверка:** Integration tests partial, rejection, permission.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/moderation/service.py` — `ModerationService`/`ProposalService.v1` и `decide_proposal`: admin (`moderation.decide`), `NotFound`, проверка путей и статуса, `Conflict` при устаревшей версии, `ModerationDecision` append-only, частичное принятие применяет только одобренные поля; `apps/catalog/editor.py` — `ApprovedPatchContext` и `apply_approved_patch` с optimistic lock и аудитом `server.updated.v1` (proposal_id/decision_id). Тесты `apps/moderation/tests/test_decide.py` — 11 tests (accept, partial, reject, permission, admin id, unknown/duplicate/unsupported paths, conflict, terminal, context); `bash scripts/check-local.sh apps/moderation` — 29 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-035.

### T-036 — Обработать optimistic conflict, ручные блокировки, rollback proposal

- **Статус:** DONE · **Модуль:** `moderation` · **Зависит от:** 035
- **Действие:** Обработать optimistic conflict, ручные блокировки, rollback proposal.
- **Ожидаемый результат:** Конфликт не затирает ручные данные.
- **Критерий приёмки / проверка:** Race condition test + audit event.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** добавлены модель `ManualFieldLock` (уникальность поля на сервер, миграция `moderation.0002_manualfieldlock`) и сервис `lock_field`/`unlock_field` с admin-правом `moderation.decide` и событиями аудита блокировки/разблокировки; `decide_proposal` при попытке принять заблокированное поле поднимает `FieldLocked` без решения и изменений, частичное принятие незаблокированных полей работает; `revert_decision(admin, decision_id, reason)` создаёт корректирующее предложение с обратными diff и решением, возвращает прежние значения через `apply_approved_patch` с optimistic lock и пишет `moderation.decision.reverted.v1`, не удаляя исходное решение и предложение; конфликт версий и гонка второго применения дают `Conflict` без перезаписи. Тесты `apps/moderation/tests/test_lock_and_rollback.py` — 7 tests; `bash scripts/check-local.sh apps/moderation` — 36 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-036.

### T-037 — Создать UI очереди предложений и диффа

- **Статус:** DONE · **Модуль:** `moderation` · **Зависит от:** 035,036,046
- **Действие:** Создать UI очереди предложений и диффа.
- **Ожидаемый результат:** Собственные admin страницы old/new/source.
- **Критерий приёмки / проверка:** UI/E2E test accept/reject/partial flow.
- **Риски / откат:** интерфейс использует только сервис `decide_proposal` и не обходит optimistic lock/блокировки; откат — revert коммита.
- **Фактические тесты / коммит:** добавлены `apps/moderation/views.py`, `urls.py`, шаблоны `moderation/proposal_list.html` и `proposal_detail.html`, маршруты `/control/moderation/`, `/control/moderation/proposals/<id>/`, `/control/moderation/proposals/<id>/decide/`; очередь показывает pending/conflicted, детали — «было → стало» по каждому `FieldDiff`, источник (`CrawlSource.url`/запуск), историю решений и ручные блокировки; POST-форма решения с CSRF передаёт `action`, `expected_server_version`, отмеченные `accepted_paths`, комментарий и вызывает `decide_proposal`; ошибки валидации — 400, конфликт версии/блокировка — 409 без изменений, успех — PRG-redirect с сообщением. `moderation:proposal-list` встроен в навигацию `dashboard` вместо заглушки, добавлены messages/CSS в `base_control.html`. Тесты `apps/moderation/tests/test_ui.py` — 10 tests (403/405, очередь/детали/источник, accept/reject/partial, блокировка, конфликт версии, валидация, CSRF, XSS); `bash scripts/check-local.sh apps/moderation apps/dashboard` — 51 passed, check/makemigrations/Ruff OK; `git diff --check`, secret scan OK. Коммит T-037.

### T-038 — Создать Review/Report/Comment и статусы модерации

- **Статус:** DONE · **Модуль:** `community` · **Зависит от:** 011,012
- **Действие:** Создать Review/Report/Comment и статусы модерации.
- **Ожидаемый результат:** Модели и индексы, безопасная валидация.
- **Критерий приёмки / проверка:** Unit tests ownership, duplicate policy, moderation state.
- **Риски / откат:** миграция `community.0001_initial` создаёт только новые таблицы; откат — revert коммита и удаление таблиц в dev; production не затрагивается.
- **Фактические тесты / коммит:** создано приложение `apps.community` (зарегистрировано в INSTALLED_APPS): `ModerationState` pending/approved/rejected/hidden; `Review` (server FK CASCADE, user FK CASCADE, rating 1–5, body 1–4000, moderation_state default pending, unique `(server,user)`, immutable server/user, индексы `(server, moderation_state, -created_at)` и `(moderation_state, -created_at)`); `Comment` (article_id положительный без FK до knowledge.Article, parent self FK CASCADE из той же статьи, body 1–4000, moderation_state pending, immutable user/article/parent, индексы); `Report` (reporter FK, target_type review/comment, target_id, reason 1–1000, status open/reviewed/dismissed, reviewer/reviewed_at, partial unique открытого отчёта заявителя на цель, проверка reviewer/reviewed_at для закрытых, immutable reporter/target, индексы). Валидация нормализует текст (удаление NUL, CRLF→LF, trim), проверяет длину/оценку/состояния; ownership: `is_owned_by`/`assert_can_edit` для Review/Comment, `is_reported_by` для Report. Миграция `community.0001_initial`. `apps/community/tests/test_models.py` — 29 passed; `bash scripts/check-local.sh apps/community` — 29 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Обновлены DATA_MODEL, CONTRACTS, SPEC community, HANDOFF, CHANGELOG. Коммит T-038.

### T-039 — Реализовать отзывы/оценки с backend-проверкой

- **Статус:** DONE · **Модуль:** `community` · **Зависит от:** 038
- **Действие:** Реализовать отзывы/оценки с backend-проверкой.
- **Ожидаемый результат:** Оставить/прочитать/отправить жалобу.
- **Критерий приёмки / проверка:** Permission + spam/rate tests, HTML output escaped.
- **Риски / откат:** схема БД не менялась; откат — revert коммита; production не затрагивается.
- **Фактические тесты / коммит:** добавлен `apps/community/services.py` (`community.Reviews.v1`): `add_review(actor, server_id, rating, text, now=?)` создаёт `pending`-отзыв только для активного пользователя и опубликованного сервера (`ServerReader.get_server`), отклоняет дубль `(server,user)` типизированным `DuplicateReview(review_id)`, валидирует оценку 1–5 и текст, ограничивает частоту настройками `COMMUNITY_REVIEW_RATE_LIMIT`/`COMMUNITY_REVIEW_RATE_WINDOW_SECONDS` (по умолчанию 5/час) с `RateLimited(retry_after_seconds)`; `update_review` меняет только свой отзыв и сбрасывает статус в `pending`; `list_approved_reviews(server_id, page, page_size=20)` возвращает только `approved`-отзывы опубликованного сервера с пагинацией и `RatingSummary`; `rating_summary` считает average/count только по `approved` (пусто → `average=None, count=0`); `report_content(actor, target_type, target_id, reason)` создаёт `open`-жалобу на существующий отзыв/комментарий, идемпотентно возвращает существующую открытую жалобу, ограничен rate limit `COMMUNITY_REPORT_RATE_LIMIT`/`COMMUNITY_REPORT_RATE_WINDOW_SECONDS` (по умолчанию 10/час); DTO `ReviewInfo`, `ReviewPage`, `RatingSummary`, `ReportInfo`, ошибки `NotFound`, `DuplicateReview`, `RateLimited`, `PermissionDenied`, `ValidationError`. В `apps/community/tests/test_services.py` — 22 tests (permissions, validation, duplicate policy, ownership, rate limits, aggregate, pagination, escaping, reports). `bash scripts/check-local.sh apps/community` — 51 passed in 91.35s, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Обновлены TASKS, HANDOFF, CHANGELOG, CONTRACTS, SPEC community. Коммит T-039.

### T-040 — Добавить публичный UI отзывов и историю модерации

- **Статус:** DONE · **Модуль:** `community` · **Зависит от:** 039
- **Действие:** Добавить публичный UI отзывов и историю модерации.
- **Ожидаемый результат:** Секция отзывов страницы сервера.
- **Критерий приёмки / проверка:** UI tests пустые/ошибочные состояния и accessibility.
- **Риски / откат:** UI без изменения данных каталога и production.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/community apps/catalog` — 370 passed, `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan — OK; коммит T-040 (см. HANDOFF).

### T-041 — Создать Article/Revision/Category с draft/published

- **Статус:** DONE · **Модуль:** `knowledge` · **Зависит от:** 009
- **Действие:** Создать Article/Revision/Category с draft/published.
- **Ожидаемый результат:** Модели, slug, revisions.
- **Критерий приёмки / проверка:** Unit tests revision and published visibility.
- **Риски / откат:** новая миграция `knowledge.0001_initial`; production не затрагивается, откат — revert миграции/коммита.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/knowledge` — 10 passed, `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan — OK; коммит T-041 (см. HANDOFF).

### T-042 — Добавить безопасный markdown/rich-text render

- **Статус:** DONE · **Модуль:** `knowledge` · **Зависит от:** 041
- **Действие:** Добавить безопасный markdown/rich-text render.
- **Ожидаемый результат:** Санитайзер и templates статьи.
- **Критерий приёмки / проверка:** Security tests XSS payload; HTML semantic tests.
- **Риски / откат:** внешних вызовов и миграций нет; откат — revert коммита T-042. Пользовательский HTML не исполняется, проходит allowlist-санитайзер.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/knowledge` — 30 passed, `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan — OK; коммит T-042 (см. HANDOFF).

### T-043 — Реализовать категории, список, поиск и sitemap

- **Статус:** DONE · **Модуль:** `knowledge` · **Зависит от:** 042
- **Действие:** Реализовать категории, список, поиск и sitemap.
- **Ожидаемый результат:** Индексируемые страницы без JS.
- **Критерий приёмки / проверка:** HTTP tests 200/404/canonical/sitemap.
- **Риски / откат:** внешних вызовов и миграций нет; откат — revert коммита T-043. Публичные выборки ограничены `Article.objects.published()`, черновики и архив недоступны.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/knowledge` — 47 passed, `check`, `makemigrations --check --dry-run`, Ruff — OK; `git diff --check`, secret scan — OK; коммит T-043 (см. HANDOFF).

### T-044 — Создать AuditEvent append-only API

- **Статус:** DONE (модель/миграция/append-only — T-044a; recorder с редакцией — T-044b) · **Модуль:** `audit` · **Зависит от:** 009
- **Действие:** Создать AuditEvent append-only API.
- **Ожидаемый результат:** Модель и `record_event.v1`.
- **Критерий приёмки / проверка:** Unit test write + read-only access + redaction.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/audit` — 46 passed in 5.83s (check, makemigrations --check --dry-run, Ruff OK); код и тесты T-044a/T-044b ранее, коммит закрытия карточки T-044.

### T-045 — Встроить аудит в изменение каталога/модерацию/backup

- **Статус:** DONE · **Модуль:** `audit` · **Зависит от:** 044,015,035,050
- **Действие:** Встроить аудит в изменение каталога/модерацию/backup.
- **Ожидаемый результат:** События с actor/time/target/decision.
- **Критерий приёмки / проверка:** Integration test one event per committed action.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `apps/audit/tests/test_integration.py` — 4 passed in 9.11s; полный `bash scripts/check-local.sh apps/audit apps/catalog apps/moderation apps/backup` — 416 passed, 1 failed из-за исправленной ошибки теста интеграции, затем целевой прогон 4 passed; Ruff OK; коммит T-045.

### T-046 — Создать собственную admin layout и навигацию

- **Статус:** DONE · **Модуль:** `dashboard` · **Зависит от:** 011,015
- **Действие:** Создать собственную admin layout и навигацию.
- **Ожидаемый результат:** Доступный sidebar, страницы, permission guard.
- **Критерий приёмки / проверка:** E2E admin user vs standard user.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** создано приложение `apps.dashboard` (зарегистрировано в `INSTALLED_APPS`): собственный светлый layout `dashboard/base_control.html` с skip-link, доступным sidebar (`<nav aria-label="Разделы администрирования">`, `aria-current="page"`), мобильной одноколоночной сеткой, шапкой администратора и выходом; `/control/` (обзор) и разделы `/control/servers/`, `/control/moderation/`, `/control/crawler/`, `/control/audit/`, `/control/backup/`, `/control/users/` — честные заглушки «Раздел ещё не подключён.»; все маршруты защищены `permission_required("catalog.manage")` и `require_GET` (POST → 405). Тесты `apps/dashboard/tests/test_control_layout.py` — 5 passed; `bash scripts/check-local.sh apps/dashboard` — 5 passed, check/makemigrations --dry-run/Ruff OK; `git diff --check`, secret scan OK. Коммит T-046.

### T-047 — Создать dashboard KPI из агрегатов/ошибок

- **Статус:** DONE · **Модуль:** `dashboard` · **Зависит от:** 046,024,027
- **Действие:** Создать dashboard KPI из агрегатов/ошибок.
- **Ожидаемый результат:** Сводка online, crawler errors, pending proposals.
- **Критерий приёмки / проверка:** View test no N+1 and no unknown as zero.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/dashboard/tests/test_kpi.py` — 6 passed; полный прогон `apps/dashboard apps/monitoring apps/crawler apps/moderation` — 244 passed (2 падения были только в новых тестовых данных, исправлены); Ruff/check/миграции OK. Коммит T-047.

### T-048 — Добавить массовые операции с dry-run и подтверждением

- **Статус:** DONE · **Модуль:** `dashboard` · **Зависит от:** 046,035
- **Действие:** Добавить массовые операции с dry-run и подтверждением.
- **Ожидаемый результат:** Batch actions в рамках прав.
- **Критерий приёмки / проверка:** Integration partial failures/audit; no unapproved bulk publish.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/dashboard apps/moderation apps/audit` — 109 passed in 85.90s; после правки E501 `bash scripts/check-local.sh apps/dashboard/tests/test_batch.py` — 6 passed in 14.51s; ruff All checks passed; коммит T-048.

### T-049 — Добавить просмотр журнала, пользователей и ручные правки

- **Статус:** DONE · **Модуль:** `dashboard` · **Зависит от:** 046,044,015,
- **Действие:** Добавить просмотр журнала, пользователей и ручные правки.
- **Ожидаемый результат:** Страницы audit, community, server edit.
- **Критерий приёмки / проверка:** E2E tests filter, permissions, CSRF, conflict.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/dashboard apps/audit apps/catalog apps/accounts` — 436 passed in 231.98s (check/makemigrations/Ruff OK); целевые тесты 22 passed; коммит T-049.

### T-050 — Создать BackupJob и request_export admin-only

- **Статус:** DONE · **Модуль:** `backup` · **Зависит от:** 003,011
- **Действие:** Создать BackupJob и request_export admin-only.
- **Ожидаемый результат:** Async job state, audit.
- **Критерий приёмки / проверка:** Unit/HTTP tests admin vs user; no public archive path.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** 125 passed in 46.95s (`bash scripts/check-local.sh apps/backup apps/audit apps/accounts`), check/makemigrations/Ruff OK; коммит T-050.

### T-051 — Собрать согласованный pg_dump + media + manifest/checksums

- **Статус:** DONE · **Модуль:** `backup` · **Зависит от:** 050
- **Действие:** Собрать согласованный `pg_dump` + media + manifest/checksums.
- **Ожидаемый результат:** Скачиваемый защищённый архив.
- **Критерий приёмки / проверка:** Integration test archive contents and SHA256.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/backup/tests/test_archive.py` — 4 passed in 8.78s; `bash scripts/check-local.sh apps/backup apps/audit` — 76 passed in 31.10s; Ruff OK; коммит T-051.
### T-052 — Реализовать status/download UI с очисткой временного файла

- **Статус:** DONE · **Модуль:** `backup` · **Зависит от:** 051
- **Действие:** Реализовать status/download UI с очисткой временного файла.
- **Ожидаемый результат:** Кнопка «скачать все данные», прогресс/ошибки.
- **Критерий приёмки / проверка:** E2E admin download; timeout/expired/403 tests.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/backup apps/dashboard` — 45 passed in 101.88s; целевые `apps/backup/tests/test_status_download.py apps/dashboard/tests/test_control_layout.py` — 12 passed in 44.67s; ruff OK; коммит T-052.

### T-053 — Проверить restore на отдельной тестовой БД

- **Статус:** DONE · **Модуль:** `backup` · **Зависит от:** 052
- **Действие:** Проверить restore на отдельной тестовой БД.
- **Ожидаемый результат:** Инструкция + автоматизированная проверка восстановленных данных.
- **Критерий приёмки / проверка:** Restore rehearsal: server+history+media совпадают.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** `bash scripts/check-local.sh apps/backup/tests/test_restore_rehearsal.py` — 5 passed in 10.25s; ruff OK; коммит T-053.

### T-054 — Проверить контраст, no-JS/HTMX, мобильность, SEO

- **Зависит от:** 017,018,043,040,052
- **Статус:** IN_PROGRESS (LOCAL-05 снял блокировку Chromium; ожидаются проверки портала по AUD-12).
- **Действие:** Проверить контраст, no-JS/HTMX, мобильность, SEO.
- **Ожидаемый результат:** Accessibility/SEO отчёт, исправления.
- **Критерий приёмки / проверка:** Playwright keyboard/mobile, sitemap/canonical checks.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** focused `apps/catalog/tests/test_seo_accessibility.py` — 5 passed; `bash scripts/check-local.sh apps/catalog apps/knowledge apps/core apps/community` — 431 passed in 385.62s; ruff/check/makemigrations/diff --check/secret scan OK; коммит 1b2ca5d. LOCAL-05 проверил только синтетическую страницу.
 Смежный прогон `apps/catalog apps/knowledge apps/core apps/community` — 431 passed in 385.62s, check/makemigrations/Ruff OK.
### T-055 — Выполнить cross-module regression и security checks

- **Статус:** TODO · **Модуль:** `hardening` · **Зависит от:** 025,032,037,040,043,045,048,049,052,054
- **Действие:** Выполнить cross-module regression и security checks.
- **Ожидаемый результат:** Regression report для 10 модулей.
- **Критерий приёмки / проверка:** Full pytest, dependency scan, SSRF/XSS/auth tests.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-056 — Проверить release candidate в dev на том же VPS

- **Статус:** TODO · **Модуль:** `release` · **Зависит от:** 055,053
- **Действие:** Проверить release candidate в dev на том же VPS.
- **Ожидаемый результат:** Release checklist + smoke logs + migration plan.
- **Критерий приёмки / проверка:** Dev HTTP, db, beat, worker tests; без production deploy.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

### T-057 — Согласовать production-деплой, выпустить tag по Git Flow

- **Статус:** BLOCKED · **Модуль:** `release` · **Зависит от:** 056 и отдельное разрешение владельца на production
- **Действие:** Согласовать production-деплой, выпустить tag по Git Flow.
- **Ожидаемый результат:** Подтверждённый v0.1.0 release candidate.
- **Критерий приёмки / проверка:** Owner approval, tag + post-deploy smoke, HANDOFF update.
- **Риски / откат:** перед миграцией или внешним запросом определить отдельно; не затрагивать production; общее правило `AGENTS.md`.
- **Фактические тесты / коммит:** не выполнялись / отсутствует.

## Когда добавить новые шаги

Любой пропущенный тест, исключение, баг, необходимость изменения чужого модуля или архитектуры создаёт новую задачу с таким же набором полей. Декомпозировать до размера одного проверяемого коммита. Для несовместимого изменения контракта добавить отдельный согласовательный шаг и ADR. Ни один пункт не может быть DONE до фактической проверки.
