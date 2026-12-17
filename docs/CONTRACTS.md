# CONTRACTS.md — публичные контракты модулей

**Статус:** проект контрактов v1; реализовать и подтвердить тестами. Контрактом считается документированный интерфейс сервиса/события и его семантика, а не случайный импорт функции.

## Общие соглашения

- Вход/выход сервисов — DTO с типами и версионированием (`v1`); ID — стабильный `UUID` или `bigint` по принятому решению, не смешивать типы. Внешние публичные URL используют `slug`.
- Время UTC с timezone-aware значением. `null` означает «источник не сообщил / неизвестно», а не ноль или false.
- Ошибки: `NotFound`, `PermissionDenied`, `Conflict`, `ValidationError`, `ExternalUnavailable`, `RateLimited`. Никаких silent failures.
- Cross-app write только через владеющий модулем service. Допускаются документированные FK/ID для целостности и селекторы на чтение; нельзя мутировать чужую модель напрямую.
- Любое **аддитивное** изменение описать и покрыть контрактным тестом. Удаление/переименование поля, изменение смысла, ужесточение ограничений — breaking: approval + новый version + migration + период совместимости + план отката.

## Определение сервисов v1 (проект)

### `catalog.ServerReader.v1` (get/list/endpoint/version/detail реализованы: T-016a/T-016b/T-018a)
- `get_server(server_id) -> ServerSummary | NotFound`
- `get_server_detail(slug) -> ServerDetail | NotFound` — только `visibility=published`; скрытый, архивный и отсутствующий сервер → `NotFound`; пустой slug → `ValidationError`. `logo_url` отдаётся только для http(s) без учётных данных или абсолютного пути сайта без `..`, иначе `None`; отсутствующий endpoint → `endpoint=None`. `modpacks` содержит сборки сервера в порядке `(name, pk)`; `download_url` только безопасный внешний http(s) без учётных данных, иначе `None`. `mods` содержит назначения `ServerMod` только этого сервера в порядке `(canonical_name, pk)` с именем сборки при наличии. `features` содержит `GameFeature` только этого сервера в порядке `(key, pk)`; пустой кортеж — особенности не заполнены. `media` содержит `MediaAsset` только этого сервера в порядке `(sort_order, pk)`, `links` — `ServerLink` в порядке `(link_type, pk)`; записи с небезопасным URL (учётные данные, не http(s)) не отдаются. `wipes` содержит все `WipeEvent` сервера в порядке `occurred_at desc nulls last, announced_for desc nulls last, pk`; `last_wipe` — последний `occurred` (или `None`), `next_wipe` — ближайший по `announced_for` среди `announced` (или `None`); `unknown` не попадает в last/next и не получает выдуманных дат.
- `get_endpoint(server_id) -> EndpointInfo | NotFound`
- `list_servers(filters: ServerFilters | None, page: int = 1, *, page_size: int = 20) -> Paged[ServerSummary]` — только `visibility=published`, порядок `(name, pk)`. `ServerFilters{edition?, minecraft_version?, loader?, mod?}`: `edition` — `java`/`bedrock`; `minecraft_version` — точное значение без крайних пробелов; `loader` — без учёта регистра по модпакам сервера; `mod` — подстрока нормализованного канонического имени мода среди `ServerMod`. Пустые строки означают отсутствие фильтра; неизвестный `edition`, невалидный фильтр, `page < 1`, `page_size < 1` или `> 100` → `ValidationError`. `Paged{items,page,page_size,total,total_pages,has_previous,has_next}`; страница за пределами данных возвращает пустой `items` и `has_next=false`. Число SQL-запросов не зависит от размера страницы.
- `get_public_version(server_id) -> int` — версия для optimistic locking proposal.
- DTO: `ServerSummary{id,slug,name,edition,minecraft_version,loader,status_display_fields,last_wipe?,website_url?}`; `ServerDetail{id,slug,name,edition,minecraft_version,description,logo_url,endpoint?,modpacks,mods,media,links,features,wipes,last_wipe?,next_wipe?,monitoring?}`; `EndpointInfo{id,server_id,hostname,port,edition,is_primary,last_validated_at?}`; `ModpackInfo{id,name,loader,loader_version?,version?,download_url?}`; `ModInfo{id,canonical_name,mod_version?,modpack_id?,modpack_name?}`; `WipeInfo{id,status,status_label,wipe_type?,occurred_at?,announced_for?,source_ref?,note?}`; `FeatureInfo{id,key,value}`; `MediaInfo{id,media_type,media_type_label,url,attribution?}`; `LinkInfo{id,link_type,link_type_label,url,is_official}`; `MonitoringInfo{status?,series_24h?,series_7d?,series_30d?}`; `StatusInfo{server_id,checked_at,availability,players_online?,players_max?,latency_ms?,error_code?,is_stale?}`; `StatusPoint{checked_at,players_online?,players_max?}`.
- Читатель отдаёт только `visibility=published`; скрытый, архивный и отсутствующий сервер → `NotFound`. `None`/отсутствующее значение означает «неизвестно» (пустая версия Minecraft, нет единственного загрузчика, нет подтверждённого вайпа или официального сайта, статус мониторинга ещё не подключён), а не `""`, `{}`, `[]`, `0` или `False`. `last_validated_at=None` — endpoint ещё не проверялся. `ServerDetail.monitoring` заполняется необязательным read-only адаптером `monitoring_reader(server_id)`; без него равен `None` («нет данных»), для серии `None` — источник недоступен, пустой кортеж — источник доступен, но за окно данных нет; `players_online/players_max/latency_ms=None` — неизвестно, а не ноль. `StatusInfo.is_stale=True` означает, что последний замер старше 15 минут (три пропущенных пятиминутных опроса); устаревший статус показывается с явной пометкой, а не скрывается. Адаптер `apps.catalog.monitoring.get_monitoring_info(server_id, *, now=None)` заполняет `MonitoringInfo` через `monitoring.StatusReader.v1`: серии 24ч (`5m`), 7д (`1h`), 30д (`6h`) с полуинтервалом от `now - окно` до `now`; при отсутствии замеров возвращает `status=None` и пустые кортежи. SVG-график рисует столбцы только для не-None `players_online`, не соединяя и не достраивая пропуски.

