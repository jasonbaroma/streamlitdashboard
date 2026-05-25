#!/usr/bin/env bash
set -euo pipefail

REMOTE_HOST='91.239.208.27'
REMOTE_SHARE='F$'
REMOTE_DIR='Documents/AnalyticsEdgeAddIn/VehicleHire/Index-Status'
LOCAL_DIR='/home/wadmseat1/Desktop/Live Domain Checker/input_syn'
TMP_DIR='/tmp/ae_sync_pull'
CREDS_FILE='/home/wadmseat1/Desktop/Live Domain Checker/scripts/.ae_smb_creds'
LOG_FILE='/home/wadmseat1/Desktop/Live Domain Checker/logs/ae_sync.log'

mkdir -p "$LOCAL_DIR" "$TMP_DIR"

ts(){ date -u '+%Y-%m-%d %H:%M:%S UTC'; }
log(){ echo "[$(ts)] $*" | tee -a "$LOG_FILE"; }

log 'Starting AE report sync...'

# Discover latest timestamped report file only (no bulk pull)
remote_file=$(smbclient "//${REMOTE_HOST}/${REMOTE_SHARE}" -A "$CREDS_FILE" -m SMB3 \
  -c "cd ${REMOTE_DIR}; ls *report_*.xlsx" 2>>"$LOG_FILE" \
  | grep -Eo 'index[-_]report_[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}\.xlsx' \
  | sort -u \
  | sort \
  | tail -n1)

if [[ -z "${remote_file:-}" ]]; then
  log 'No timestamped index report found (index-report_YYYY-MM-DD_HHMMSS.xlsx).'
  exit 2
fi

rm -f "$TMP_DIR"/*.xlsx 2>/dev/null || true

smbclient "//${REMOTE_HOST}/${REMOTE_SHARE}" -A "$CREDS_FILE" -m SMB3 \
  -c "lcd ${TMP_DIR}; cd ${REMOTE_DIR}; get ${remote_file}" \
  >> "$LOG_FILE" 2>&1 || {
    log "ERROR: failed to fetch ${remote_file}"
    exit 1
  }

latest="$TMP_DIR/${remote_file}"
if [[ ! -f "$latest" ]]; then
  log "ERROR: expected file missing after download: ${remote_file}"
  exit 3
fi

cp -f "$latest" "$LOCAL_DIR/"

log "Sync complete. Pulled: ${remote_file}"
