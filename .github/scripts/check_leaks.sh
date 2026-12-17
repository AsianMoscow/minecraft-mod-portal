#!/usr/bin/env bash
set -euo pipefail

pattern='sk-([[:alnum:]_-]{20,}|tkn-[[:alnum:]-]{10,})|BEGIN ((OPENSSH|RSA|EC|DSA|ENCRYPTED) )?PRIVATE KEY|gh[pousr]_[[:alnum:]]{30,}|github_pat_[[:alnum:]_]{30,}|(AKIA|ASIA)[0-9A-Z]{16}'

[[ $(git rev-parse --is-shallow-repository) == false ]] || exit 2
scan() {
  local status
  if git grep -aE -l -e "$pattern" "$@" -- .; then
    echo "ERROR: secret-like pattern found" >&2
    exit 1
  else
    status=$?
    [[ $status == 1 ]] || exit 2
  fi
}
scan
scan --cached
git rev-list --all HEAD | while read -r revision; do
  scan "$revision"
done

echo "secret scan: OK"