### `catalog.ServerEditor.v1` (admin only; `create_server`, `update_server`, `archive_server` реализованы)
- `create_server(actor_admin_id, payload, *, request_id: str | None = None) -> ServerSummary`.
  - Доступ только активному пользователю с ролью `admin` (`catalog.manage`); гость, обычный пользователь, inactive и неизвестный id получают `PermissionDenied` без записи.
  - `payload` — mapping с полями `slug`, `name`, `edition` и необязательными `minecraft_version`, `description`, `logo`, `visibility` (по умолчанию `hidden`). Неизвестные поля, нестроковые значения и невалидные данные отклоняются `ValidationError`; `version` всегда начинается с 1.
  - Сервер и одно событие `audit.AuditRecorder.v1.record_event` (actor — admin, verb `server.created.v1`, target `server`, metadata: slug/name/edition/visibility) создаются в одной транзакции; ошибка аудита откатывает запись. Если `request_id` не передан, генерируется уникальный `catalog.create_server:<uuid>`.
  - Возвращает `ServerSummary` созданной записи (включая скрытую; публичное чтение по-прежнему доступно только для `published`).
- `update_server(actor_admin_id, server_id, expected_version, patch, *, request_id: str | None = None) -> UpdatedServer`.
  - Доступ только активному `admin` (`catalog.manage`), иначе `PermissionDenied` без записи. Невалидные `server_id`/`expected_version`/`patch` отклоняются `ValidationError`; отсутствующий сервер → `NotFound`.
  - `patch` — непустой mapping только из полей `slug`, `name`, `edition`, `minecraft_version`, `description`, `logo`, `visibility`; неизвестные поля, нестроковые или невалидные значения отклоняются до записи.
  - `expected_version` сравнивается с текущей версией в транзакции через условный `UPDATE ... WHERE version=expected_version`; успешное изменение увеличивает `version` на 1. Устаревшая версия или проигранная гонка → исключение `Conflict(expected_version, current_version)` без перезаписи и без события.
  - Успешное изменение пишет одно событие `AuditRecorder.v1.record_event` (actor — admin, verb `server.updated.v1`, target `server`, metadata: `changed_fields`, `slug`, `name`, `edition`, `visibility`, `version`) в той же транзакции; ошибка аудита откатывает изменение. `request_id` по умолчанию `catalog.update_server:<uuid>`.
  - Возвращает `UpdatedServer{server: ServerSummary, version: int}` — сводку с новой версией (включая скрытые/архивные записи; публичное чтение по-прежнему только для `published`).
