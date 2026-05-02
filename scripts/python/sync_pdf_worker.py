from __future__ import annotations

import shutil
import sys
from pathlib import Path


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def main() -> int:
    root = repo_root()
    source = root / "node_modules" / "pdfjs-dist" / "build" / "pdf.worker.min.mjs"
    target_dir = root / "apps" / "web" / "public"
    target = target_dir / "pdf.worker.min.mjs"

    if not source.is_file():
        print(f"PDF.js worker source missing: {source}", file=sys.stderr)
        return 1

    target_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    print(f"Synced PDF.js worker to {target.relative_to(root)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
