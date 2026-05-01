#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
log "Backend fallback deps are ready"
