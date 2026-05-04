#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root

TARGET="${1:-dist/windows-preview}"
if [[ ! -e "$TARGET" ]]; then
  log "Distribution target not found: $TARGET"
  exit 1
fi

for forbidden in \
  ".env" \
  ".env.local" \
  "paper/" \
  "data/app.db" \
  "data/papers/" \
  "data/audio/" \
  ".local/" \
  "node_modules/" \
  "apps/web/.next/cache" \
  ".codex/" \
  "logs/"; do
  if find "$TARGET" -path "*/$forbidden*" -print -quit | grep -q .; then
    log "Forbidden distribution path found: $forbidden"
    exit 1
  fi
done

if find "$TARGET" \( -name "*.pdf" -o -name "*.sqlite" -o -name "*.sqlite3" -o -name "*.db" -o -name "*.db-wal" -o -name "*.db-shm" -o -name "*.webm" -o -name "*.wav" -o -name "*.mp3" -o -name "*.log" \) -print -quit | grep -q .; then
  log "Forbidden user artifact extension found in distribution target"
  exit 1
fi

log "Distribution safety check passed for $TARGET"