- `archive_server(actor_admin_id, server_id, expected_version, *, request_id: str | None = None) -> UpdatedServer`.
  - Доступ только активному `admin` (`catalog.manage`), иначе `PermissionDenied` без записи. Невалидные `server_id`/`expected_version` отклоняются `ValidationError`; отсутствующий сервер → `NotFound`.
  - Мягко переводит сервер в `visibility=archived` с тем же optimistic lock: устаревшая версия или проигранная гонка → `Conflict(expected_version, current_version)` без перезаписи и события; успешное изменение увеличивает `version` на 1, запись и все исторические связи сохраняются.
  - Успешная архивация пишет одно событие `AuditRecorder.v1.record_event` (actor — admin, verb `server.archived.v1`, target `server`, metadata: `slug`, `name`, `edition`, `visibility`, `version`) в той же транзакции; ошибка аудита откатывает изменение. `request_id` по умолчанию `catalog.archive_server:<uuid>`.
  - Возвращает `UpdatedServer{server: ServerSummary, version: int}`; публичное чтение архивной записи даёт `NotFound`. Физическое удаление — только с отдельным approval.
- `apply_approved_patch(context, server_id, expected_version, patch, proposal_id) -> UpdatedServer | Conflict` — **context** удостоверяет одобренную модерацию, не произвольный token из HTTP; не реализовано.
- Все операции формируют audit event.

### `monitoring.StatusReader.v1`
- `latest(server_id) -> StatusSnapshot | Unknown`
- `series(server_id, from_utc, to_utc, granularity) -> Points[]`
- Реализовано в `apps.monitoring.reader`: `latest(server_id)` возвращает последний `StatusSnapshot` среди всех endpoint опубликованного сервера (или `None`, если замеров/публикации нет), `checked_at` в UTC. `series(server_id, from_utc, to_utc, granularity)` берёт полуинтервал `[from_utc, to_utc)` с timezone-aware аргументами, поддерживает гранулярность `5m`/`1h`/`6h`; downsampling оставляет последний реальный замер в каждой UTC-корзине и не достраивает пропуски и не заменяет `None` нулём. Пустой результат — `()`, некорректные аргументы — `ValueError`.
- `StatusSnapshot{server_id,checked_at,availability,players_online?,players_max?,latency_ms?,error_code?}`. availability = `online|offline|unknown|error`: `online` только при корректном status-ответе; `offline` при отказе/закрытии соединения; `error` при таймауте, DNS/SRV или некорректном пакете. Для не-`online` счётчики игроков `None` (не ноль); `error_code` — `timeout`, `connection_refused`, `srv_error`, `dns_error`, `malformed_response`, `network_error`. Адаптеры: `monitoring.java.ping_java` (Java TCP status + SRV) и `monitoring.bedrock.ping_bedrock` (Bedrock UDP RakNet unconnected ping/pong).
- `sampler.check_endpoint(endpoint_id, *, now?) -> StatusSnapshot | None`: выбирает адаптер по `Endpoint.edition`, пишет один `StatusSample` на 5-минутное UTC-окно (`window_start` = начало окна); повторный запуск в том же окне возвращает существующий snapshot без сетевого запроса, unique `(endpoint, window_start)` защищает от гонки; удалённый endpoint → `None`; ошибка адаптера сохраняется в `availability=error` и `error_code`, счётчики остаются `None`. Celery task `monitoring.check_endpoint(endpoint_id, now_iso?)` — обёртка над sampler для тестов/расписания. Планировщик `monitoring.scheduler.dispatch_due_endpoints(now?, enqueue?)` и Celery task `monitoring.dispatch_due_endpoints(now_iso?)` раз в 5 минут по beat-расписанию выбирают опубликованные endpoint без sample текущего окна и ставят `monitoring.check_endpoint`; `CheckDispatch(endpoint, window_start)` unique не допускает повторной постановки в том же окне при рестарте/параллельном запуске, при ошибке enqueue отметка удаляется для retry.

