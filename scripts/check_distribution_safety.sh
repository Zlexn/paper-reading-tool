#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root

TARGET="${1:-dist/windows-preview}"
if [[ ! -e "$TARGET" ]]; then
  log "Distribution target not found: $TARGET"
  exit 1
fi

if find "$TARGET" -type f \( -name ".env" -o -name ".env.local" -o \( -name ".env.*" ! -name ".env.example" \) \) -print -quit | grep -q .; then
  log "Forbidden environment file found in distribution target"
  exit 1
fi

FORBIDDEN_PATHS=(
  "paper/"
  "data/"
  "data/app.db"
  "data/papers/"
  "data/audio/"
  ".local/"
  ".venv/"
  "node_modules/"
  "apps/web/.next/cache"
  ".next/cache"
  ".codex/"
  "logs/"
  "models/"
  "cache/"
  "audio/"
  "papers/"
)

for forbidden in "${FORBIDDEN_PATHS[@]}"; do
  if find "$TARGET" -path "*/$forbidden*" -print -quit | grep -q .; then
    log "Forbidden distribution path found: $forbidden"
    exit 1
  fi
done

if find "$TARGET" \
  \( -name "*.pdf" \
  -o -name "*.sqlite" \
  -o -name "*.sqlite3" \
  -o -name "*.db" \
  -o -name "*.db-wal" \
  -o -name "*.db-shm" \
  -o -name "*.webm" \
  -o -name "*.wav" \
  -o -name "*.mp3" \
  -o -name "*.log" \
  -o \( -name "*.bin" ! -name "snapshot_blob.bin" ! -name "v8_context_snapshot.bin" \) \
  -o -name "*.onnx" \
  -o -name "*.safetensors" \
  -o -name "*.pt" \) \
  -print -quit | grep -q .; then
  log "Forbidden user artifact or model extension found in distribution target"
  exit 1
fi

TEXT_FILES=$(mktemp)
trap 'rm -f "$TEXT_FILES"' EXIT
find "$TARGET" -type f \
  \( -name "*.js" -o -name "*.json" -o -name "*.html" -o -name "*.css" -o -name "*.txt" -o -name "*.md" -o -name "*.yml" -o -name "*.yaml" -o -name "*.env.example" \) \
  -print > "$TEXT_FILES"

if [[ -s "$TEXT_FILES" ]]; then
  while IFS= read -r file; do
    if grep -IEi '"?(DEEPSEEK_API_KEY|AZURE_SPEECH_KEY|SEMANTIC_SCHOLAR_API_KEY)"?[[:space:]]*[:=][[:space:]]*"?[A-Za-z0-9._~+/=-]{16,}"?' "$file" >/dev/null; then
      log "Forbidden non-empty API key assignment found in $file"
      exit 1
    fi
    if grep -IE 'Bearer[[:space:]]+[A-Za-z0-9._~+/=-]{20,}' "$file" >/dev/null; then
      log "Forbidden bearer token pattern found in $file"
      exit 1
    fi
    if grep -IE 'sk-[A-Za-z0-9._-]{20,}' "$file" >/dev/null; then
      log "Forbidden sk-* secret pattern found in $file"
      exit 1
    fi
    if grep -IEi '"?(api_key|secret|token|deepseek_api_key|semantic_scholar_api_key)"?[[:space:]]*[:=][[:space:]]*"?[A-Za-z0-9._~+/=-]{16,}' "$file" >/dev/null; then
      log "Forbidden secret-like field found in $file"
      exit 1
    fi
  done < "$TEXT_FILES"
fi

log "Distribution safety check passed for $TARGET"
