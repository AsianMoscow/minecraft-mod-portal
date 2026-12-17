# HANDOFF.md — передача состояния между ИИ-агентами

**Состояние на 2026-12-17:** интервью завершено, подготовлен комплект требований; **код сайта ещё не реализован**.

## Последнее подтверждённое

- Технологии: Django + Django Templates + HTMX + PostgreSQL + Docker Compose.
- Целевое окружение: один Linux VPS (`poland2`, 1 CPU, 1.9 GiB RAM, 15 GB disk, Ubuntu 24.04, Docker 29.1.3), development и production изолированы на нём.
- Git Flow, отдельный коммит после каждого маленького проверенного шага.
- Обязательная декомпозиция, исчерпывающие ТЗ модулей, контрактные/регрессионные проверки.
- Веб-паук суточный (задания распределены), Minecraft мониторинг 5 минут, diff требует одобрения admin.
- Ручное скачивание полного бэкапа по кнопке.
- Владелец 2026-12-17 согласовал через интерактивную форму: разработка ведётся прямо в production на `mmp.big-black.store` (отступление от изоляции dev/prod, зафиксировано), создаётся отдельный nginx-сайт для `mmp.big-black.store` без изменения `govless` и `qi.blackcamel.ru`, добавляется swap 2G.
- SSH: `root@89.125.159.215:22`, домен `mmp.big-black.store` (DNS `A` → 89.125.159.215), ключ `~/.ssh/minecraft_mod_portal` (отпечаток `SHA256:s28ef+MqXkJqXbRx0Hu/S9IvJgZlW5vbafIXjt186dA`), host key сервера `SHA256:dsXzxk3v/K0ZehozU1FheV6bNTI56gdqFOzfS1fmtk8`; вход по паролю сохраняется.
- Глобальные правила OpenCode (`~/.config/opencode/AGENTS.md`): вопросы только через интерактивную форму; одно постоянное SSH-соединение, KeepAlive, без `StrictHostKeyChecking=no`.

## Фактическое техническое состояние

