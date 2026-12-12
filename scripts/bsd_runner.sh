#!/usr/bin/env bash
# BSD 7/24 Zero-Escape araştırma koşucusu (asla-boş-durma modu ile).
set -u
AMS="/c/Users/cagla/OneDrive/Belgeler/GitHub/idrak/bsd-proje/ams"
PY="/c/Users/cagla/OneDrive/Belgeler/GitHub/Reinmann/.venv/Scripts/python.exe"
LOG="$AMS/reports/bsd_runner/runner.log"
export PATH="$HOME/.elan/bin:$PATH"
mkdir -p "$(dirname "$LOG")"

cd "$AMS"
CYCLE=0
while true; do
  CYCLE=$((CYCLE + 1))
  echo "=== DONGU $CYCLE BASLANGIC $(date '+%Y-%m-%d %H:%M:%S') ===" >> "$LOG"
  PYTHONIOENCODING=utf-8 PYTHONPATH=src "$PY" -m reinmann.cli run-bsd-pilot --live --waves 1 >> "$LOG" 2>&1
  echo "=== DONGU $CYCLE BITIS $(date '+%Y-%m-%d %H:%M:%S') EXIT=$? ===" >> "$LOG"
  sleep 600
done
