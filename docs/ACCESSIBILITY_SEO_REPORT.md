# Accessibility and SEO report (T-054)

Дата: 2026-12-17. Ветка: feature/catalog-foundation. Окружение: Raspberry Pi 4B aarch64, изолированный dev/test (Django test client + PostgreSQL temp cluster).

## Объём проверки

- Контраст светлой темы по CSS-переменным `apps/core/templates/base.html` (WCAG AA: 4.5:1 для обычного текста).
- Доступность структуры публичных шаблонов: skip-link на `#main-content`, `<main id="main-content" tabindex="-1">`, видимый `:focus-visible`, `lang="ru"`, viewport, подписи форм и навигации.
- no-JS/HTMX: форма каталога работает как обычный GET без JavaScript; HTMX-запрос возвращает тот же фрагмент результатов и `Vary: HX-Request`; на странице детали нет hx-атрибутов и скриптов.
- SEO: meta description и canonical на `/catalog/` и `/servers/<slug>/`; `sitemap.xml` содержит только опубликованные серверы и статьи.
- Адаптивность: медиа-запросы 760px/480px переводят сетки, фильтры, карточки и пагинацию в одну колонку; проверено статически по CSS и HTML.

## Контраст (расчёт по WCAG 2.x)

| Пара | Контраст |
| --- | ---: |
| text on surface | 15.74:1 |
| text on surface-muted | 13.99:1 |
| text on page | 14.68:1 |
| text-muted on surface | 6.06:1 |
| text-muted on surface-muted | 5.39:1 |
| text-muted on page | 5.65:1 |
| accent on surface | 6.32:1 |
| accent on surface-muted | 5.61:1 |
| accent on page | 5.89:1 |
| accent-hover on surface-muted | 7.66:1 |
| accent-secondary on surface | 5.47:1 |
| danger on surface | 5.54:1 |
| danger on surface-muted | 4.92:1 |
| warning-text on warning-bg | 6.78:1 |
| white on accent | 6.32:1 |
| white on danger | 5.54:1 |

Все перечисленные пары не ниже 4.5:1.

## Исправления

- Затемнены CSS-переменные `--text-muted`, `--accent`, `--accent-hover`, `--accent-secondary` для устойчивого AA-контраста.
- В публичный `base.html` добавлены skip-link, `id="main-content"` у `<main>` с `tabindex="-1"` и блок meta description.
- В каталог добавлены canonical URL и meta description для списка и карточки сервера.
- Добавлен `ServerSitemap`; в `sitemap.xml` теперь входят опубликованные серверы и опубликованные статьи.

## Автоматические проверки

- `apps/catalog/tests/test_seo_accessibility.py` — 5 passed (структура доступности, canonical/meta, no-JS/HTMX, sitemap, контраст).
- Запуск `bash scripts/check-local.sh apps/catalog/tests/test_seo_accessibility.py` — 5 passed in 5.44s.

## Ограничение и честный статус

В окружении отсутствуют Python Playwright, Node/npx/playwright и браузерные бинарники. Установка Playwright и Chromium является внешней зависимостью и без согласования владельца не выполнялась. Поэтому критерий «Playwright keyboard/mobile» **не проверен** реальным браузером: клавиатурная навигация и 360px-вёрстка подтверждены HTML/CSS-проверками, но не E2E-прогоном. Задача T-054 остаётся BLOCKED до решения владельца: (1) разрешить установку Playwright + Chromium в отдельном окружении и выполнить E2E, либо (2) принять Django HTML/CSS-проверки как достаточную замену и закрыть критерий. Production-деплой не выполнялся.

## Смежный полный прогон

- `bash scripts/check-local.sh apps/catalog apps/knowledge apps/core apps/community` — **431 passed** in 385.62s, `check`/`makemigrations --check`/`Ruff` OK.


## Прогресс Playwright (2026-12-17)

Playwright 1.66.0 и greenlet 3.5.6 установлены в `.venv`; Chromium 1259 (Chrome for Testing 160.0.8195.19) установлен в `/home/agent/.cache/ms-playwright`. Headless-запуск Chromium блокирован отсутствием системных библиотек: `libatk-1.0.so.0`, `libXcomposite.so.1`, `libXdamage.so.1`, `libXfixes.so.3`, `libXrandr.so.2`, `libgbm.so.1`, `libxkbcommon.so.0`, `libatspi.so.0`. Пользователь `agent` (uid 1002) без sudo (`sudo -n` запрещён no_new_privs); `apt-get` и `dpkg-deb` доступны. Следующий вариант — изолированная user-space установка библиотек (`apt-get download` + `dpkg-deb -x` и `LD_LIBRARY_PATH`) либо установка системных пакетов владельцем; после этого — Playwright-проверки T-054.
