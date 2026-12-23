#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$(readlink -f "$0")")"
mkdir -p logs
LOG="logs/lab-$(date -u +%Y%m%dT%H%M%SZ).log"
python3 scripts/lab.py "$@" 2>&1 | tee "$LOG"
exit "${PIPESTATUS[0]}"
