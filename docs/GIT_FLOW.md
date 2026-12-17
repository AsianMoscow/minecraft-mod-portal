# GIT_FLOW.md — ветвление, релизы и коммиты

## Ветки

- `main` — только выпущенные релизы; теги `vX.Y.Z`; protected.
- `develop` — интеграционная проверенная версия; protected.
- `feature/<ticket>-<short-name>` — ответвление от develop для модуля/функции, например `feature/T-020-monitoring-ping`.
- `release/<version>` — от develop; только стабилизация, документы, багфиксы.
- `hotfix/<version>-<short-name>` — от main, срочные production-исправления.

## Работа над feature

```bash
git fetch --all
git switch develop
git pull --ff-only
git switch -c feature/T-020-monitoring-ping
# один маленький шаг + тесты + TASKS/HANDOFF
git add <specific-files>
git commit -m "feat(monitoring): add ping DTO [T-020]"
# следующий маленький шаг — отдельный коммит
```

Команды — примеры, не исполнять без проверки состояния репозитория. Слияние feature в develop через review/MR или проверенный merge, без переписывания защищённой истории.

## Release

1. Из develop ответвить `release/X.Y.Z`, заморозить новые функции.
2. Запустить тесты, security checks, migrations dry-run, UI smoke tests на dev окружении.
3. Обновить CHANGELOG и release notes, проверить совместимость данных/backup, получить согласование владельца.
4. Merge release → `main`, tag `vX.Y.Z`, merge release обратно в `develop`; git history сохраняется.
5. Деплой production после отдельного подтверждения, smoke tests, отметка версии в HANDOFF/operations журнале.

## Hotfix

1. Создать `hotfix/X.Y.Z-description` от main, атомарно исправить проблему, тесты.
2. Проверка/согласование, merge в main с patch tag, **обязательно** перенос в develop (и активную release при необходимости).
3. Проверка контракта/миграций и production smoke test после согласованного деплоя.

## Политика коммитов

**Один небольшой завершённый шаг = один коммит после тестов**. Для каждого коммита есть ID и документируемый результат. Не смешивать массовое форматирование и новое поведение в одном шаге. Не коммитить секреты, дампы, собранные архивы или локальные volume. `--force` в protected branches запрещён.

## Rollback

Версию кода можно откатить прежним образом/тегом, но миграция БД может быть необратимой — перед критичной миграцией нужен план обратимого применения или ручная подтверждённая копия/restore. Простое `git revert` не гарантирует восстановление данных.
