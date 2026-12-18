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


def escape(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


print(f"::error title=Pytest failed (exit {status})::Pytest exited with status {status}; output follows in annotations")
chunk_size = 3500
chunks = [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)] or [""]
for index, chunk in enumerate(chunks, start=1):
    title = f"Pytest output {index}/{len(chunks)}"
    print(f"::error title={title}::{escape(chunk)}")
PY
fi

exit "$status"
