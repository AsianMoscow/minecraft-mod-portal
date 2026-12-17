# HANDOFF.md — передача состояния между ИИ-агентами

S10 после c559124, feature/stabilization-02: откат dev web между разными сборками проверен. При совместном старте worker временно unhealthy, затем healthy без рестарта. Далее S10a, production ждёт S13.

S06: dev beat и worker healthy → STOP 165с unhealthy → CONT healthy. Beat принудительно отправляет задачу в очередь каждые 15с, worker зависит от beat и брокера; окно свежести 60с, длительные задачи могут вызвать тревогу.

**2026-12-17 — повторная стабилизация 0.2:** `feature/stabilization-02` от `develop` после PR #4 (`312f279`). S01 (`858347f`): дамп 0600. S02: find подтвердил режим дампа; архив и 26 временных скриптов 0644, требуется решение по доступу. Далее S03, повторная приёмка FIX и T. Предыдущий отчёт ниже исторический: откат между разными сборками, восстановление в dev и пересоздание БД не доказаны. Не начинать T-012. Деплой отдельно согласовать.

S03 после 7f32b88: проверены 42 FIX и 11 T, неподтверждённые статусы возвращены в работу. Владелец оставил архив и скрипты 0644, разрешил S06–10 только в dev с очисткой только созданных тестовых данных. Далее S04.

S04 после 4e5ed4a: история чиста по проверенным сигнатурам, синтетические проверки пройдены. Далее S05.

S05 после 50904cd: accounts 40 passed в dev, включая GET и POST для всех трёх типов посетителей, Ruff OK. Далее S06.

## Архив отчёта до merge PR #4

## Последнее подтверждённое

- **Стек:** Django 5.2 LTS, Django Templates + HTMX (в работе), PostgreSQL 16, Redis 7, Celery worker/beat, Docker Compose, nginx + HTTPS Let's Encrypt.
- **Окружение:** один Linux VPS (Ubuntu 24.04, 1 CPU, ~2 GiB RAM, 15 GB disk, swap 2G); `portal-prod` и `portal-dev` изолированы (свои project name, сеть, volume, `.env`/`.env-dev`, порты `127.0.0.1:8001`/`8002`).
- **Правила:** Git Flow; одна задача = один проверенный коммит; DONE только после фактической проверки; тесты только в `portal-dev`; секреты не выводить; SSH-ключ сервера проверять; после каждой задачи — обязательное сжатие контекста (AGENTS.md §§10–11).
- **Согласованные исключения владельца:** SSH-доступ через постоянный туннель на роутере (не удалять/не ослаблять); разработка ведётся прямо в production на `mmp.big-black.store` (отдельная dev-копия также поднята); сторонний прокси-сервис на 443 отключён по решению владельца; FIX-005, FIX-025, FIX-027 исключены из плана; устаревший API-ключ Tokenator удалён из глобального конфига OpenCode.
- **Эксплуатационные детали инфраструктуры** (адреса, туннель, пути, чужие сервисы VPS) в публичный репозиторий не входят; хранятся в приватной ops-документации вне Git.

## Фактическое техническое состояние

- **Git:** репозиторий `https://github.com/AsianMoscow/minecraft-mod-portal` (public); remote `origin`; ветка в работе — `feature/T-020-stabilization`; ruleset `protect-main-develop` активен для `main`/`develop` (deletion, non-fast-forward, pull_request, required_status_checks: `lint-test`, `secret-scan`, `dependency-audit`); bypass-акторов нет. Последний коммит — см. `git log`.
- **Код:** `apps/core` (главная, health, JSON-логи), `apps/accounts` (custom `User`, роль `user`/`admin`, вход/выход, матрица полномочий, `PublicProfile`), `config/` (settings из env, Celery, JSON-логи), `Dockerfile` (prod/dev, UID 10001, `PIP_CONSTRAINT=constraints.txt`), `compose.prod.yaml`, `compose.dev.yaml`, `.env.example`, `.env.dev.example`, `constraints.txt`.
- **Production:** стек `portal-prod` (web, db, redis, worker, beat) — все healthy; миграции `accounts.0001`–`0002`, `admin`, `auth`, `contenttypes`, `sessions` применены; `collectstatic` выполнен; образ `mmp-web:0.1.0`; публично: `/` → 200, `/login/` → 200, `/health/live`/`ready` → 200, `/django-admin/login/` и статика → 200, HTTP → 301 HTTPS.
- **Dev:** стек `portal-dev` — все healthy; миграции применены; `127.0.0.1:8002` health → 200. Тесты запускаются через `docker compose -p portal-dev -f compose.dev.yaml run --rm web pytest`.
- **Проверки (2026-12-17, финальный прогон):** в `portal-dev` — `pytest` → **35 passed** (~114 с на 1 CPU), `ruff check .` → All checks passed, `makemigrations --check --dry-run` → No changes detected; `pip-audit -r constraints.txt` → No known vulnerabilities (pytest 9.0.3); GitHub Actions CI — `lint-test`, `secret-scan`, `dependency-audit` зелёные; `check --deploy` в production → `System check identified no issues`; health 503 при остановленном Redis в dev → 503, после запуска → 200; перезапуск БД dev сохраняет данные; `pg_dump` prod восстановлен в изолированную scratch-БД (20 миграций) и удалён; `certbot renew --dry-run --cert-name mmp.big-black.store` → success; тест отката: `mmp-web:git-bd824bc` → `mmp-web:0.1.0` через `MMP_IMAGE_TAG` + `up -d --no-build`, health 200; публично: `/` → 200, `/login/` → 200, `/health/ready` → 200, HTTP → 301 HTTPS, сертификат валиден.
- **Инфраструктура:** контейнеры с лимитами CPU/RAM, ротацией логов json-file, healthchecks (включая worker/beat); образ версионируется через `MMP_IMAGE_TAG`; диск после очистки dangling-образов ~65%; нагрузка на VPS высокая (1 CPU, swap используется) — следить за ресурсами.
- **Аккаунты:** суперпользователь/админ в production пока не создан.
- **Наблюдение вне зоны проекта:** `certbot renew --dry-run` для существующего стороннего сайта на том же nginx завершился ошибкой (не `mmp.big-black.store`); конфигурацию чужого сайта не меняли — сообщить владельцу при необходимости.

## Открытые задачи этапа 0.1

- Нет; все FIX-* закрыты или исключены владельцем (FIX-005, FIX-025, FIX-027). Осталось смержить PR стабилизации в `develop`.

## Следующее действие

1. Смержить `feature/T-020-stabilization` в `develop` через PR с зелёным CI, удалить feature-ветку.
2. Новая feature-ветка от `develop`: T-012 (Server/Endpoint), затем T-013/T-014, T-044 (AuditEvent), T-015/T-016.

## Блокеры / вопросы к владельцу

- Название бренда, logo и окончательные дизайнерские токены не утверждены.
- Лимиты хранения raw monitoring history и пользовательской информации — определить по требованиям.
- Суперпользователь для `/django-admin/` не создан (нужен согласованный логин/пароль или отказ от Django Admin в пользу собственной админки).
- Возврат отключённого стороннего прокси-сервиса потребует освобождения порта 443 (сейчас занят nginx).