### `crawler.CrawlScheduler.v1`
- `crawler.SafeUrl.v1` (`apps.crawler.ssrf`): `parse_url`/`normalize_url` — только `http`/`https`, порты 80/443, без учётных данных/фрагмента, канонический lowercase host и удаление default-порта; литеральные localhost, private/loopback/link-local/multicast/unspecified/reserved IP и нечисловые IP-формы отклоняются `UnsafeUrlError` с `code`. `validate_url(raw, resolver=...)` дополнительно разрешает DNS при каждой проверке, требует чтобы **все** адреса ответа были публичными (`ip.is_global`), и возвращает `ValidatedUrl{url,scheme,host,port,addresses}`; сетевой адаптер обязан подключаться к проверенным `addresses`, а не повторно разрешать имя. `validate_redirect(base, location, resolver=...)` заново валидирует цель `urljoin`, поэтому redirect на private/loopback и DNS rebinding отклоняются. `CrawlSource` (`crawler.0001`) хранит одобренный администратором источник: `server`, нормализованный `url`, `is_approved` (по умолчанию False), `enabled`, `robots_state`, `schedule_slot` 0–287, `next_due_at`, `last_checked_at`, `backoff_until`; модель проверяет только синтаксис URL и не делает DNS-запросов.
- `crawler.queue`: `enqueue_crawl(source_id, now=?, enqueue=?) -> (CrawlRun, created)` ставит в очередь только `enabled` и `is_approved` источник; partial unique `(source)` для активных `queued`/`running` и повторная проверка при гонке исключают дубли. `process_crawl_run(run_id, now=?, runner=?)` атомарно переводит `queued -> running`, исполняет один раз, пишет `succeeded` с `pages_count`/`bytes_count`/`extractor_version` либо `failed` с безопасным `error_code` (`timeout` для `TimeoutError`/`SoftTimeLimitExceeded`, детали исключения не сохраняются); повторный вызов для активного/завершённого запуска исполнитель не вызывает. Celery tasks `crawler.process_crawl_run` (soft/hard timeout из `CRAWLER_TASK_TIMEOUT_SECONDS`/`CRAWLER_TASK_HARD_TIMEOUT_SECONDS`, по умолчанию 120/150 с) и `crawler.enqueue_source`.
- `schedule_due(now_utc, enqueue=?) -> list[CrawlRun]` — распределённый планировщик: назначает стабильные слоты 0–287 с равномерным разбросом по суткам и jitter, ставит в очередь только `enabled`, `is_approved`, не `disallowed` источники с наступившим `next_due_at` вне backoff, переносит `next_due_at` на следующие сутки и идемпотентен за счёт дедупликации очереди; Celery task `crawler.schedule_due`, beat каждые 300с.
- `apps.crawler.manual.request_manual_crawl(actor, source_id, *, now=None, enqueue=None) -> (CrawlRun, created)`: только активный admin (`catalog.manage`), источник должен быть `enabled` и `is_approved`; повторный запрос раньше `CRAWLER_MANUAL_REFRESH_COOLDOWN_SECONDS` (по умолчанию 600 с) от последнего запуска источника поднимает `RateLimited(retry_after_seconds, latest_run)`. HTTP-действие `POST /manage/crawler/sources/<id>/refresh/` (admin-only, 403 для остальных, 429 + `Retry-After` при throttle, 409 для недопустимого источника) перенаправляет на статус задания `GET /manage/crawler/runs/<id>/`; `GET /manage/crawler/sources/<id>/status/` показывает последние задания. T-046 добавит общую admin-навигацию/layout.
- `apps.crawler.fetch.SafeFetcher`: безопасное получение страниц с внедряемым `transport(validated, *, timeout, max_body_bytes, user_agent)` и `resolver`. Перед запросом валидирует URL через `ssrf.validate_url`, подключается только к проверенному `ValidatedUrl.addresses[0]` (с исходным Host/SNI), загружает и кеширует `robots.txt` на origin (выбирает правила конкретного User-agent или `*`, учитывает Allow/Disallow и Crawl-delay; 401/403 запрещают обход, 404/410 разрешают), соблюдает минимальный интервал между запросами, лимит страниц (`max_pages`), общий лимит байт (`max_total_bytes`), лимит размера тела (`max_body_bytes`) и число redirect (`max_redirects`, каждая цель заново проверяется `validate_redirect`). `fetch(url) -> FetchResult{url,status,body,content_type,bytes_count}`; управляемые ошибки `FetchError` с `code` (`robots_disallowed`, `robots_unavailable`, `rate_limited` с `retry_after` из Retry-After, `response_too_large`, `page_quota_exceeded`, `byte_quota_exceeded`, `redirect_limit`, `http_error`, `timeout`, `network_error`, SSRF-коды) и `status`. Счётчики `pages_fetched`/`total_bytes` — журнал расхода квот.
- `request_manual_crawl(actor_admin_id, source_id) -> JobHandle | RateLimited`.
- `get_run(source_id, run_id) -> CrawlRunSummary`.
- Выход discovery: `DiscoveredFact{server_id,field_key,value,source_url,fetched_at,extractor_version,evidence?,confidence?,fingerprint}`.
- `apps.crawler.extract`: `extract_discovered_facts(html, *, server_id, source_url, fetched_at, published_at=?, ...)` возвращает кортеж `DiscoveredFact` без записи в БД и без сетевых запросов. `source_url` и `value`-ссылки нормализуются через SSRF-валидатор; `fetched_at`/`published_at` обязательны timezone-aware, `fetched_at` приводится к UTC. Вайп извлекается только при однозначной дате и статусе: состоявшийся — `field_key="wipe.last"`, анонс — `field_key="wipe.next"`, `value` — ISO-дата; относительные даты («вчера»/«завтра») без `published_at` и неоднозначные формулировки пропускаются. Ссылки — `field_key="source.link"`, `value` — нормализованный URL; опасные схемы/адреса и self-ссылки отбрасываются, дубли удаляются, число ссылок ограничено `max_links`. `fingerprint` — SHA-256 канонического JSON `{server_id,field_key,value,source_url}`; evidence обрезается до 500 символов (для ссылок — 300).
- `apps.crawler.extract` также предоставляет `extract_modpack_facts` (`field_key="modpack.name"` и `"modpack.loader"`), `extract_mod_facts` (`field_key="mods.list"`, значение — нормализованное имя мода: NFKC, casefold, схлопнутые пробелы, известные алиасы `JEI`→`just enough items`, `REI`→`roughly enough items`, `fabric-api`→`fabric api`; версия и описание в скобках/после тире отбрасываются) и `extract_gameplay_facts` (`field_key="gameplay.<нормализованный ключ>"`). Извлечение идёт только из явных разделов с заголовками «Сборка модов»/«Моды сервера»/«Особенности»; новости, планы и негативные формулировки (`предлагается`, `планируется`, `не входит`) фактов не создают. `extract_discovered_facts` объединяет вайпы, сборку, моды, особенности и ссылки с дедупликацией по fingerprint.
- Нельзя публиковать `DiscoveredFact` напрямую.

