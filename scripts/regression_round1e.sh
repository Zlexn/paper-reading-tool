#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
AUTO_TRANSLATE_ON_INGEST=false RELATED_PAPERS_ENABLE_NETWORK=false SCHOLARLY_SEARCH_ENABLE_NETWORK=false ./scripts/seed_demo.sh >/tmp/paper_tool_seed.log
DEEPSEEK_API_KEY="" RELATED_PAPERS_ENABLE_NETWORK=false SCHOLARLY_SEARCH_ENABLE_NETWORK=false run_api_python scripts/python/regression_round1e.py
