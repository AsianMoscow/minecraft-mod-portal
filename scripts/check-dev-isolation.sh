#!/usr/bin/env bash
set -euo pipefail

# Проверка изоляции запущенного dev-стенда portal-dev от production.
# Секреты и значения переменных окружения не выводятся.
cd "$(dirname "$0")/.."

compose=(docker compose --env-file .env.dev -f compose.dev.yaml)

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

[[ -f .env.dev ]] || fail "не найден .env.dev"
[[ "$(stat -c '%a' .env.dev)" == "600" ]] || fail ".env.dev должен иметь права 600"
"${compose[@]}" config -q

python3 - <<'PY'
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

PROJECT = "portal-dev"
NETWORK = "portal-dev_default"
SERVICES = {"db", "redis", "web", "worker", "beat"}
APP_SERVICES = {"web", "worker", "beat"}


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def docker(*args: str) -> str:
    result = subprocess.run(
        ["docker", *args],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        fail(f"команда docker {' '.join(args[:2])} завершилась с ошибкой")
    return result.stdout


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip()
    return values


if Path(".env").exists():
    fail("в dev-репозитории не должно быть production-файла .env")

dev_env = parse_env_file(Path(".env.dev"))
expected_env = {
    "DJANGO_DEBUG": "1",
    "DJANGO_ALLOWED_HOSTS": "localhost,127.0.0.1",
    "DJANGO_SECURE_COOKIES": "0",
    "DJANGO_SSL_REDIRECT": "0",
    "DJANGO_HSTS_SECONDS": "0",
    "POSTGRES_DB": "mmp_dev",
    "POSTGRES_USER": "mmp_dev",
    "POSTGRES_HOST": "db",
    "POSTGRES_PORT": "5432",
    "REDIS_URL": "redis://redis:6379/0",
    "CELERY_BROKER_URL": "redis://redis:6379/1",
    "CELERY_RESULT_BACKEND": "redis://redis:6379/2",
    "WEB_PORT": "8002",
}
for key, expected in expected_env.items():
    if dev_env.get(key) != expected:
        fail(f".env.dev: параметр {key} не соответствует изолированному dev-окружению")
for key in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD"):
    if not dev_env.get(key):
        fail(f".env.dev: не задан {key}")

if docker("ps", "-aq", "--filter", "label=com.docker.compose.project=portal-prod").strip():
    fail("на dev-хосте найдены контейнеры portal-prod")
for name in docker("network", "ls", "--format", "{{.Name}}").splitlines():
    if name == "portal-prod" or name.startswith("portal-prod_"):
        fail("на dev-хосте найдена сеть portal-prod")
for name in docker("volume", "ls", "--format", "{{.Name}}").splitlines():
    if name == "portal-prod" or name.startswith("portal-prod_"):
        fail("на dev-хосте найден volume portal-prod")

container_ids = docker(
    "ps", "-aq", "--no-trunc", "--filter", f"label=com.docker.compose.project={PROJECT}"
).split()
if len(container_ids) != len(SERVICES):
    fail(f"ожидалось контейнеров portal-dev: {len(SERVICES)}")

containers: dict[str, dict] = {}
for container_id in container_ids:
    inspected = json.loads(docker("inspect", container_id))[0]
    service = inspected.get("Config", {}).get("Labels", {}).get(
        "com.docker.compose.service"
    )
    if service not in SERVICES:
        fail("неизвестный сервис в проекте portal-dev")
    containers[service] = inspected

if set(containers) != SERVICES:
    fail("состав сервисов portal-dev не совпадает с ожидаемым")

for service, inspected in containers.items():
    if not inspected.get("State", {}).get("Running"):
        fail(f"сервис {service} не запущен")
    health = inspected.get("State", {}).get("Health", {}).get("Status")
    if health != "healthy":
        fail(f"сервис {service} не healthy")

networks = json.loads(docker("network", "inspect", NETWORK))[0]
expected_ids = set(container_ids)
actual_ids = set(networks.get("Containers", {}))
if actual_ids != expected_ids:
    fail(f"сеть {NETWORK} содержит посторонние контейнеры")
for container_id in actual_ids:
    labels = json.loads(docker("inspect", container_id))[0]["Config"]["Labels"]
    if labels.get("com.docker.compose.project") != PROJECT:
        fail("в сети portal-dev найден контейнер другого проекта")
for service, inspected in containers.items():
    attached = set(inspected.get("NetworkSettings", {}).get("Networks", {}))
    if attached != {NETWORK}:
        fail(f"сервис {service} подключён не только к {NETWORK}")

published = {}
for service, inspected in containers.items():
    bindings = []
    for port, mapping in (
        inspected.get("NetworkSettings", {}).get("Ports", {}) or {}
    ).items():
        for item in mapping or []:
            bindings.append((port, item))
    if bindings:
        published[service] = bindings
if published != {
    "web": [("8000/tcp", {"HostIp": "127.0.0.1", "HostPort": "8002"})]
}:
    fail("нарушена публикация портов: разрешён только 127.0.0.1:8002 -> web:8000")

ss = subprocess.run(["ss", "-ltn"], text=True, capture_output=True)
if ss.returncode == 0:
    for line in ss.stdout.splitlines():
        if ":8002" in line and "127.0.0.1:8002" not in line:
            fail("порт 8002 слушается не только на loopback")

named_volumes = set()
for service, inspected in containers.items():
    if any(mount.get("Type") == "bind" for mount in inspected.get("Mounts", [])):
        fail(f"сервис {service} использует bind-mount с хоста")
    for mount in inspected.get("Mounts", []):
        if mount.get("Type") != "volume":
            continue
        name = mount.get("Name", "")
        if name.startswith("portal-prod") or name == "portal-prod":
            fail(f"сервис {service} использует production volume")
        if name.startswith(f"{PROJECT}_"):
            named_volumes.add(name)
        elif not re.fullmatch(r"[0-9a-f]{64}", name):
            fail(f"сервис {service} использует посторонний volume")
if named_volumes != {
    f"{PROJECT}_pgdata",
    f"{PROJECT}_media",
    f"{PROJECT}_backup_storage",
}:
    fail("набор именованных volume portal-dev не соответствует ожидаемому")

for service in APP_SERVICES:
    inspected = containers[service]
    if inspected.get("Config", {}).get("User") != "app":
        fail(f"сервис {service} запущен не под пользователем app")
    uid = docker("exec", inspected["Id"], "id", "-u").strip()
    if uid != "10001":
        fail(f"сервис {service} запущен не под uid 10001")

for service in SERVICES:
    env_entries = containers[service].get("Config", {}).get("Env", [])
    values = dict(item.split("=", 1) for item in env_entries if "=" in item)
    for key in ("POSTGRES_DB", "POSTGRES_USER"):
        if key in values and values[key] != "mmp_dev":
            fail(f"сервис {service}: {key} не dev-значение")
    for key in ("POSTGRES_HOST", "POSTGRES_PORT"):
        if key in values and values[key] != expected_env[key]:
            fail(f"сервис {service}: {key} не dev-значение")
    for key in ("DJANGO_DEBUG", "DJANGO_ALLOWED_HOSTS", "REDIS_URL", "CELERY_BROKER_URL",
                "CELERY_RESULT_BACKEND"):
        if key in values and values[key] != expected_env[key]:
            fail(f"сервис {service}: {key} не dev-значение")
    for key in ("DJANGO_SECURE_COOKIES", "DJANGO_SSL_REDIRECT", "DJANGO_HSTS_SECONDS"):
        if key in values and values[key] != expected_env[key]:
            fail(f"сервис {service}: {key} не dev-значение")

identity = docker(
    "exec", containers["db"]["Id"], "psql", "-U", "mmp_dev", "-d", "mmp_dev",
    "-Atc", "select current_database(), current_user",
).strip()
if identity != "mmp_dev|mmp_dev":
    fail("dev-БД отвечает не от имени mmp_dev/mmp_dev")

for path, expected_status in (("/health/live", "ok"), ("/health/ready", "ready")):
    with urllib.request.urlopen(f"http://127.0.0.1:8002{path}", timeout=5) as response:
        payload = json.load(response)
    if payload.get("status") != expected_status:
        fail(f"health {path} вернул неожиданный статус")
    if path == "/health/ready":
        checks = payload.get("checks", {})
        if not checks.get("database") or not checks.get("redis"):
            fail("health ready: DB или Redis недоступны")

print("OK: .env.dev == 600 и только dev-настройки")
print("OK: на хосте нет контейнеров, сетей и volume portal-prod")
print("OK: 5 сервисов portal-dev healthy, сеть portal-dev_default изолирована")
print("OK: опубликован только 127.0.0.1:8002 -> web:8000")
print("OK: bind-mount отсутствует, используются только volume portal-dev")
print("OK: web/worker/beat работают как app uid 10001")
print("OK: окружение контейнеров и БД соответствует dev-контуру")
print("OK: health live/ready")
print("dev isolation: OK")
PY
