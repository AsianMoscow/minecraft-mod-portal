# Модуль `moderation` — Git-подобная проверка изменений от веб-паука

**Статус:** техническое задание v0.1 (проект); реализация: T-033 (модели Proposal/FieldDiff/Decision). AUD-05.2: сравнение полного списка модов с каталогом и фильтрация по URL фактов исходного обхода. Применение связанных полей — AUD-06.
**Дата:** 2026-12-17.  
**Приоритет:** AGENTS.md → ARCHITECTURE.md → CONTRACTS.md → это ТЗ.

## 1. Назначение и бизнес-цель

AUD-05.5: в очереди и деталях показывать страницы исходного обхода по сохранённым фактам. Если фактов нет, текущий адрес указывать как настройку, без утверждения о фактическом URL. Проверка: `test_redirected_crawl_reaches_admin_queue_without_changing_catalog`.

Дать администратору прозрачное сравнение «было → стало» и управление публикацией каждого факта, найденного веб-пауком.

## 2. Границы

**Включено:** ChangeProposal, field-level diff old/new, add/remove mods, очередь, фильтры, автор/источник/время, принять/отклонить/частично принять, conflict resolution, история решений и корректирующий rollback.

**Не входит:** Непроверенная автоматическая публикация веб-паука; возможность обычного пользователя одобрять изменения; тихая перезапись ручных правок.

## 3. Акторы и права доступа

Только admin просматривает административную очередь и принимает решения. Worker создаёт proposals в контексте verified crawler; user/visitor не имеет доступа к queue или raw excerpts.

## 4. Пользовательские и административные сценарии

Паук находит список модов → создаёт proposal → UI показывает +Mekanism / −Thermal Expansion (пример) → админ выбирает только моды, а дату вайпа отвергает → service обновляет approved поля при ожидаемой версии и пишет audit. Если другой админ успел изменить карточку, показывается конфликт, не overwrite.

## 5. Модель данных, миграции и индексы

`ChangeProposal(server_id,source_run_id,base_version,status,created_at,reviewed_by?)`, `FieldDiff(proposal,field_path,old_value_json,new_value_json,accepted?)`, `ModerationDecision(proposal,reviewer,accepted_paths,reason,at)`. История append-like, применённое изменение связывается с версией сервера.

**Миграции:** выполнять в отдельном атомарном шаге; индексировать реальные запросы, `makemigrations --check --dry-run` и `migrate` в dev. Для удаления/пересоздания данных готовить план отката, не накатывать миграцию в production без approval.

## 6. Публичный контракт и версия

`ProposalService.v1.propose_change(fact)`, `list_pending`, `decide_proposal(admin,proposal_id,expected_version,accepted_paths[],note?)`, `revert_decision(admin,id,reason)`. Применение только через `catalog.ServerEditor.apply_approved_patch` с системным подтверждённым контекстом, а не HTTP payload «is_admin» от клиента.

AUD-05.1: `ProposalService.list_pending` возвращает страницы ожидающих и конфликтных предложений (20 по умолчанию, до 100) после фильтрации по серверу, полю и URL. Модульная функция остаётся селектором QuerySet. Контракт проверяет `apps/moderation/tests/test_propose.py`.

AUD-05.3: из `mods.list` с `mentions_only=True` принимаются в очередь только добавления новых имён. Отсутствие названия или версии на странице не означает удаления или замены.

AUD-05.4: уникальность по отпечатку факта и версии каталога обеспечивается при вставке. Только создатель пишет diff в той же транзакции. Проверка: два конкурентных подключения PostgreSQL и повтор на следующей версии в `tests/test_propose.py`.

**Совместимость:** v1, типизированные DTO, явные ошибки и nullable semantics по `docs/CONTRACTS.md`. Совместимые поля добавляются с тестами; breaking changes — отдельно согласовать с ADR, миграциями и fallback.

## 7. Зависимости и границы владения

