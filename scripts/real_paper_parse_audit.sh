#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
DEEPSEEK_API_KEY="" run_api_python scripts/python/real_paper_parse_audit.py
