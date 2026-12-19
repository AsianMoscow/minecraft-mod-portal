# TESTING.md — стратегия тестирования

Тесты реализованы в `apps/*/tests/`; приведённые ниже требования задают стратегию и качество при добавлении новых проверок.

## Слои

| Слой | Пример | Обязательность |
|---|---|---|
| Unit | Проверка нормализации модов, логики diff, прав доступа | Для логики каждого модуля |
| Integration | Django ORM + PostgreSQL, Celery с тестовой очередью, Scrapy parser на фикстуре | Для модулей с IO |
| Contract | Объявленный API v1 между catalog/crawler/moderation/monitoring | При каждом изменении контракта |
| Security | Permission matrix, CSRF, SSRF, XSS, ограничения загрузок | Для внешнего ввода и админки |
| UI/E2E | Список серверов, фильтрация, diff, скачивание backup | Для критичных пользовательских сценариев |
| Regression | Связанные модули и ключевые бизнес-инварианты | Перед merge и релизом |
| Smoke | HTTP health, БД, фоновые worker, migrations, проверка страниц | Перед/после согласованного деплоя |

## Обязательные кейсы

- `user` не может создать/изменить/удалить сервер ни через HTML, ни HTMX/HTTP.
- Паук не записывает факт в опубликованную карточку до принятия; diff показывает old/new и source; отклонение ничего не меняет; частичное принятие меняет только выбранное.
- Ручная правка при конкурирующем proposal вызывает конфликт версии, а не silent overwrite.
- Мониторинг работает с таймаутом и недоступным сервером; не пишет «0 игроков» вместо unknown; 5-минутные задания не дублируются.
- Распределение crawl заданий не сваливается на один момент, в среднем ~24ч/site, manual refresh throttled.
- Backup доступен только admin, не содержит секреты, манифест валиден; пробное восстановление на отдельном dev/test окружении восстанавливает референтные данные.
- SSRF: приватные IP, metadata, redirect на localhost, DNS rebinding, подозрительные схемы/порты отклоняются.
- Наличие сайта/JS не требуется для просмотра базового каталога; HTMX формы безопасны.

## Изоляция

Только тестовая PostgreSQL/Redis и фикстуры. Никаких внешних реальных запросов к Minecraft-серверам в unit tests: мок/локальный тестовый сервер и снимки данных. Тесты веб-паука работают по локальным HTML-фикстурам; live-check — отдельная одобренная интеграционная проверка.

## Команды (фактические, проверенные 2026-12-17)

Только изолированный dev или отдельный тестовый Compose-проект со своей сетью, БД, синтетическими данными и `.env.dev`. Запрещены production-файлы, сеть и БД.

Из чистого распакованного архива проверяемого коммита с отдельным `.env.dev` и полным SHA в `sha`:

```bash
set -euo pipefail
[[ $sha =~ ^[0-9a-f]{40}$ ]]
export DEV_REVISION="$sha"
dc() { docker compose --env-file .env.dev -p portal-dev -f compose.dev.yaml "$@"; }
docker build --target dev --label "org.opencontainers.image.revision=$sha" -t "mmp-web:dev-$sha" .
dc up -d --wait db redis
dc run --rm --no-deps web pytest
dc run --rm --no-deps web ruff check .
dc run --rm --no-deps web python manage.py check
dc run --rm --no-deps web python manage.py makemigrations --check --dry-run
```

Проверка health 503 (интеграционно, только dev): остановить `redis` в `portal-dev`, `curl http://localhost:<dev-port>/health/ready` → 503 `redis: false`; запустить обратно → 200.

Локально (Windows, Python 3.12 venv): `py -3.12 -m venv .venv`, `.venv\Scripts\python -m pip install -e ".[dev]"`, затем `.venv\Scripts\python -m pytest` (часть тестов требует PostgreSQL, поэтому полный прогон — в `portal-dev`), `manage.py check`, `.venv\Scripts\ruff check .`.

На dev-хосте без root и без production-БД: `bash scripts/check-local.sh` — создаёт временный PostgreSQL через `pg_virtualenv` и временный Redis на одноразовом unix-сокете, очищает переменные production/dev и последовательно запускает `manage.py check`, `makemigrations --check --dry-run --no-input`, полный `pytest`, `ruff check --no-cache .`; временные кластер/сокет удаляются при выходе. Можно передать аргументы pytest: `bash scripts/check-local.sh apps/catalog`. Если системные PostgreSQL/Redis недоступны, в `PATH` можно добавить пользовательские обёртки (без root). Изоляцию `portal-dev` от production проверяет `bash scripts/check-dev-isolation.sh`.

Проверено 2026-12-19 на dev-хосте (VPS-09): `PATH="$HOME/.local/mmp-env/bin:$PATH" bash scripts/check-local.sh apps/core apps/monitoring/tests/test_scheduler.py apps/backup/tests/test_restore_rehearsal.py --tb=short` — `24 passed in 17.38s`, system check OK, `No changes detected`, Ruff `All checks passed!`.

Версии зависимостей зафиксированы в `pyproject.toml` и `constraints.txt` (используется в `Dockerfile` через `PIP_CONSTRAINT`). Каждый запуск фиксировать в TASKS/HANDOFF.

## Quality gate

Шаг: его тесты зелёные; feature: unit+integration+contract по затронутым контрактам, security и регрессия зависимостей; release: полный набор + smoke + проверка dev + согласование owner. Нельзя объявить READY, если тесты в реальности не запускались.
