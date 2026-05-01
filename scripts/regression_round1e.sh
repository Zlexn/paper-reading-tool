#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
AUTO_TRANSLATE_ON_INGEST=false ./scripts/seed_demo.sh >/tmp/paper_tool_seed.log
DEEPSEEK_API_KEY="" run_api_python scripts/python/regression_round1e.py
