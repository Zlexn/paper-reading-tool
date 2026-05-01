#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
run_api_python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