### `moderation.ProposalService.v1`
- Модели модерации (`apps.moderation`, T-033): `ChangeProposal` фиксирует `server`, `source_run?`, `base_version` (версию `catalog.Server` при подготовке), уникальный `fingerprint` и статус (`pending|accepted|partially_accepted|rejected|conflicted`); допустимые переходы из `pending` в решения/конфликт, из `conflicted` обратно в `pending` или решения, терминальные решения не меняются. `FieldDiff` хранит `field_path`, `change_type` (`add|remove|replace`), nullable `before_value`/`after_value` и `accepted?` в порядке `position` (unique в proposal); для `add` обязателен `after_value`, для `remove` — `before_value`. `ModerationDecision` append-only: `proposal`, `reviewer`, `decision_type` (`accepted|partially_accepted|rejected`), нормализованные уникальные `accepted_paths` (непустые для принятия, пустые для отклонения), `reason`, `resulting_server_version?`. Модели не изменяют каталог; сервис и решения реализуются в T-034/T-035.
- `apps.moderation.diff` (T-034): `compute_field_diffs(before, after, *, field_kinds=None)` возвращает детерминированный кортеж `DiffEntry{field_path, change_type, before_value, after_value}` в порядке `field_path`; `diff_field(field_path, before, after, *, kind=None)` — изменения одного поля (`mods`, `date`, `scalar`). Скаляры сравниваются по JSON-значению; nullable-даты (`date`, timezone-aware `datetime` или ISO-строки с поясом) нормализуются в UTC, `None`/пустая строка означает отсутствие; списки модов (`mods.list`) сравниваются как нормализованные множества без учёта порядка с NFKC/casefold/пробелами, дубли с разными версиями отклоняются, версии учитываются через `replace`; значения модов канонизируются как `{name, version?}`. Модуль не пишет в БД.
- `propose_change(discovered_fact) -> ProposalRef | Duplicate`.
- `list_pending(server_id?, filters) -> Paged[Proposal]`.
- `decide_proposal(admin_actor, proposal_id, expected_server_version, accepted_field_paths[], decision_note?) -> DecisionResult | Conflict`.
- `revert_decision(admin_actor, decision_id, reason) -> NewProposal/ChangeEvent`, не разрушительный rollback audit trail.
- Предложения группируются, имеют typed diffs, источник, статусы `pending|accepted|partially_accepted|rejected|conflicted`.