Получает DiscoveredFact от `crawler`, читает ServerReader, пишет catalog через узкий server editor, пишет `audit`; `dashboard` рисует UI, используя moderation-service без прямого update query.

**Запрет скрытых зависимостей:** другие приложения читают/пишут только через документированные interfaces и не модифицируют приватные модели модуля напрямую; shared core не содержит бизнес-логики.

## 8. Бизнес-правила, качество, безопасность и UX

Snapshot `base_version` + optimistic lock. Поля mod lists сравнивать как нормализованные множества, но учитывать версии модов; даты/таймзоны нормализовать. Не смешивать accepted/rejected in full. Частичное принятие обновляет **только** перечисленные поля. Поддержать ручную блокировку предложения отдельных curated полей, дедуп повторных источников.

Все пользовательские формы валидируются backend; HTML/HTMX формы защищены CSRF, роли проверяются сервером. Отсутствие сведений не заменяется выдумкой. Соблюдать светлый информативный `DESIGN.md` там, где есть UI.

## 9. Ошибки и крайние случаи

Stale proposal → Conflict и повторный diff; источник удалён/недоступен → показать provenance как историческую ссылку, не выдумывать; invalid field path → ValidationError; отсутствие полномочий → 403; два параллельных решения → ровно одно применение.

На ошибках возвращать понятные типизированные результаты, не подавлять исключения и не оставлять частично подтверждённые операции. Для операций на нескольких объектах документировать частичный результат и retry.

## 10. Наблюдаемость, аудит и сопровождение

Количество pending, среднее время рассмотрения, conflicts, accepted/rejected/partial decisions, audit actor/timestamp/field hashes; секреты не сохранять.

## 11. План тестирования

Typed diff scalar/sets/modversions, same fingerprint dedup, idempotency, admin permission, partial accept, reject, concurrent update conflict, rollback proposal, audit, HTMX CSRF и UI E2E.

**Quality gate:** unit + integration при наличии IO, security для внешнего ввода, contract для публичных DTO, regression на потребителей. Не утверждать, что тесты пройдены, если они не запускались.

## 12. Критерии приёмки модуля

Админ видит old/new/source/time, может выборочно принять/отклонить и знает результат; ни один pending fact не опубликован; правка admin защищена от stale update; история доступна и откат — контролируемое действие.

Дополнительно: нет нарушения контрактов, `TASKS.md` и `HANDOFF.md` актуальны, `CHANGELOG.md` содержит значимое изменение, каждый завершённый шаг закоммичен отдельно. Production включается только после отдельного согласования.

## 13. Пошаговый план реализации (обязательная декомпозиция)

Каждый пункт ниже — **не больше одного малого проверяемого Git-коммита**. При увеличении объёма — **дробить дальше** в TASKS.md. Статус всех пунктов: `TODO`; проверка ещё не проводилась.

**MODERATION-01 — Создать Proposal/FieldDiff/Decision модели.**  
Ожидаемый результат: Миграция и статусы.  
Критерий/проверка: Model tests unique fingerprint/status transitions.  
Зависимости: предыдущие шаги этой цепочки и интерфейсы из раздела 7. Риск/откат: проверить отдельно перед изменением данных. **Статус: DONE (T-033).**

**MODERATION-02 — Реализовать typed diff scalar/list.**  
Ожидаемый результат: Diff old/new по полям и списку модов.  
Критерий/проверка: Unit normalize/order/add/remove tests.  
Зависимости: предыдущие шаги этой цепочки и интерфейсы из раздела 7. Риск/откат: проверить отдельно перед изменением данных. **Статус: DONE (T-034).**

**MODERATION-03 — Реализовать propose_change и дедуп.**  
Ожидаемый результат: Отдельная очередь, не пишет catalog.  
Критерий/проверка: Integration pending vs published values unchanged.  
Зависимости: предыдущие шаги этой цепочки и интерфейсы из раздела 7. Риск/откат: проверить отдельно перед изменением данных. **Статус: TODO.**

