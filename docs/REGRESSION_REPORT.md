# REGRESSION_REPORT — 20.12.2026

Отчёт о фактически выполненных проверках после PH-04 и backlog-партии (ветка `feature/production-hot`, production hot-деплой `013bd6c`).

## Прошедшие проверки

| Область | Команда / сценарий | Результат |
|---|---|---|
| Аудит | `pytest apps/audit` (включая `test_integration.py`, `test_audit_recorder.py`) | **68 passed** |
| Связи сервера в админке (AUD-09.3) | `pytest apps/dashboard/tests/test_server_relations.py` | **2 passed** |
| Связи + аудит + редактирование | `pytest test_server_relations.py test_audit_users_edit.py apps/audit/tests/test_integration.py` | **12 passed** |
| Каталог, модерация, backup, dashboard | `pytest apps/catalog apps/moderation apps/backup apps/dashboard` | **452 passed, 2 failed**; `test_deployment_config` исправлен и прошёл (2 passed), `test_restore_rehearsal` не запускается локально из-за отсутствия `pg_dump` |
| Модерация + backup + batch | `test_decide_mods.py test_decide_wipes.py test_decide_gameplay.py apps/dashboard/tests/test_batch.py` | **26 passed** |
| Backup | `test_stale_jobs.py test_export.py test_status_download.py` | **23 passed** |
| Сообщество | `pytest apps/community` | **71 passed** |
| Crawler / LoliLand | `pytest apps/crawler` | **127 passed** |
| Восстановление backup | Фактический restore production dump в temp DB (PH-03c) | Счётчики совпали: 7 серверов, 227 модов, 7 вайпов, 75 предложений; temp DB удалена |
| Линтеры и секреты | `ruff check .`, `git diff --check`, `.github/scripts/check_leaks.sh` | OK |

## Не выполнено локально / ограничения среды

- Полный `pytest` за один запуск не завершён: превышен лимит времени инструмента; вместо него выполнены модульные прогоны выше (452 + 68 + 71 + 127 и др.).
- `test_restore_rehearsal_server_history_and_media_match`: локально отсутствует бинарник `pg_dump`; на production restore проверен фактически.
- E2E-01..24 и Playwright-проверки (AUD-12) не запускались: пакет `playwright` не установлен в тестовом venv.
- Scrapy-адаптер (AUD-04) не реализован: текущий `SafeFetcher` и доменные адаптеры покрывают рабочие источники; добавление Scrapy требует отдельного архитектурного решения.

## Production smoke (после hot-деплоя `013bd6c`)

- `/`, `/catalog/`, `/servers/hitech/`, `/health/ready`, `/login/` — HTTP 200.
- `/control/`, `/control/backup/` для гостя — HTTP 403.
- Все 5 сервисов `portal-prod` — healthy.
