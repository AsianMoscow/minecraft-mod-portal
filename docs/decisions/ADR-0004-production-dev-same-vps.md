# ADR-0004 — Разработка на production-домене при наличии изолированного dev-окружения

- **Статус:** заменено ADR-0007 от 2026-12-18, затем ADR-0008 от 2026-12-19. Ниже историческое решение.
- **Контекст:** ADR-0002 требует изолировать development и production. Владелец выбрал вести разработку непосредственно на рабочем сайте `portal.example.org`, чтобы сразу видеть изменения.
- **Решение:** production-стек `portal-prod` работает на `https://portal.example.org`; дополнительно поднят изолированный `portal-dev` (`compose.dev.yaml`, собственные сеть, volume, `.env.dev`, порт `localhost:<dev-port>`) для тестов и проверок. Изменения в production вносятся только после коммита, PR, зелёного CI и merge в `develop`; тесты запускаются только в `portal-dev`.
- **Последствия:** dev-стенд не публикуется наружу (loopback); production и dev не разделяют секреты и БД; при росте нагрузки ресурсы VPS (1 CPU, 2 GiB RAM) пересматриваются.
- **Откат:** остановить `portal-dev` (`docker compose -p portal-dev -f compose.dev.yaml down`), не удаляя volume без согласования.
