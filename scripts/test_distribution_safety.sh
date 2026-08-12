#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root

TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

run_scan() {
  "$REPO_ROOT/scripts/check_distribution_safety.sh" "$1" >/tmp/paper_tool_scan_stdout.log 2>/tmp/paper_tool_scan_stderr.log
}

expect_pass() {
  local name="$1"
  local target="$TMP_ROOT/$name"
  mkdir -p "$target/resources/web" "$target/resources/backend"
  printf '<!doctype html>\n<title>PaperTool</title>\n' > "$target/resources/web/index.html"
  printf 'binary placeholder\n' > "$target/resources/backend/paper-tool-backend.exe"
  run_scan "$target"
  log "PASS expected and received: $name"
}

expect_fail() {
  local name="$1"
  local setup_script="$2"
  local target="$TMP_ROOT/$name"
  mkdir -p "$target"
  bash -c "$setup_script" bash "$target"
  if run_scan "$target"; then
    log "Expected safety scan to fail for $name"
    exit 1
  fi
  log "FAIL expected and received: $name"
}

expect_pass "clean-dist"
expect_pass "env-example-template"
mkdir -p "$TMP_ROOT/env-example-template"
printf 'DEEPSEEK_API_KEY=\nSEMANTIC_SCHOLAR_API_KEY=\n' > "$TMP_ROOT/env-example-template/.env.example"
run_scan "$TMP_ROOT/env-example-template"
expect_pass "electron-runtime-bin"
printf 'electron runtime snapshot\n' > "$TMP_ROOT/electron-runtime-bin/snapshot_blob.bin"
printf 'electron runtime snapshot\n' > "$TMP_ROOT/electron-runtime-bin/v8_context_snapshot.bin"
run_scan "$TMP_ROOT/electron-runtime-bin"
expect_pass "frontend-config-expression"
printf 'const payload={deepseek_api_key:p.trim()||void 0,semantic_scholar_api_key:f.trim()||void 0};\n' > "$TMP_ROOT/frontend-config-expression/app.js"
run_scan "$TMP_ROOT/frontend-config-expression"
expect_fail "env-file" 'target="$1"; printf "DEEPSEEK_API_KEY=real-secret\n" > "$target/.env"'
expect_fail "paper-pdf" 'target="$1"; mkdir -p "$target/papers"; printf "%s" "%PDF" > "$target/papers/private.pdf"'
expect_fail "sqlite-db" 'target="$1"; printf "sqlite" > "$target/app.db"'
expect_fail "model-cache" 'target="$1"; mkdir -p "$target/models"; printf "model" > "$target/models/model.bin"'
expect_fail "bearer-token" 'target="$1"; printf "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456\n" > "$target/config.txt"'
expect_fail "deepseek-secret" 'target="$1"; printf "{\"deepseek_api_key\": \"sk-abcdefghijklmnopqrstuvwxyz1234567890\"}\n" > "$target/config.json"'
expect_fail "uppercase-json-secret" 'target="$1"; printf "{\"DEEPSEEK_API_KEY\": \"abcdefghijklmnopqrstuvwxyz123456\"}\n" > "$target/config.json"'
expect_fail "uppercase-yaml-secret" 'target="$1"; printf "SEMANTIC_SCHOLAR_API_KEY: abcdefghijklmnopqrstuvwxyz123456\n" > "$target/config.yml"'

log "Distribution safety scanner tests passed"
