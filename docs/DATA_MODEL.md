# DATA_MODEL.md — предметная модель данных (проект)

Это логическая спецификация, **не готовые Django-модели**. Поля и связи уточнять атомарными задачами; избегать преждевременного копирования всего документа в гигантскую миграцию.

## Accounts (реализовано: `apps.accounts`, T-009–T-011)

| Entity | Поля (фактические) | Ограничения/заметки |
|---|---|---|
| `User` (`accounts.User`, `AUTH_USER_MODEL`) | `id`, `username` (логин), `email`, `password` (хеш), `role` (`user`/`admin`), `is_active`, `is_staff`, `is_superuser`, `first_name`, `last_name`, `date_joined`, `last_login` | `username` и `email` уникальны и обязательны; `role` по умолчанию `user`, индекс; `create_superuser` → `role=admin`; права каталога проверяются по `role` через `apps.accounts.permissions`, а не по `is_staff`. Публичный DTO `PublicProfile`: только `id`, `username`, `date_joined`. |
| `Profile` | — | запланировано (ACCOUNTS-04), ещё не реализовано |

## Catalog

| Entity | Поля (ключевые) | Ограничения/заметки |
|---|---|---|
| `Server` (реализовано: `apps.catalog`, T-012a) | id, slug, name, edition, minecraft_version, description, logo, visibility, version, created_at, updated_at | slug unique; edition `java`/`bedrock`; visibility `hidden`/`published`/`archived` (по умолчанию hidden), soft archive; version ≥ 1; DB check constraints; version increment on curated edits |
| `Endpoint` (реализовано: `apps.catalog`, T-012b) | server_id, hostname, port, edition, is_primary, last_validated_at | `hostname` — DNS-имя, IPv4 или IPv6; нормализуется к lower-case/canonical IP без сетевых запросов; URL, путь, порт в адресе и пустой адрес отклоняются; порт 1–65535 отдельно; unique `(server, hostname, port)`; edition `java`/`bedrock`; нет секретов |
| `Modpack` (реализовано: `apps.catalog`, T-013a) | id, server_id, name, loader, loader_version?, version?, download_url?, updated_at | FK сервера (`related_name=modpacks`); `name` и `loader` непустые; отсутствующие `version`/`loader_version`/`download_url` хранятся как NULL; `download_url` — только внешний http/https без учётных данных, нормализуется; DB check схемы и непустых полей |
| `Mod` (реализовано: `apps.catalog`, T-013b) | id, canonical_name, created_at, updated_at | `canonical_name` уникально и нормализуется: Unicode NFKC, casefold, обрезка и схлопывание пробелов; пустое имя и управляющие символы отклоняются; поиск `Mod.objects.search_by_name(query)` по нормализованной подстроке; алиасы и source_ref запланированы отдельно |
| `ServerMod` (реализовано: `apps.catalog`, T-013c) | id, server_id, modpack_id?, mod_id, mod_version?, verified_at? | FK сервера, необязательный модпак (только того же сервера, проверяется валидацией и сохранением), FK мода; отсутствующие `mod_version`/`verified_at` хранятся как NULL; unique `(server, modpack, mod)` с `NULLS NOT DISTINCT` для уникальности назначения; удаление связи не удаляет мод; `related_name=server_mods` |
| `WipeEvent` (реализовано: `apps.catalog`, T-014a) | server_id, wipe_type?, occurred_at?, announced_for?, source_ref?, note, status, created_at, updated_at | статус `occurred` требует `occurred_at`; `announced` требует `announced_for` и запрещает `occurred_at`; `unknown` (по умолчанию) хранит обе даты NULL — нельзя выдумывать даты; FK `Server` `related_name=wipe_events`; DB check constraints; история сортируется по датам с NULL в конце |
| `GameFeature` (реализовано: `apps.catalog`, T-014b) | server_id, key, value | PvP, PvE, экономика, приват, квесты, донат, правила, сложность; ключ нормализуется (casefold, пробелы), непустой до 64 символов; значение непустое; unique `(server, key)`; FK `Server` `related_name=game_features` |
| `ServerLink` (реализовано: `apps.catalog`, T-014c) | server_id, link_type, url, is_official | типы `website`/`discord`/`telegram`/`vk`; URL непустой, только внешний http/https без учётных данных, нормализуется; DB check типа и схемы; FK `Server` `related_name=links`; `is_official` по умолчанию False |
| `MediaAsset` (реализовано: `apps.catalog`, T-014d) | server_id, media_type, file_or_external_url, attribution?, sort_order | типы `image`/`video`; источник непустой, только внешний http/https без учётных данных, нормализуется (локальные файлы и опасные схемы отклоняются); `attribution` пустой → NULL; `sort_order` ≥ 0, порядок стабилен по `(server_id, sort_order, pk)`; FK `Server` `related_name=media_assets`; проверка лицензии, файла и EXIF для загрузки — отдельная задача |

