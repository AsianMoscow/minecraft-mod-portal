# Ручной экспорт и восстановление резервной копии

## Что скачивает администратор

Администратор (`backup.export`) открывает `/control/backup/` и нажимает «Скачать все данные».
Создаётся задание `BackupJob` (`queued` → `running` → `ready` / `failed`), worker собирает архив в
private storage вне web root (`BACKUP_STORAGE_ROOT`, по умолчанию `.private/backups/`, chmod 0700/0600).

Архив — `tar.gz`, имя `backup-<job_id>-<UTC timestamp>.tar.gz`:

- `database.sql` — логический дамп PostgreSQL (`pg_dump --format=plain --no-owner --no-privileges`);
- `media/**` — файлы из `MEDIA_ROOT` (без symlink, `.env` и `.env.*`);
- `manifest.json` — `manifest_version`, `app_version`, `db_format: postgresql-plain`, `created_at` UTC,
  список `files` с `path`, `sha256`, `size_bytes`.

В архиве нет `.env`, секретов, паролей, TLS-ключей и `SECRET_KEY` Django; пароли пользователей
остаются только хешами в PostgreSQL. Внутренние пути хранения не выводятся в UI.

## Скачивание и очистка

`GET /control/backup/jobs/<id>/download/` доступен только admin (`backup.export`), проверяет срок
хранения и отдаёт файл потоково (`FileResponse`, `Content-Disposition: attachment`). Неготовое задание
даёт `409`, истёкший/отсутствующий/недопустимый путь — `410`. Истёкшие архивы удаляет
`cleanup_expired_jobs` (статус `failed`, `error_code=archive_expired`, путь/хеш очищаются; удаляются
только файлы внутри `BACKUP_STORAGE_ROOT`).

## Зависшие задания

Задание в статусе `queued` или `running` дольше `BACKUP_JOB_STALE_SECONDS` (по умолчанию 3600 секунд)
считается зависшим: при открытии `/control/backup/` или запросе нового экспорта оно переводится в
`failed` с `error_code=export_timeout`, после чего создание нового архива разблокируется. Очистка
истёкших готовых архивов выполняется функцией `cleanup_expired_jobs` при открытии страницы, скачивании
и создании задания.

## Проверка архива и автоматизированная репетиция

Проверка и безопасная распаковка: `apps.backup.restore.verify_archive(path)` проверяет допустимые
имена членов (`database.sql`, `manifest.json`, `media/...` без absolute/`..`/backslash/NUL),
`manifest.json`, размеры и SHA-256 всех файлов; `extract_archive(path, destination)` распаковывает
только после успешной проверки.

Автоматизированная репетиция на изолированных PostgreSQL/Redis:

```sh
bash scripts/check-local.sh apps/backup/tests/test_restore_rehearsal.py
```

Тест снимает реальный `pg_dump` текущей тестовой БД и media во временный архив, проверяет manifest
и checksums, восстанавливает `database.sql` через `psql` в отдельную временную БД, сравнивает
каталожную запись `Server`, историю `StatusSample` и `AuditEvent`, восстанавливает media и
сравнивает байты файла; временная БД удаляется в `finally`.

## Ручное восстановление в изолированном окружении

1. **Никогда не выполнять restore на production без отдельного подтверждения владельца.** Сначала
   поднять изолированное dev/test-окружение с чистой БД и каталогом media.
2. Проверить архив: `apps.backup.restore.verify_archive(archive_path)` (или распаковать и сверить
   `manifest.json`/SHA-256 вручную); распаковать через `extract_archive`.
3. Создать отдельную пустую БД и восстановить SQL:
   `psql --no-psqlrc --set ON_ERROR_STOP=1 --dbname=<db> --file=<extracted>/database.sql`
   (либо `apps.backup.restore.restore_database(sql_path, db_name)`).
4. Скопировать media из `<extracted>/media/` в целевой `MEDIA_ROOT` (или `restore_media(extracted_root, target_media_root)`).
5. Применить миграции к восстановленной БД (`python manage.py migrate --noinput`) и проверить
   каталог, историю мониторинга/аудит, публикации, логические связи, отзывы и media/checksums.
6. Секреты (включая `SECRET_KEY`) задать отдельно в окружении; сессии после переноса могут
   потребовать повторного входа.

Production restore — только после согласования: остановить пишущие сервисы, при возможности
сохранить текущее состояние, выполнить восстановление и smoke-проверки; фиксировать инициатора,
время и статус операции без содержимого архива.
