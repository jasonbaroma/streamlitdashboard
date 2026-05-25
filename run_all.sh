#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

VENV_PY="$PWD/.venv/bin/python"
PYTHON="python3"
if [[ -x "$VENV_PY" ]]; then
  PYTHON="$VENV_PY"
fi

INPUT="domains.xlsx"
PORT="8600"
TARGET_HOUR_UTC="23:00"
LOG_DIR="$PWD/logs"
mkdir -p "$LOG_DIR"
SCHED_LOG="$LOG_DIR/scheduler.log"
DASH_LOG="$LOG_DIR/dashboard.log"
CHECKER_LOG="$LOG_DIR/checker.log"
AE_SYNC_LOG="$LOG_DIR/ae-sync.log"
export STREAMLIT_BROWSER_GATHER_USAGE_STATS="false"
export STREAMLIT_SERVER_HEADLESS="true"
DASH_PID=""

# Persist scheduler output while keeping terminal visible
exec > >(tee -a "$SCHED_LOG") 2>&1

cleanup() {
  echo
  echo "Stopping..."
  if [[ -n "${DASH_PID}" ]] && kill -0 "$DASH_PID" 2>/dev/null; then
    kill "$DASH_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

"$PYTHON" -m streamlit run app.py --server.port "$PORT" >>"$DASH_LOG" 2>&1 &
DASH_PID=$!
echo "Dashboard started on http://localhost:${PORT} (PID: $DASH_PID)"

auto_open_browser() {
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "http://localhost:${PORT}" >/dev/null 2>&1 || true
  fi
}

sleep 2
auto_open_browser

if [[ ! -f "$INPUT" ]]; then
  echo "ERROR: '$INPUT' not found in: $(pwd)"
  echo "Put your domains.xlsx in this same folder and try again."
  exit 1
fi

while true; do
  now_epoch=$(date +%s)
  target_today=$(date -d "today ${TARGET_HOUR_UTC}" +%s)

  if (( now_epoch >= target_today )); then
    target_epoch=$(date -d "tomorrow ${TARGET_HOUR_UTC}" +%s)
  else
    target_epoch=$target_today
  fi

  target_str=$(date -d "@${target_epoch}" '+%Y-%m-%d %H:%M:%S')

  echo
  echo "Current time: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "Next run at:  ${target_str}"
  echo "Countdown:"

  while true; do
    now_epoch=$(date +%s)
    remain=$(( target_epoch - now_epoch ))
    (( remain < 0 )) && remain=0
    hh=$(( remain / 3600 ))
    mm=$(( (remain % 3600) / 60 ))
    ss=$(( remain % 60 ))
    printf '\r  Time until next domain check: %02d:%02d:%02d' "$hh" "$mm" "$ss"
    if (( remain == 0 )); then
      break
    fi
    sleep 1
  done
  echo

  echo "Running AE sync before checker... ($(date '+%Y-%m-%d %H:%M:%S'))"
  if [[ -x "$PWD/scripts/sync_ae_report.sh" ]]; then
    "$PWD/scripts/sync_ae_report.sh" >>"$AE_SYNC_LOG" 2>&1 || echo "AE sync failed; continuing with existing local report"
  else
    echo "AE sync script missing; continuing"
  fi

  echo "Running domain checker now... ($(date '+%Y-%m-%d %H:%M:%S'))"
  "$PYTHON" domain_checker.py "$INPUT" | tee -a "$CHECKER_LOG"
  echo "Run complete. Next run will be at ${TARGET_HOUR_UTC} UTC again."
done
