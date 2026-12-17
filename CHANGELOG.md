# CHANGELOG.md

Формат: Keep a Changelog (Added/Changed/Fixed/Security). Релизный changelog описывает **реализованные пользовательские изменения**, не список планов.

## [Unreleased]

- REV-09/10: синхронное и асинхронное создание пользователей требует непустой email. Для суперпользователя обязательна роль `admin`; конфликт вызывает `ValueError` до записи. Существующие записи не меняются.

- REV-09: создание аккаунта через синхронные и асинхронные методы менеджера требует непустой email.

### Documentation

- Создан комплект исходных проектных требований и инструкций для ИИ-агентов по интервью 2026-12-17.
- Зафиксированы Django + HTMX, PostgreSQL, Docker Compose, один Linux VPS, Git Flow, модульный монолит и правила безопасности.
- Описаны каталог, мониторинг, веб-паук, diff-модерация, сообщество, база знаний, своя админка, аудит, аккаунты и ручной экспорт.

### Foundation

- T-001: заложен минимальный Django-проект (`config/`, `apps/core`, `pyproject.toml`, настройки из окружения, `pytest` и `ruff`), приложение `core` зарегистрировано; пользовательских функций пока нет.
- T-002: добавлен многостадийный `Dockerfile` (`prod`/`dev`) с непривилегированным пользователем `app` (UID 10001).
- T-005: добавлен `.env.example` и таблица переменных окружения в `docs/OPERATIONS.md` (без секретов).
- T-006: добавлены `/health/live` и `/health/ready` (проверка PostgreSQL и Redis, 503 при сбое) и JSON-формат логов.
- T-004: добавлен `compose.prod.yaml` (web, db, redis, worker, beat; БД/Redis без внешних портов, healthchecks, volume `pgdata`) и `config/celery.py`. Стек запущен на VPS под проектом `portal-prod`: миграции применены, статика собрана, `https://portal.example.org/health/live` и `/health/ready` отвечают 200, `/django-admin/login/` доступен. Пользовательских страниц пока нет.
- T-007: подтверждён quality gate в `dev`-образе (`pytest` 8 passed, `ruff` ok, `makemigrations --check --dry-run` — No changes detected), команды описаны в `docs/TESTING.md`.
- T-009: добавлено приложение `accounts` с custom-моделью `User` (`AUTH_USER_MODEL=accounts.User`, уникальные `username` и `email`) и миграцией `0001_initial`. На VPS образ пересобран, пустая БД `mmp` пересоздана по согласованию, миграции применены, стек healthy.
- T-003: добавлен `compose.dev.yaml` + `.env.dev.example` для изолированного окружения `portal-dev` (отдельные сеть/volume, loopback-порт 8002); на VPS запущены web/db/redis/worker/beat, миграции применены, health 200.
- T-010/T-011: добавлены вход/выход (`/login/`, `/logout/` только POST, CSRF), светлая главная страница, роли `user`/`admin`, серверная матрица полномочий (`require_permission`/`permission_required`) и `accounts.Identity.v1` (`get_public_profile`); миграция `accounts.0002` применена на VPS, `https://portal.example.org/` и `/login/` отвечают 200.
- Настроены Compose и HTTPS.

### Stabilization (этап 0.1)

- **Процесс:** ужесточены правила AGENTS.md (одна задача = один коммит, DONE только после полной приёмки, изоляция тестов от production, запрет вывода секретов и отключения проверки SSH-ключа); добавлено обязательное сжатие контекста после каждой задачи; заведён backlog FIX-001–FIX-045.
- **Безопасность:** удалён устаревший API-ключ Tokenator из глобального конфига OpenCode; текущие документы обезличены без изменения истории, детали вынесены в приватные заметки вне Git; добавлены реальные CSRF-тесты (403 без токена), проверка Secure/HttpOnly/SameSite cookies, обязательность email при создании пользователя, расширенные тесты матрицы полномочий; `check --deploy` без предупреждений.
- **Зависимости и CI:** версии зависимостей зафиксированы (`pyproject.toml` + `constraints.txt`), pytest обновлён до 9.0.3 по результатам `pip-audit`; добавлен GitHub Actions CI (pytest/ruff/migrations, secret-scan, pip-audit), успешные проверки обязательны для PR.
- **Надёжность:** в 0.1 проверены restart и восстановление в пределах production-кластера; смена тегов одного образа не доказала откат. В 0.2 в dev проверены синтетический restore (100 строк и checksum), пересоздание контейнера БД и откат web между разными сборками. Добавлен контроль прогресса Celery и сканирование истории Git.
- **Документация:** добавлены ADR-0004..0006, актуализированы README, ARCHITECTURE, DATA_MODEL, accounts SPEC, OPERATIONS, TESTING, HANDOFF.

### Product

- T-017a: добавлена светлая публичная страница каталога `/catalog/` с GET-фильтрами по изданию, версии Minecraft, загрузчику и моду, пагинацией и пустым состоянием; без JavaScript фильтры сохраняются, значения экранируются. Модели каталога и `ServerReader.v1` реализованы; админка и редактор серверов ещё не готовы.
