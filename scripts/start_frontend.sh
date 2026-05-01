#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
npm_cli --workspace apps/web run start -- --hostname 127.0.0.1 --port 3000
