#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_api_python
run_api_python scripts/python/check_speech_local.py "$@"
