#!/usr/bin/env bash
set -euo pipefail

pattern='sk-tkn-[A-Za-z0-9-]{10,}|BEGIN (OPENSSH|RSA|EC|DSA) PRIVATE KEY|gh[pousr]_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}'

if git grep -nIE "${pattern}" -- . ':!*.md' ':!.github/scripts/check_secrets.sh'; then
  echo "ERROR: secret-like pattern found in tracked files" >&2
  exit 1
fi

echo "secret scan: OK"
