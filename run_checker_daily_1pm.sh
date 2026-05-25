#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

VENV_PY="$PWD/.venv/bin/python"
PYTHON="python3"
if [[ -x "$VENV_PY" ]]; then
  PYTHON="$VENV_PY"
fi

INPUT="domains.xlsx"
[[ -f "$INPUT" ]] || { echo "ERROR: '$INPUT' not found in $(pwd)"; exit 1; }

while true; do
  now_epoch=$(date +%s)
  target_today=$(date -d "today 13:00" +%s)

  if (( now_epoch >= target_today )); then
    target_epoch=$(date -d "tomorrow 13:00" +%s)
  else
    target_epoch=$target_today
  fi

  echo
  echo "Current time: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "Next run at:  $(date -d "@${target_epoch}" '+%Y-%m-%d %H:%M:%S')"
  echo "Waiting..."

  sleep $(( target_epoch - now_epoch ))

  echo
  echo "Running domain checker now... ($(date '+%Y-%m-%d %H:%M:%S'))"
  "$PYTHON" domain_checker.py "$INPUT"
  echo "Run complete. Looping for next day..."
done
