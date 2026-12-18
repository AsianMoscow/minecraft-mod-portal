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

18.12.2026 · LOCAL-05: Playwright 1.66.0 запустил Chromium 160.0.8195.19 на Pi. На странице `set_content` в режиме offline Tab перевёл фокус на кнопку, Enter изменил её текст, при ширине 360 px горизонтальной прокрутки нет. T-054 IN_PROGRESS: реальные страницы портала ещё не проверены в браузере.

На Debian 13 arm64 библиотеки распакованы без root через `apt-get download` и `dpkg-deb -x` в `$HOME/.cache/mmp-local/browser`: `libatk1.0-0t64 libatspi2.0-0t64 libgbm1 libxcomposite1 libxdamage1 libxfixes3 libxi6 libxkbcommon0 libxrandr2 libxrender1`. Для запуска Python с Playwright:

```bash
LD_LIBRARY_PATH="$HOME/.cache/mmp-local/browser/usr/lib/aarch64-linux-gnu" .venv/bin/python -c 'from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width":360,"height":740}, offline=True)
    page.set_content("<button onclick=\"this.textContent=1\">Test</button>")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.tagName") == "BUTTON"
    page.keyboard.press("Enter")
    assert page.locator("button").inner_text() == "1"
    assert page.evaluate("innerWidth===360 && document.documentElement.scrollWidth<=360")
    browser.close()'
```

## Смежный полный прогон

- `bash scripts/check-local.sh apps/catalog apps/knowledge apps/core apps/community` — **431 passed** in 385.62s, `check`/`makemigrations --check`/`Ruff` OK.


## Прогресс Playwright (2026-12-17)

Playwright 1.66.0 и greenlet 3.5.6 установлены в `.venv`; Chromium 1259 (Chrome for Testing 160.0.8195.19) установлен в `/home/agent/.cache/ms-playwright`. Headless-запуск Chromium блокирован отсутствием системных библиотек: `libatk-1.0.so.0`, `libXcomposite.so.1`, `libXdamage.so.1`, `libXfixes.so.3`, `libXrandr.so.2`, `libgbm.so.1`, `libxkbcommon.so.0`, `libatspi.so.0`. Пользователь `agent` (uid 1002) без sudo (`sudo -n` запрещён no_new_privs); `apt-get` и `dpkg-deb` доступны. Следующий вариант — изолированная user-space установка библиотек (`apt-get download` + `dpkg-deb -x` и `LD_LIBRARY_PATH`) либо установка системных пакетов владельцем; после этого — Playwright-проверки T-054.
