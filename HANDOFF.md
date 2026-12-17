# HANDOFF.md — передача состояния между ИИ-агентами

T-012b, feature/catalog-foundation (от T-012a ca03d48): добавлена модель `Endpoint` (FK `Server`, нормализуемый `hostname` DNS/IPv4/IPv6 без сетевых запросов, `port` 1–65535, `edition` java/bedrock, `is_primary`, `last_validated_at`), миграция `0002_endpoint`, DB unique `(server, hostname, port)` и check constraints. Проверено на PostgreSQL изолированного portal-dev: `pytest apps/catalog` — 30 passed, `manage.py check` и `makemigrations --check --dry-run` OK, `catalog.0002` применена, откачена в zero и применена повторно на пустой временной БД, Ruff и `git diff --check` OK. Временный каталог VPS `/tmp/cat012b.hY5GZz` и временная БД удалены. Production 0.1.0 не менялся, S13 BLOCKED; следующий шаг — T-013a (`Modpack`), только dev/test.

T-012a, feature/catalog-foundation (от T-012.0 fb0c6d4): зарегистрировано `apps.catalog`, создана модель `Server` (`slug`, `name`, `edition` java/bedrock, `minecraft_version`, `description`, `logo`, `visibility` hidden/published/archived, `version`, timestamps) с DB-ограничениями и миграцией `0001_create_server`. Проверено в изолированном portal-dev на PostgreSQL: `pytest apps/catalog` — 6 passed, `makemigrations --check --dry-run` — No changes detected, обратимость `catalog.0001` на пустой временной БД (zero → forward) успешна, Ruff OK, `git diff --check` OK. Следующий шаг — T-012b (`Endpoint`). Production 0.1.0 не менялся, S13 BLOCKED, T-012b и далее только dev/test.

T-012.0, feature/catalog-foundation от origin/develop 5c187a3 (PR #8): согласованный план каталога и подшаги T-012..T-018/T-044 перенесены в TASKS.md, запрет T-012 заменён разрешением работать только в изолированном dev/test. `Endpoint.hostname` (DNS/IPv4/IPv6, порт отдельно) согласован в DATA_MODEL и catalog/SPEC. S13 BLOCKED, production не деплоить. Следующий шаг — T-012a (Server).

REV-12, feature/rev12-report после PR #7 (a2d48b4): изменён только nginx портала, закрытая копия сохранена. nginx -t, reload, GET 200/200/404/200 и 301 OK, заголовки однократны, HSTS сохранён. REV завершены, стенд rev02 очищен. S13 заблокирован решением владельца, приложение production 0.1.0; остановка до нового поручения.

REV-06 после REV-04 (506d91a): rev02 комплект A, тег и ID трёх сервисов совпали, отрицательные проверки до up успешны. Далее REV-07. REV-04: ORM и SHA256 OK. REV-05: 49 passed, Ruff/check/миграции OK.

feature/rev-stabilization от 458d806: REV-01 PR #6 MERGED, S14 проверен. Далее REV-02. Разрешены временный test и очистка его ресурсов, REV-10 с отказом при конфликте, после merge только nginx портала с копией и откатом. S13 BLOCKED, T-012 не начинать.

S14, feature/stabilization-report от develop e5995f4 (PR #5, S12 c1fbef6, три проверки прошли). Dev 49 passed, Ruff/check/миграции OK. По решению владельца S13 BLOCKED, FIX-040 открыт: production 0.1.0 без revision, все пять контейнеров healthy, HTTPS /, /login/, /health/ready → 200. Архив и скрипты оставлены с прежними правами по решению владельца. Работа остановлена. Деплой только при новом разрешении, откат вместе с прежним Compose. T-012 не начинать.

- S01–03: дамп 0600, прочие временные файлы оставлены владельцем; исключения FIX-005/025/027 сохранены.
- S04–05: проверка истории и отрицательные сценарии сканера, accounts 40 passed.
- S06–10a: dev worker/beat STOP 165с unhealthy → CONT healthy, совместный запуск Healthy. Синтетическое восстановление 100 строк с checksum, пересоздание БД с сохранением маркера, web A→B→A с разными ID и ready 200.
- S11: обезличены текущие документы. Владелец принял риск прежних ревизий, история не переписывалась. Канал доступа, ключ, пароль сохранять. Остаются дубли заголовков на reverse proxy.
