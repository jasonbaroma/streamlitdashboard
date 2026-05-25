#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

VENV_PY="$PWD/.venv/bin/python"
PYTHON="python3"
if [[ -x "$VENV_PY" ]]; then
  PYTHON="$VENV_PY"
fi
LOG_DIR="$PWD/logs"
mkdir -p "$LOG_DIR"
DASH_LOG="$LOG_DIR/dashboard.log"
"$PYTHON" -m streamlit run app.py --server.port 8600 2>&1 | tee -a "$DASH_LOG"
