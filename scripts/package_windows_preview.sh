#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root

PREVIEW_ROOT="$REPO_ROOT/dist/windows-preview"
DESKTOP_RESOURCES="$REPO_ROOT/apps/desktop/resources"
BACKEND_DIST="$REPO_ROOT/dist/backend"
BACKEND_EXE="$BACKEND_DIST/paper-tool-backend.exe"
BACKEND_BIN="$BACKEND_DIST/paper-tool-backend"

log "Checking source tree safety before packaging"
if [[ -f .env ]]; then
  log ".env exists locally and will not be copied"
fi
if [[ -d paper ]]; then
  log "paper/ exists locally and will not be copied"
fi

log "Building static frontend"
PAPER_TOOL_STATIC_EXPORT=1 npm_cli run build:web

log "Preparing desktop resources"
rm -rf "$DESKTOP_RESOURCES"
mkdir -p "$DESKTOP_RESOURCES/web" "$DESKTOP_RESOURCES/backend"
cp -R "$REPO_ROOT/apps/web/out/." "$DESKTOP_RESOURCES/web/"

log "Building backend executable with PyInstaller"
if ! command -v pyinstaller >/dev/null 2>&1; then
  log "Missing dependency: pyinstaller"
  log "Install on Windows with: py -m pip install pyinstaller"
  exit 2
fi
rm -rf "$BACKEND_DIST" "$REPO_ROOT/build/paper-tool-backend"
PYTHONPATH="$REPO_ROOT/apps/api${PYTHONPATH:+:$PYTHONPATH}" pyinstaller \
  --noconfirm \
  --clean \
  --onefile \
  --name paper-tool-backend \
  --distpath "$BACKEND_DIST" \
  --workpath "$REPO_ROOT/build/paper-tool-backend" \
  "$REPO_ROOT/apps/api/app/desktop_server.py"

if [[ -f "$BACKEND_EXE" ]]; then
  cp "$BACKEND_EXE" "$DESKTOP_RESOURCES/backend/paper-tool-backend.exe"
elif [[ -f "$BACKEND_BIN" ]]; then
  cp "$BACKEND_BIN" "$DESKTOP_RESOURCES/backend/paper-tool-backend"
else
  log "Backend executable was not produced"
  exit 2
fi

log "Packaging Electron preview app"
if [[ "$(uname -s)" != MINGW* && "$(uname -s)" != CYGWIN* && "$(uname -s)" != MSYS* ]]; then
  log "This script stages resources here, but the NSIS Windows installer should be built from Windows."
fi
if ! command -v npx >/dev/null 2>&1; then
  log "Missing dependency: npx"
  exit 2
fi
npx --prefix apps/desktop electron-builder --win nsis --x64

log "Running distribution safety check"
"$REPO_ROOT/scripts/check_distribution_safety.sh" "$PREVIEW_ROOT"

log "Windows preview output: $PREVIEW_ROOT"
