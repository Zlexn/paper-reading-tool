#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
log "Rebuilding demo seed"
./scripts/seed_demo.sh
log "Running no-paid-API smoke test"
./scripts/smoke_test.sh
log "Demo workflow completed"