**MODERATION-04 — Реализовать accept/reject/partial accept.**  
Ожидаемый результат: Admin-only service + optimistic lock.  
Критерий/проверка: Integration patch only accepted paths.  
Зависимости: предыдущие шаги этой цепочки и интерфейсы из раздела 7. Риск/откат: проверить отдельно перед изменением данных. **Статус: DONE (T-035).**

**MODERATION-05 — Добавить conflicts и поле ручной блокировки.**  
Ожидаемый результат: Сохраняются manual edits.  
Критерий/проверка: Parallel edit test 409 no overwrite.  
Зависимости: предыдущие шаги этой цепочки и интерфейсы из раздела 7. Риск/откат: проверить отдельно перед изменением данных. **Статус: DONE (T-036).**

**MODERATION-06 — Добавить историю решений и rollback proposal.**  
Ожидаемый результат: Связанные audit events.  
Критерий/проверка: Tests reject/rollback cannot erase history.  
Зависимости: предыдущие шаги этой цепочки и интерфейсы из раздела 7. Риск/откат: проверить отдельно перед изменением данных. **Статус: DONE (T-036).**

**MODERATION-07 — Сделать собственную страницу Git Diff.**  
Ожидаемый результат: HTML/HTMX queue and compare panel.  
Критерий/проверка: E2E accept/reject/partial + CSRF.  
Зависимости: предыдущие шаги этой цепочки и интерфейсы из раздела 7. Риск/откат: проверить отдельно перед изменением данных. **Статус: DONE (T-037).**


## 14. Открытые вопросы и контрольные точки

Правила объединения нескольких источников с разной достоверностью и политика expiration proposal — начально явные, без автоapproval, согласовать после реального корпуса сайтов.

Общий план перед реализацией модуля согласовать с владельцем. Если требуется нарушить интерфейс другого модуля, удалить данные или изменить production — согласовать отдельно и записать ADR/план отката.

## 15. История изменений ТЗ

- 2026-12-17 — первоначальная редакция по интервью; код и тесты не созданы.

## 16. Таксономия связанных полей (AUD-06)

Назначение: определить, как каждый `field_key`, извлекаемый веб-пауком, применяется к моделям каталога при решении администратора и как откатывается. Применение выполняется только через `catalog.ServerEditor.v1` (не прямыми записями в чужие модели).

### 16.1 Скалярные поля сервера

`slug`, `name`, `edition`, `minecraft_version`, `description`, `logo`, `visibility` — `PATCHABLE_SERVER_FIELDS`. Применяются через `apply_approved_patch` (`Server`). `add`/`replace` → setattr; `remove` → пустая строка. Уже реализовано.

### 16.2 `mods.list` (kind=mods) → `ServerMod` + `Mod`

- `add` → `Mod.objects.get_or_create(canonical_name)` + `ServerMod.objects.update_or_create(server, mod, mod_version=version)`.
- `replace` → обновить `ServerMod.mod_version` на новую версию.
- `remove` → удалить `ServerMod` (мод по canonical_name; сам `Mod` остаётся; если связи нет — нечего удалять).
- Значения FieldDiff: `before_value`/`after_value` = `{"name": ..., "version": ...}`.
- **Статус: DONE (AUD-06.3)** — `apply_approved_patch` применяет операции по `mods.list`, `_build_patch` формирует их по `FieldDiff`, `revert_decision` обращает каждую операцию. Проверено `apps/moderation apps/catalog` — 367 passed.

### 16.3 `wipe.last` / `wipe.next` (kind=date) → `WipeEvent`

