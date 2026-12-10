#!/usr/bin/env bash
# Paper Lab: re-run the backtest and the brain replay on the latest logged data. Read-only on data/; writes only lab/out/.
set -euo pipefail
cd "$(dirname "$0")/out"
export KF_DATA="$(cd ../../data && pwd)"
python3 ../backtest.py
python3 ../brain_replay.py > brain_replay.log
date -u +%Y-%m-%dT%H:%M:%SZ > updated.txt
ls -l