## Monitoring

| Entity | Поля | Примечание |
|---|---|---|
| `StatusSample` (реализовано: `apps.monitoring`, T-019/T-022) | endpoint_id, checked_at, window_start?, availability, players_online?, players_max?, latency_ms?, error_code? | `(endpoint_id,checked_at)` индекс `mon_sample_endpoint_time_idx`, UTC; availability `online`/`offline`/`unknown`/`error`; `players_online <= players_max` при обоих значениях, не-`online` хранит оба NULL; unknown != zero; частичный unique `(endpoint_id, window_start)` для 5-минутного окна idempotent-проверки |
| `CheckDispatch` (реализовано: `apps.monitoring`, T-023) | endpoint_id, window_start, created_at | отметка постановки задачи проверки; unique `(endpoint_id, window_start)`, индекс по `(window_start, endpoint_id)`; не даёт планировщику ставить дубль задачи в том же 5-минутном окне |
| `StatusAggregate` | endpoint_id, bucket_start, resolution, min?, max?, avg?, uptime_ratio?, samples_count | optional; графики 24ч/7д/30д |

## Crawler & Moderation

| Entity | Поля | Примечание |
|---|---|---|
| `CrawlSource` | server_id, url, is_approved, enabled, robots_state, schedule_slot, next_due_at, last_checked_at, backoff_until, created_at, updated_at | admin-approved; unique `(server, normalized url)`; слот 0–287; URL только http(s) на портах 80/443 без учётных данных |
| `CrawlRun` | source_id, started_at, completed_at?, outcome (`queued`/`running`/`succeeded`/`failed`/`blocked`), pages_count, bytes_count, error_code, extractor_version, created_at, updated_at | история запусков; partial unique на один активный (`queued`/`running`) запуск источника; DB check согласованности outcome/completed_at |
| `DiscoveredFact` | run_id, server_id, field_key (контракт `crawler`, ранее field_path), value, evidence?, source_url, fingerprint, fetched_at, confidence? | proposed only, not public truth; DTO реализован в `apps.crawler.extract` (T-030), запись в БД и `run_id` подключаются на шаге handoff |
| `ChangeProposal` (реализовано: `apps.moderation`, T-033) | server_id, base_version, fingerprint, status, created_at, updated_at, source_run_id?, reviewer_id? | optimistic lock against manual edits; статусы pending/accepted/partially_accepted/rejected/conflicted; уникальный SHA-256 fingerprint исключает replay |
| `FieldDiff` (реализовано: `apps.moderation`, T-033) | proposal_id, field_path, change_type (add/remove/replace), before_value?, after_value?, accepted?, position | ordered list diffs for mods; unique `(proposal, position)`; add требует before=NULL, remove после=NULL |
| `ModerationDecision` (реализовано: `apps.moderation`, T-033) | proposal_id, reviewer_id, decision_type, accepted_paths, reason, resulting_server_version?, decided_at | append-only история решений; принятые пути нормализуются и проверяются по типу решения |
| `ManualFieldLock` (реализовано: `apps.moderation`, T-036) | server_id, field_path, locked_by_id, reason, created_at | ручная блокировка curated-поля от предложений веб-паука; unique `(server, field_path)`; снимается admin; пишет аудит блокировки/разблокировки |

