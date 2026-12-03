#!/usr/bin/env bash
# BSD 7/24 Zero-Escape araştırma koşucusu (bash sarmalayıcısı).
# Tercih edilen Windows başlatıcısı: scripts/run_bsd_24x7.ps1 (Web Konsolu + Watchdog dahil).
set -u
AMS="/c/Users/cagla/OneDrive/Belgeler/GitHub/idrak/bsd-proje/ams"
PY="/c/Users/cagla/OneDrive/Belgeler/GitHub/Reinmann/.venv/Scripts/python.exe"
LOG="$AMS/reports/bsd_runner/runner.log"
export PATH="$HOME/.elan/bin:$PATH"
mkdir -p "$(dirname "$LOG")"

cd "$AMS"
PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONPATH=src "$PY" -u "$AMS/scripts/run_bsd_research.py" --waves 0 >> "$LOG" 2>&1
