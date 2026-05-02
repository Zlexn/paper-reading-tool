#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps

TOTAL_TIMEOUT_SECONDS="${REAL_PAPER_MICRO_TOTAL_TIMEOUT_SECONDS:-120}"
STEP_TIMEOUT_SECONDS="${REAL_PAPER_MICRO_STEP_TIMEOUT_SECONDS:-45}"
WRAPPER_TIMEOUT_SECONDS="${REAL_PAPER_MICRO_WRAPPER_TIMEOUT_SECONDS:-$(( TOTAL_TIMEOUT_SECONDS + STEP_TIMEOUT_SECONDS + 15 ))}"

timeout --signal=TERM --kill-after=5s "${WRAPPER_TIMEOUT_SECONDS}s" \
  env PYTHONPATH="$API_LOCAL_DEPS_DIR:$REPO_ROOT/apps/api${PYTHONPATH:+:$PYTHONPATH}" \
  "$API_FALLBACK_PYTHON" scripts/python/real_paper_micro_retest.py
