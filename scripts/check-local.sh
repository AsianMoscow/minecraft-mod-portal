#!/usr/bin/env bash
set -euo pipefail

# Изолированная проверка на рабочей станции/ Raspberry Pi без Docker и root:
# временный PostgreSQL (pg_virtualenv) и временный Redis, без production env.
cd "$(dirname "$0")/.."

python_bin="${PYTHON_BIN:-.venv/bin/python}"
if [[ ! -x "$python_bin" ]]; then
  echo "Не найден Python venv: $python_bin (задайте PYTHON_BIN)" >&2
  exit 2
fi
python_bin="$(cd "$(dirname "$python_bin")" && pwd)/$(basename "$python_bin")"

if ! command -v pg_virtualenv >/dev/null 2>&1; then
  echo "Не найден pg_virtualenv (пакет postgresql-common)" >&2
  exit 2
fi
if ! command -v redis-server >/dev/null 2>&1; then
  echo "Не найден redis-server" >&2
  exit 2
fi

# Не наследовать production/dev-секреты и адреса.
unset DJANGO_SECRET_KEY DJANGO_DEBUG DJANGO_ALLOWED_HOSTS DJANGO_CSRF_TRUSTED_ORIGINS
unset POSTGRES_DB POSTGRES_USER POSTGRES_PASSWORD POSTGRES_HOST POSTGRES_PORT
unset REDIS_URL DATABASE_URL
for variable in "${!PG@}"; do
  unset "$variable"
done
unset CELERY_BROKER_READ_URL CELERY_BROKER_WRITE_URL
unset CELERY_BROKER_URL CELERY_RESULT_BACKEND CELERY_TASK_ALWAYS_EAGER
unset MEDIA_ROOT BACKUP_STORAGE_ROOT

tmpdir="$(mktemp -d "${TMPDIR:-/tmp}/mmp-local-check.XXXXXX")"
redis_pid=""
cleanup() {
  if [[ -n "$redis_pid" ]]; then
    kill "$redis_pid" 2>/dev/null || true
    wait "$redis_pid" 2>/dev/null || true
  fi
  rm -rf "$tmpdir"
}
trap cleanup EXIT INT TERM

redis-server \
  --port 0 \
  --unixsocket "$tmpdir/redis.sock" \
  --unixsocketperm 700 \
  --save '' \
  --appendonly no \
  --daemonize no \
  --dir "$tmpdir" \
  >"$tmpdir/redis.log" 2>&1 &
redis_pid=$!

for _ in $(seq 1 50); do
  [[ -S "$tmpdir/redis.sock" ]] && break
  sleep 0.1
done
if [[ ! -S "$tmpdir/redis.sock" ]]; then
  echo "Временный Redis не запустился" >&2
  sed -n '1,40p' "$tmpdir/redis.log" >&2 || true
  exit 2
fi

export REDIS_URL="unix://$tmpdir/redis.sock"
export CELERY_BROKER_URL="redis+socket://$tmpdir/redis.sock?virtual_host=1"
export CELERY_RESULT_BACKEND="redis+socket://$tmpdir/redis.sock?virtual_host=2"
export CELERY_TASK_ALWAYS_EAGER=1
export MEDIA_ROOT="$tmpdir/media"
export MMP_LOCAL_TEST_ROOT="$tmpdir"
export BACKUP_STORAGE_ROOT="$tmpdir/backups"
mkdir -p "$MEDIA_ROOT" "$BACKUP_STORAGE_ROOT"

pg_virtualenv bash -c '
  set -euo pipefail
  export POSTGRES_DB="$PGDATABASE"
  export POSTGRES_USER="$PGUSER"
  export POSTGRES_PASSWORD="$PGPASSWORD"
  export POSTGRES_HOST="$PGHOST"
  export POSTGRES_PORT="$PGPORT"

  "$1" manage.py check
  "$1" manage.py makemigrations --check --dry-run --no-input
  "$1" -m pytest "${@:2}"
' bash "$python_bin" "$@"

"$python_bin" -m ruff check --no-cache .
