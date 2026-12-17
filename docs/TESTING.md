# TESTING.md — стратегия тестирования

**Тесты пока не реализованы.** Эти требования определяют, что агент создаёт в процессе разработки.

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

В каталоге приложения на VPS (`/opt/mmp/app`), `dev`-образ с pytest/ruff:

```bash
docker build --target dev -t mmp-web:dev .
docker run --rm mmp-web:dev pytest
docker run --rm mmp-web:dev ruff check .
docker run --rm mmp-web:dev python manage.py check
docker run --rm mmp-web:dev python manage.py makemigrations --check --dry-run
```

Локально (Windows, Python 3.12 venv): `py -3.12 -m venv .venv`, `.venv\Scripts\python -m pip install -e ".[dev]"`, затем `.venv\Scripts\python -m pytest`, `manage.py check`, `.venv\Scripts\ruff check .`.

`compose.dev.yaml` (T-003) ещё не создан; команды с `-p portal-dev` появятся после него. Каждый запуск фиксировать в TASKS/HANDOFF.

## Quality gate

Шаг: его тесты зелёные; feature: unit+integration+contract по затронутым контрактам, security и регрессия зависимостей; release: полный набор + smoke + проверка dev + согласование owner. Нельзя объявить READY, если тесты в реальности не запускались.
