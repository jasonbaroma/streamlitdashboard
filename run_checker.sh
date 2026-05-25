#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

VENV_PY="$PWD/.venv/bin/python"
PYTHON="python3"
if [[ -x "$VENV_PY" ]]; then
  PYTHON="$VENV_PY"
fi

INPUT="domains.xlsx"
LOG_DIR="$PWD/logs"
mkdir -p "$LOG_DIR"
CHECKER_LOG="$LOG_DIR/checker.log"
if [[ ! -f "$INPUT" ]]; then
  echo "ERROR: '$INPUT' not found in: $(pwd)"
  echo "Put your domains.xlsx in this same folder and try again."
  exit 1
fi

"$PYTHON" domain_checker.py "$INPUT" | tee -a "$CHECKER_LOG"

echo
echo "Done. Check the Output folder for the latest DomainCheck_YYYYMMDD_HHMMSS results."
