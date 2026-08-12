#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root

if ! grep -q 'npm_cli --prefix apps/desktop run pack' scripts/package_windows_preview.sh; then
  log "package_windows_preview.sh must run electron-builder through apps/desktop's npm package"
  exit 1
fi

if ! grep -q 'CSC_IDENTITY_AUTO_DISCOVERY=false' scripts/package_windows_preview.sh; then
  log "package_windows_preview.sh must disable certificate auto-discovery for unsigned local previews"
  exit 1
fi

sign_and_edit="$(node -e "const p=require('./apps/desktop/package.json'); console.log(p.build && p.build.win && p.build.win.signAndEditExecutable)")"
if [[ "$sign_and_edit" != "false" ]]; then
  log "apps/desktop/package.json must disable win.signAndEditExecutable for unsigned local previews"
  exit 1
fi

log "Windows preview packaging command test passed"