## Accounts, Community, Knowledge

| Entity | Поля | Примечание |
|---|---|---|
| `User` | id, email/login, password_hash, is_active, is_staff, date_joined | custom User **до** первой миграции |
| `Profile` | user_id, display_name, avatar?, bio? | доступность/приватность |
| `Review` (реализовано: `apps.community`, T-038) | server_id, user_id, rating 1–5, body (до 4000), moderation_state pending/approved/rejected/hidden, created_at, updated_at | один отзыв на пару `(server, user)` (unique); по умолчанию `pending`; автор и сервер после создания неизменяемы; индексы по `(server, moderation_state, -created_at)` и `(moderation_state, -created_at)` |
| `Comment` (реализовано: `apps.community`, T-038) | article_id (положительный ID без FK до появления `knowledge.Article`), parent_id?, user_id, body (до 4000), moderation_state, created_at, updated_at | по умолчанию `pending`; родитель из той же статьи, не сам комментарий; автор/статья/родитель неизменяемы; индексы по `(article_id, moderation_state, created_at)` и `(moderation_state, created_at)` |
| `Report` (реализовано: `apps.community`, T-038) | reporter_id, target_type review/comment, target_id, reason (до 1000), status open/reviewed/dismissed, reviewer_id?, reviewed_at?, created_at, updated_at | один открытый отчёт заявителя на цель (partial unique); для закрытого статуса обязательны reviewer и reviewed_at; заявитель и цель неизменяемы; индексы по `(status, -created_at)` и `(target_type, target_id, -created_at)` |
| `Article` (реализовано: `apps.knowledge`, T-041) | slug (unique), title, summary, body, category_id?, author_id, status draft/published/archived (default draft), published_at?, version, created_at, updated_at | `published` требует `published_at`; `ArticleQuerySet.published()`; индексы `(status, -published_at)` и `(category, status, -published_at)`; safe rendering — T-042 |
| `ArticleRevision` (реализовано: `apps.knowledge`, T-041) | article_id, revision_number, author_id, content_snapshot JSON, reason, created_at | уникальный `(article, revision_number)`; снимок/номер проверяются; ревизия неизменяема и не удаляется; каскад со статьёй |
| `Category` (реализовано: `apps.knowledge`, T-041) | slug (unique), name, parent_id?, created_at, updated_at | запрет self-parent и циклов; индекс `(parent_id, name)` |

## Audit & Backup

| Entity | Поля | Примечание |
|---|---|---|
| `AuditEvent` (реализовано: `apps.audit`, T-044a) | id, actor_id?, actor_type (`user`/`system`), verb, target_type, target_id, request_id?, job_id?, idempotency_key? (unique), before_hash?, after_hash?, metadata_redacted, created_at | append-only на уровне приложения: изменение/удаление через модель запрещены; actor `user` требует actor_id, `system` — NULL; metadata_redacted — JSON-объект до 4096 байт; idempotency_key — SHA-256 ключа request/job/операции для дедупликации; индексы по `(actor_id, -created_at)` и `(target_type, target_id, -created_at)`; UI редактирования нет |
| `BackupJob` | id, requester_id, status (`queued`/`running`/`ready`/`failed`), requested_at, started_at?, finished_at?, archive_path_internal, sha256, size_bytes?, expires_at?, error_code, created_at, updated_at | локальный временный файл, admin only; индексы по статусу/времени и requester/времени; `ready` требует finished_at, путь, sha256 и размер |

## Принципы

- Все временные метки timezone-aware UTC в БД; пользовательские интерфейсы локализуют.
- Индексы по slug, server_id+timestamp, pending proposals, next_due_at, moderation status; реальные планы запросов проверять нагрузочным тестом.
- Критичные операции версии каталога через optimistic locking.
- Стратегия retention samples/raw HTML, веса архивов/пользовательских данных **не утверждена**, оценить объём/законность и согласовать отдельно. Нельзя бесконечно хранить полные копии внешних сайтов.
- Персональные данные ограничивать необходимым минимумом и документировать условия удаления/экспорта.
