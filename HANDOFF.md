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

- **Рабочий Git-репозиторий:** создан локально (`C:\Users\ASUS\Projects27\minecraft-mod-portal-agent-kit`), remote не настроен.
- **Текущая ветка:** `feature/T-001-foundation` (от `develop`, initial docs commit `6f5be6c` в `main`/`develop`).
- **Последний коммит:** см. `git log`; T-001 закоммичен отдельным шагом.
- **VPS (`poland2`, 89.125.159.215, Ubuntu 24.04):** работают существующие сервисы (`govless`, `qi.blackcamel.ru` на nginx 80/8443, telemt, боты); Docker 29.1.3 + `docker compose` 2.40.3; swap 2G; ufw неактивен. `x-ui`/VLESS отключены (`disable --now`, файлы сохранены) по решению владельца — порт 443 свободен.
- **Nginx mmp:** `/etc/nginx/sites-available/mmp.big-black.store` + симлинк, HTTPS Let's Encrypt до 2027-03-17, HTTP 80 → 301, `proxy_pass http://127.0.0.1:8001`, статика `/opt/mmp/staticfiles/`, медиа `/opt/mmp/media/`. Сейчас HTTPS отдаёт 502 (приложение ещё не запущено).
- **SSH:** рабочий доступ — через постоянный туннель на роутере `openwrt-one` (procd-сервис `/etc/init.d/mmp-tunnel`, `/usr/bin/mmp-tunnel.sh`, `BindInterface=poland`, `192.168.1.1:2222 → VPS:22`, ключ `/root/.ssh/id_mmp_tunnel`). На Windows `Host mmp-vps` смотрит на `192.168.1.1:2222` с `HostKeyAlias 89.125.159.215`; все команды идут через Git OpenSSH (`C:\Program Files\Git\usr\bin\ssh.exe`). Прямой SSH до VPS периодически не проходит KEXINIT — это норма для данного канала, не отключать проверку ключа.
- **Приложение на VPS:** исходники в `/opt/mmp/app`, образ `mmp-web:0.1.0` (prod) собран и проверен (`uid=10001(app)`, `manage.py check` ok); каталоги `/opt/mmp/staticfiles`, `/opt/mmp/media` созданы.
- **Контейнеры:** не развернуты (нет compose-файла и `.env`). **Миграции:** не выполнялись. **Тесты T-001/T-002:** выполнены локально и на VPS.
- **Открытая задача:** T-003/T-004/T-005 (compose + env), затем T-006/T-007/T-009 и первый запуск приложения на 127.0.0.1:8001.

## Следующее действие

1. T-004/T-005: `compose.prod.yaml` (web, db, redis, worker, beat) и `.env.example`; выложить на VPS, создать `.env`, поднять стек, выполнить миграции, проверить `https://mmp.big-black.store`.
2. T-003: `compose.dev.yaml` для локальной/изолированной разработки (по мере необходимости после запуска prod).
3. T-006: health endpoints `/health/live`, `/health/ready` + структурированные логи.
4. T-007: quality gate (`pytest`, `ruff`, `makemigrations --check`), затем T-009 (custom User) до прикладных моделей.

## Блокеры / вопросы к владельцу

- Название бренда, logo и окончательные дизайнерские токены ещё не утверждены.
- Лимиты хранения raw monitoring history и пользовательской информации — определить по объёму/требованиям; не выдумывать.
- Нужно решить, где размещать git remote (GitHub/GitLab/локальный bare-репозиторий на VPS).
- VPN-сервис x-ui/VLESS отключён по решению владельца; если понадобится вернуть — `systemctl enable --now x-ui` (порт 443 занят nginx, потребуется освободить).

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
