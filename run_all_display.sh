#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [[ -z "${DISPLAY:-}" ]]; then
  DISP=$(pgrep -a Xorg | awk '{for(i=1;i<=NF;i++) if($i ~ /^:[0-9]+$/) print $i}' | sort -V | tail -n1)
  export DISPLAY="${DISP:-:10}"
fi
export XAUTHORITY="${XAUTHORITY:-$HOME/.Xauthority}"

exec xfce4-terminal \
  --title="Live Domain Checker Timer" \
  --geometry=90x16 \
  --working-directory="$PWD" \
  --command "./run_all.sh"
