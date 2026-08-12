#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root

if [[ "$(uname -s)" != MINGW* && "$(uname -s)" != CYGWIN* && "$(uname -s)" != MSYS* ]]; then
  log "Skipping Windows Node runtime test on $(uname -s)"
  exit 0
fi

expected_npm_version="$(npm --version)"
actual_npm_version="$(npm_cli --version)"

if [[ "$actual_npm_version" != "$expected_npm_version" ]]; then
  log "npm_cli should use the Windows npm on PATH under Git Bash"
  log "expected: $expected_npm_version"
  log "actual: $actual_npm_version"
  exit 1
fi

log "Windows Node runtime selection test passed"
