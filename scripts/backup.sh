#!/usr/bin/env bash
set -euo pipefail
umask 077
root=$(realpath "$(dirname "$0")/..")
dir=$(realpath -e "${1:?backup directory required}")
shift
[[ $dir != "$root" && $dir != "$root/"* && -d $dir && -O $dir ]]
[[ $(stat -c %a "$dir") == 700 ]]
tmp=$(mktemp "$dir/.dump.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
docker compose "$@" exec -T db sh -ec \
  'exec pg_dump --no-owner --no-acl -U "$POSTGRES_USER" "$POSTGRES_DB"' </dev/null |
  gzip > "$tmp"
gzip -t "$tmp"
mv -T "$tmp" "$dir/backup.sql.gz"
