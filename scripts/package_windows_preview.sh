#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root

PREVIEW_ROOT="$REPO_ROOT/dist/windows-preview"
DESKTOP_RESOURCES="$REPO_ROOT/apps/desktop/resources"
BACKEND_DIST="$REPO_ROOT/dist/backend"
BACKEND_EXE="$BACKEND_DIST/paper-tool-backend.exe"
BACKEND_BIN="$BACKEND_DIST/paper-tool-backend"
WEB_OUT="$REPO_ROOT/apps/web/out"
DESKTOP_WEB="$DESKTOP_RESOURCES/web"
DESKTOP_BACKEND="$DESKTOP_RESOURCES/backend"

assert_file() {
  local file="$1"
  if [[ ! -f "$file" ]]; then
    log "Required packaged file missing: $file"
    exit 2
  fi
}

log "Checking source tree safety before packaging"
if [[ -f .env ]]; then
  log ".env exists locally and will not be copied"
fi
if [[ -d paper ]]; then
  log "paper/ exists locally and will not be copied"
fi
if [[ -d data ]]; then
  log "data/ exists locally and will not be copied"
fi

log "Cleaning stale packaging outputs"
rm -rf \
  "$DESKTOP_RESOURCES" \
  "$BACKEND_DIST" \
  "$PREVIEW_ROOT" \
  "$REPO_ROOT/build/paper-tool-backend" \
  "$WEB_OUT"

log "Building static frontend"
PAPER_TOOL_STATIC_EXPORT=1 npm_cli run build:web
assert_file "$WEB_OUT/index.html"

log "Preparing desktop resources from whitelist"
mkdir -p "$DESKTOP_WEB" "$DESKTOP_BACKEND"
cp -R "$WEB_OUT/." "$DESKTOP_WEB/"
assert_file "$DESKTOP_WEB/index.html"

log "Building backend executable with PyInstaller"
if ! command -v pyinstaller >/dev/null 2>&1; then
  log "Missing dependency: pyinstaller"
  log "Install on Windows with: py -m pip install pyinstaller"
  exit 2
fi
PYTHONPATH="$REPO_ROOT/apps/api${PYTHONPATH:+:$PYTHONPATH}" pyinstaller \
  --noconfirm \
  --clean \
  --onefile \
  --name paper-tool-backend \
  --distpath "$BACKEND_DIST" \
  --workpath "$REPO_ROOT/build/paper-tool-backend" \
  --collect-submodules app \
  "$REPO_ROOT/apps/api/app/desktop_server.py"

if [[ -f "$BACKEND_EXE" ]]; then
  cp "$BACKEND_EXE" "$DESKTOP_BACKEND/paper-tool-backend.exe"
elif [[ -f "$BACKEND_BIN" ]]; then
  cp "$BACKEND_BIN" "$DESKTOP_BACKEND/paper-tool-backend"
else
  log "Backend executable was not produced"
  exit 2
fi

if [[ -f "$DESKTOP_BACKEND/paper-tool-backend.exe" ]]; then
  assert_file "$DESKTOP_BACKEND/paper-tool-backend.exe"
else
  assert_file "$DESKTOP_BACKEND/paper-tool-backend"
fi

log "Running pre-builder resource safety check"
"$REPO_ROOT/scripts/check_distribution_safety.sh" "$DESKTOP_RESOURCES"

log "Packaging Electron preview app"
if [[ "$(uname -s)" != MINGW* && "$(uname -s)" != CYGWIN* && "$(uname -s)" != MSYS* ]]; then
  log "This script stages resources here, but the NSIS Windows installer should be built from Windows."
fi
CSC_IDENTITY_AUTO_DISCOVERY=false npm_cli --prefix apps/desktop run pack

log "Running distribution safety check"
"$REPO_ROOT/scripts/check_distribution_safety.sh" "$PREVIEW_ROOT"

log "Windows preview output: $PREVIEW_ROOT"
