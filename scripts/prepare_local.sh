#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
ensure_node_runtime
npm_cli install
log "Local fallback runtimes and dependencies are ready"