### `accounts.Identity.v1`
- `get_public_profile(user_id) -> PublicProfile | None`: только `id`, `username`, `date_joined`; отсутствующий или неактивный пользователь → `None`.
- `require_permission(actor, permission) -> bool/PermissionDenied`.
- Права редактирования сервера только `admin`.

### `community.Reviews.v1`
- `add_review(user_id, server_id, rating, text) -> Review`.
- `list_approved_reviews(server_id,page) -> Paged[Review]`.
- `report_content(user_id, object_ref, reason) -> Report`.
- Данные отзывов/комментариев не меняют catalog.

### `knowledge.ArticleReader.v1`
- `get_published(slug) -> Article | NotFound`.
- `search_published(query,page) -> Paged[Article]`.

### `audit.AuditRecorder.v1`
- `record_event(actor_id_or_system, verb, target_type, target_id, request_id, before_hash?, after_hash?, metadata_safe) -> EventId` (реализовано в T-044b).
- `actor_id_or_system`: положительный `int` (user) или строка `system`; `EventId` — `int` первичного ключа `AuditEvent`. Сервис не импортирует бизнес-модели.
- `metadata_safe` — JSON-совместимый mapping; ключи, похожие на пароли/токены/секреты/authorization/cookie/session/credential/csrf, рекурсивно заменяются на `[REDACTED]`; исходный mapping не изменяется; размер ограничен `MAX_METADATA_BYTES` (4096 байт).
- Лог неизменяем на уровне UI и модели (`save`/`delete` существующего события запрещены). Секреты и избыточные персональные данные не писать. Идемпотентность по request/job — отдельная задача T-044b1, пока не реализована.

### `backup.Exporter.v1`
- `request_export(actor_admin_id) -> BackupJobId`.
- `status(actor_admin_id, job_id) -> {state,expires_at?,size_bytes?,error_safe?}`.
- `download(actor_admin_id, job_id) -> streamed_archive` только если ready + authorization.

## События (опционально, внутри монолита)

`server.created.v1`, `server.updated.v1`, `monitoring.snapshot.v1`, `crawler.facts_found.v1`, `moderation.decision.v1`, `backup.ready.v1`. Событие не гарантирует доставку exactly-once — потребители должны быть idempotent. При необходимости применять transactional outbox; не обещать надёжность через «send после commit» без анализа отказов.

## Матрица связей

| Потребитель | Поставщик | Доступ |
|---|---|---|
| monitoring | catalog | endpoint read only |
| crawler | catalog | approved website read only |
| crawler | moderation | proposal create |
| moderation | catalog | approved patch via service |
| community | accounts, catalog | identity, server existence |
| dashboard | все admin-service APIs | orchestration/read; без прямых записей |
| backup | db/media/manifest adapters | read snapshot, создаёт BackupJob |
| все мутирующие модули | audit | append event |

## Правила версионирования

До реализации DTO могут корректироваться с одобрением общего плана. После принятия v1 тестов менять только совместимо: новые optional-поля/методы, не меняющие семантику старых. Отмена/замена требует ADR, v2 и поддерживаемого миграционного окна.
