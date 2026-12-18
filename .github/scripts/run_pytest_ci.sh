#!/usr/bin/env bash
set -uo pipefail

log_file=$(mktemp)
trap 'rm -f "$log_file"' EXIT

pytest "$@" 2>&1 | tee "$log_file"
status=${PIPESTATUS[0]}

if [[ $status -ne 0 ]]; then
  python3 - "$log_file" "$status" <<'PY'
import sys
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
status = sys.argv[2]
limit = 60000
if len(text) > limit:
    text = "...(truncated)...\n" + text[-limit:]


def escape(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


print(f"::error title=Pytest failed (exit {status})::Pytest exited with status {status}; output follows in annotation")
print(f"::error title=Pytest output::{escape(text)}")
PY
fi

exit "$status"