- **Рабочий Git-репозиторий:** создан локально (`C:\Users\ASUS\Projects27\minecraft-mod-portal-agent-kit`), remote `origin` → `https://github.com/AsianMoscow/minecraft-mod-portal.git` (public по решению владельца); ветки `main`, `develop`, `feature/T-001-foundation` запушены. Ruleset `protect-main-develop` активен для `main`/`develop`: запрет deletion/force-push, изменения только через PR (0 обязательных approvals); bypass-акторов нет.
- **Текущая ветка:** `feature/T-001-foundation` (от `develop`, initial docs commit `6f5be6c` в `main`/`develop`).
- **Последний коммит:** см. `git log`; T-001 закоммичен отдельным шагом.
- **VPS (`poland2`, 89.125.159.215, Ubuntu 24.04):** работают существующие сервисы (`govless`, `qi.blackcamel.ru` на nginx 80/8443, telemt, боты); Docker 29.1.3 + `docker compose` 2.40.3; swap 2G; ufw неактивен. `x-ui`/VLESS отключены (`disable --now`, файлы сохранены) по решению владельца — порт 443 свободен.
- **Nginx mmp:** `/etc/nginx/sites-available/mmp.big-black.store` + симлинк, HTTPS Let's Encrypt до 2027-03-17, HTTP 80 → 301, `proxy_pass http://127.0.0.1:8001`, статика `/opt/mmp/staticfiles/`, медиа `/opt/mmp/media/`. Сейчас HTTPS отдаёт 502 (приложение ещё не запущено).
- **SSH:** рабочий доступ — через постоянный туннель на роутере `openwrt-one` (procd-сервис `/etc/init.d/mmp-tunnel`, `/usr/bin/mmp-tunnel.sh`, `BindInterface=est`, `192.168.1.1:2222 → VPS:22`, ключ `/root/.ssh/id_mmp_tunnel`). На Windows `Host mmp-vps` смотрит на `192.168.1.1:2222` с `HostKeyAlias 89.125.159.215`; все команды идут через Git OpenSSH (`C:\Program Files\Git\usr\bin\ssh.exe`). Прямой SSH до VPS периодически не проходит KEXINIT — это норма для данного канала, не отключать проверку ключа.
- **Приложение на VPS:** исходники в `/opt/mmp/app`, `.env` (chmod 600, секреты сгенерированы на VPS, вне Git), `compose.prod.yaml`; стек `portal-prod` запущен: `portal-prod-web-1` (127.0.0.1:8001→8000, healthy), `db`, `redis`, `worker`, `beat` — Up/healthy; пустая БД `mmp` пересоздана по согласованию (volume сохранён), миграции применены с `accounts.0001_initial` (custom `accounts.User`, `AUTH_USER_MODEL=accounts.User`) до `admin.0001_initial`; `collectstatic` → 127 файлов в `/opt/mmp/staticfiles` (владелец UID 10001), media — `/opt/mmp/media`. Образ `mmp-web:0.1.0` (prod) пересобран; `dev`-образ `mmp-web:dev` собран для тестов.
- **Проверенный публичный результат:** `http://mmp.big-black.store` → 301 на HTTPS; `https://mmp.big-black.store/` (главная-заглушка со светлой темой) → 200; `/login/` (CSRF-форма) → 200; `/logout/` только POST; `/health/live` и `/health/ready` → 200 `{"status":"ready","checks":{"database":true,"redis":true}}`; `/django-admin/login/` и статика → 200.
- **Аккаунты:** `accounts.User` с ролью `user`/`admin` (миграция `accounts.0002`), матрица полномочий `apps/accounts/permissions.py` (`catalog.manage`, `moderation.decide`, `backup.export` — admin; `profile.view_self` — user/admin), `PublicProfile`/`get_public_profile`. Суперпользователь/админ в production пока не создан (нет согласованного пароля/процесса).
- **Dev-окружение (`portal-dev`):** `compose.dev.yaml` + `.env.dev` (chmod 600, значения только dev); сервисы `portal-dev-web-1` (127.0.0.1:8002→8000, runserver), `db`, `redis`, `worker`, `beat` — Up/healthy; миграции применены; `curl 127.0.0.1:8002/health/ready` → 200. Отдельные сеть `portal-dev_default` и volume `portal-dev_pgdata`; production не затронут.
- **Контейнеры:** 5 сервисов `portal-prod` + 5 сервисов `portal-dev` + существующий `amnezia-awg2` (не трогали). **Тесты:** локально `pytest` (без DB-тестов) + `ruff` ok; на VPS в dev-образе с тестовой БД (`--network portal-prod_default --env-file .env -e POSTGRES_HOST=db mmp-web:dev pytest`) → 12 passed; проверены сборка образов, `manage.py check`, миграции, health/static через HTTPS.
- **SSH-туннель:** роутерный сервис `mmp-tunnel` использует `BindInterface=est` (интерфейс `poland` периодически недоступен), автопереподключение работает; при обрыве туннеля повторить команду через 15–30 с.

## Следующее действие

1. T-012+: модели каталога (`Server`, `Endpoint`, моды, вайпы) и первая публичная страница каталога.
2. T-015/T-016: `ServerEditor.v1` (admin-only) и `ServerReader.v1`.
3. Настроить CI на GitHub Actions и ввести `docs/DATA_MODEL.md` в соответствие с `accounts.User` и миграциями.

## Блокеры / вопросы к владельцу

- Название бренда, logo и окончательные дизайнерские токены ещё не утверждены.
- Лимиты хранения raw monitoring history и пользовательской информации — определить по объёму/требованиям; не выдумывать.
- VPN-сервис x-ui/VLESS отключён по решению владельца; если понадобится вернуть — `systemctl enable --now x-ui` (порт 443 занят nginx, потребуется освободить).
- В `.env` на VPS `DJANGO_SSL_REDIRECT=0` (редирект делает nginx), `DJANGO_ALLOWED_HOSTS=mmp.big-black.store,127.0.0.1,localhost`; при смене схемы/домена обновить.

## Шаблон следующей записи

```
Дата/агент:
Git branch, HEAD:
Окружение (dev/prod) и фактически проверенный статус:
Выполненные шаги (ID, коммиты):
Тесты (команда → результат):
Миграции/контракты (что изменено):
Известные риски/дефекты:
Следующий маленький шаг:
Нужное согласование владельца:
```