- `wipe.last` → `WipeEvent(status=OCCURRED, occurred_at)`. Цель — последний OCCURRED-вайп (max `occurred_at`, затем max pk) или новый.
- `wipe.next` → `WipeEvent(status=ANNOUNCED, announced_for)`. Цель — ближайший ANNOUNCED-вайп (min `announced_for`, затем min pk) или новый.
- `add` → создать событие; `replace` → обновить дату; `remove` → удалить событие.
- **Статус: DONE (AUD-06.4)** — `_server_current_value` читает дату через `catalog.reader.get_server_last_wipe_date`/`get_server_next_wipe_date` (гранулярность дня), `apply_approved_patch` применяет add/replace/remove по `WipeEvent` (UTC-aware datetime), `revert_decision` обращает операции. Проверено `apps/moderation apps/catalog` — 374 passed.

### 16.4 `gameplay.<key>` (kind=scalar) → `GameFeature`

- `add` → создать `GameFeature(server, key, value)` (или обновить значение при гонке).
- `replace` → обновить `value`.
- `remove` → удалить `GameFeature(server, key)`.
- Ключ нормализуется `normalize_feature_key`; хранится как `gameplay.<key>` в FieldDiff.field_path.
- **Статус: DONE (AUD-06.5)** — `_server_current_value` читает значение через `catalog.reader.get_server_feature_value(server_id, key)`, `apply_approved_patch` применяет add/replace/remove по `GameFeature`, `revert_decision` обращает операции. Проверено `apps/moderation apps/catalog` — 380 passed.

### 16.5 Отложенные пути (BLOCKED, требуют решения владельца)

- **`modpack.name` / `modpack.loader`** — неоднозначная семантика: сервер может иметь несколько `Modpack`, и модель требует непустой `loader`, поэтому единичный факт `modpack.name` не может создать сборку без кросс-полевого объединения с `modpack.loader`. Требуется решение о «primary modpack» и правилах создания.
- **`source.link`** — веб-паук извлекает все http(s)-ссылки страницы без классификации `link_type` (`website/discord/telegram/vk`) и признака `is_official`. Применение шумного потока ссылок к `ServerLink` без классификации опасно. Требуется решение о классификации/фильтрации.

### 16.6 Сквозные требования AUD-06.6–06.9

- Частичное принятие: применяются только пути из `accepted_paths`, каждый тип обрабатывается независимо. **Статус: DONE (AUD-06.6)** — покрыто тестами `test_decide_partial.py` (подмножество одобренных путей применяет только выбранные типы, остальные не трогаются). Проверено `apps/moderation apps/catalog` — 386 passed.
- Ручные блокировки `ManualFieldLock` распространяются на связанные пути (`mods.list`, `wipe.last`, `wipe.next`, `gameplay.<key>`) — AUD-06.7. **Статус: DONE (AUD-06.7)** — `_normalize_lock_path` допускает связанные пути (gameplay-ключ нормализуется `normalize_feature_key` и приводится к нижнему регистру), `decide_proposal` поднимает `FieldLocked` при блокировке связанного пути, `lock_field`/`unlock_field` работают для связанных полей. Тесты `test_lock_related.py` (6 тестов), `test_lock_and_rollback.py` обновлён. Проверено focused 24 passed, `apps/moderation apps/catalog` — 392 passed in 246.82s.
- Откат `revert_decision` обращает каждый тип (add↔remove, replace↔replace со старым значением). **Статус: DONE (AUD-06.8)** — покрыто revert-тестами `test_decide_mods.py` (add/remove/replace, 4 теста), `test_decide_wipes.py` (wipe.last/wipe.next add/replace/remove, 7 тестов) и `test_decide_gameplay.py` (add/replace/remove, 3 теста); focused-прогон этих файлов вместе с `test_batch.py` — 26 passed.
- Массовые `dashboard.BatchService` используют те же проверки применимости путей, что и `decide_proposal`. **Статус: DONE (AUD-06.9)** — `batch_proposals` выполняет dry-run/подтверждение, вызывает `decide_proposal` для каждого предложения (единые проверки, включая связанные пути и частичное принятие), не публикует visibility массово и пишет аудит; `test_batch.py` — 6 тестов (dry-run, частичный сбой, reject, visibility/locks, права, UI).
