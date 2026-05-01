#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
AUTO_TRANSLATE_ON_INGEST=false run_api_python scripts/python/seed_demo.py --reset
