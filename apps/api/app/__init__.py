from __future__ import annotations

import sys
from pathlib import Path


LOCAL_API_DEPS = Path(__file__).resolve().parents[3] / ".local" / "api_deps"
if LOCAL_API_DEPS.exists():
    local_api_deps_path = str(LOCAL_API_DEPS)
    if local_api_deps_path not in sys.path:
        sys.path.insert(0, local_api_deps_path)
