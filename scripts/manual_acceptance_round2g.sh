#!/usr/bin/env bash
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"
use_repo_root
ensure_backend_deps
ensure_node_runtime

cat <<'EOF'
Round 2g Manual Acceptance Guide

1. One-time prep
   ./scripts/prepare_local.sh

2. Start backend in terminal A
   ./scripts/run_backend.sh

3. Start frontend in terminal B
   ./scripts/dev_frontend.sh
   If you prefer production mode:
   ./scripts/build_frontend.sh
   ./scripts/start_frontend.sh

4. Open the browser
   http://127.0.0.1:3000

5. Use this checklist while testing
   docs/manual_acceptance_round2g.md

Notes
- This script does not call DeepSeek.
- This script does not open a browser for you.
- The local paper folder for register-path testing is:
  /mnt/c/Users/张乐航/Desktop/英文学习软件/paper
EOF
