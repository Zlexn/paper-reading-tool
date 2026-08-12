#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_FALLBACK_PYTHON="${PAPER_TOOL_PYTHON:-python3}"
API_FALLBACK_PIP="${PAPER_TOOL_PIP:-pip3}"
API_LOCAL_DEPS_DIR="$REPO_ROOT/.local/api_deps"
API_TEMP_DEPS_DIR="/tmp/paper_tool_deps"
NODE_VERSION="v20.18.0"
NODE_DIR="/tmp/node-${NODE_VERSION}-linux-x64"
NODE_TARBALL="/tmp/node-${NODE_VERSION}-linux-x64.tar.xz"
NODE_URL="https://nodejs.org/dist/${NODE_VERSION}/node-${NODE_VERSION}-linux-x64.tar.xz"
NODE_BIN="$NODE_DIR/bin/node"
NPM_CLI="$NODE_DIR/lib/node_modules/npm/bin/npm-cli.js"

log() {
  printf '[paper-tool] %s\n' "$*"
}

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    log "Missing required command: $1"
    exit 1
  fi
}

use_repo_root() {
  cd "$REPO_ROOT"
}

ensure_api_python() {
  if [[ ! -x "$API_FALLBACK_PYTHON" ]]; then
    log "Fallback Python not found at $API_FALLBACK_PYTHON"
    exit 1
  fi
}

ensure_backend_deps() {
  ensure_api_python
  use_repo_root
  mkdir -p "$API_LOCAL_DEPS_DIR"
  if [[ -f "$API_LOCAL_DEPS_DIR/pypdf/__init__.py" && -f "$API_LOCAL_DEPS_DIR/multipart/__init__.py" ]]; then
    log "Backend fallback deps already present in .local/api_deps"
    return
  fi
  rm -rf "$API_TEMP_DEPS_DIR"
  mkdir -p "$API_TEMP_DEPS_DIR"
  log "Installing missing backend fallback deps into $API_TEMP_DEPS_DIR"
  "$API_FALLBACK_PIP" install --target "$API_TEMP_DEPS_DIR" pypdf python-multipart
  cp -R "$API_TEMP_DEPS_DIR"/. "$API_LOCAL_DEPS_DIR"/
  log "Backend fallback deps merged into .local/api_deps"
}

is_windows_shell() {
  case "$(uname -s)" in
    MINGW*|CYGWIN*|MSYS*) return 0 ;;
    *) return 1 ;;
  esac
}

ensure_node_runtime() {
  use_repo_root
  if is_windows_shell; then
    require_cmd node
    require_cmd npm
    return
  fi
  require_cmd curl
  require_cmd tar
  if [[ -x "$NODE_BIN" && -f "$NPM_CLI" ]]; then
    return
  fi
  log "Downloading local Node runtime ${NODE_VERSION}"
  curl -fsSL "$NODE_URL" -o "$NODE_TARBALL"
  tar -xf "$NODE_TARBALL" -C /tmp
}

npm_cli() {
  ensure_node_runtime
  if is_windows_shell; then
    npm "$@"
    return
  fi
  PATH="$NODE_DIR/bin:$PATH" "$NODE_BIN" "$NPM_CLI" "$@"
}

run_api_python() {
  ensure_api_python
  use_repo_root
  PYTHONPATH="$API_LOCAL_DEPS_DIR:$REPO_ROOT/apps/api${PYTHONPATH:+:$PYTHONPATH}" \
    "$API_FALLBACK_PYTHON" "$@"
}
