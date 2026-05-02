from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_DEPS = REPO_ROOT / ".local" / "api_deps"
FALLBACK_PYTHON = Path("${PAPER_TOOL_PYTHON:-python3}")


def dependency_available(name: str) -> bool:
    if str(LOCAL_DEPS) not in sys.path:
        sys.path.insert(0, str(LOCAL_DEPS))
    return importlib.util.find_spec(name) is not None


def install_faster_whisper() -> None:
    python_bin = FALLBACK_PYTHON if FALLBACK_PYTHON.exists() else Path(sys.executable)
    LOCAL_DEPS.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(
        [
            str(python_bin),
            "-m",
            "pip",
            "install",
            "--target",
            str(LOCAL_DEPS),
            "faster-whisper>=1.0.3",
        ]
    )


def download_small_model() -> None:
    if str(LOCAL_DEPS) not in sys.path:
        sys.path.insert(0, str(LOCAL_DEPS))
    from faster_whisper import WhisperModel

    WhisperModel("small", device="cpu", compute_type="int8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Check optional local speech scoring dependencies.")
    parser.add_argument("--install", action="store_true", help="Install faster-whisper into .local/api_deps.")
    parser.add_argument(
        "--download-small-model",
        action="store_true",
        help="Explicitly download/cache the faster-whisper small model for CPU use.",
    )
    args = parser.parse_args()

    if args.install:
        install_faster_whisper()

    faster_whisper_available = dependency_available("faster_whisper")
    if args.download_small_model:
        if not faster_whisper_available:
            raise RuntimeError("faster-whisper is not installed. Run with --install before --download-small-model.")
        download_small_model()
        faster_whisper_available = dependency_available("faster_whisper")

    ffmpeg_path = shutil.which("ffmpeg")
    checks = {
        "local_deps_dir": str(LOCAL_DEPS),
        "faster_whisper_available": faster_whisper_available,
        "ffmpeg_available": bool(ffmpeg_path),
        "ffmpeg_path": ffmpeg_path or "",
        "install_command": "./scripts/setup_speech_local.sh --install",
        "download_small_model_command": "./scripts/setup_speech_local.sh --install --download-small-model",
        "message": (
            "本地语音评分依赖可用。"
            if faster_whisper_available
            else "本地语音评分模块未安装；录音仍可用，评分会返回中文不可用提示。"
        ),
    }
    print(json.dumps(checks, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
