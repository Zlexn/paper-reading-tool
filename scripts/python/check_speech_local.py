from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
LOCAL_DEPS = REPO_ROOT / ".local" / "api_deps"
FALLBACK_PYTHON = Path("${PAPER_TOOL_PYTHON:-python3}")


def dependency_available(name: str) -> bool:
    if str(LOCAL_DEPS) not in sys.path:
        sys.path.insert(0, str(LOCAL_DEPS))
    return importlib.util.find_spec(name) is not None


def model_cache_hint(model_size: str) -> dict[str, Any]:
    expected_names = {
        f"faster-whisper-{model_size}".casefold(),
        f"models--systran--faster-whisper-{model_size}".casefold(),
    }
    cache_roots = [
        Path.home() / ".cache" / "huggingface" / "hub",
        Path.home() / ".cache" / "faster-whisper",
    ]
    candidates = []
    for root in cache_roots:
        if not root.exists():
            continue
        for path in root.glob("*"):
            if path.name.casefold() in expected_names:
                candidates.append(path)
        for path in root.glob("**/snapshots"):
            parent = path.parent
            if parent.name.casefold() in expected_names:
                candidates.append(parent)
    return {
        "model_size": model_size,
        "model_cache_detected": bool(candidates),
        "model_cache_locations": [str(path) for path in candidates[:5]],
    }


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
            "--upgrade",
            "faster-whisper>=1.0.3",
        ]
    )


def download_model(model_size: str) -> None:
    if str(LOCAL_DEPS) not in sys.path:
        sys.path.insert(0, str(LOCAL_DEPS))
    from faster_whisper import WhisperModel

    WhisperModel(model_size, device="cpu", compute_type="int8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Check optional local speech scoring dependencies.")
    parser.add_argument("--install", action="store_true", help="Install faster-whisper into .local/api_deps.")
    parser.add_argument(
        "--model",
        default="tiny.en",
        choices=["tiny.en", "small", "medium", "large"],
        help="Model size to install or inspect.",
    )
    parser.add_argument(
        "--download-small-model",
        action="store_true",
        help="Backward-compatible alias for downloading the small model.",
    )
    args = parser.parse_args()
    model_requested = "--model" in sys.argv or any(item.startswith("--model=") for item in sys.argv)

    if args.install:
        install_faster_whisper()

    faster_whisper_available = dependency_available("faster_whisper")
    if args.download_small_model:
        args.model = "small"
        model_requested = True
    if model_requested:
        if not faster_whisper_available:
            raise RuntimeError("faster-whisper is not installed. Run with --install before --download-small-model.")
        download_model(args.model)
        faster_whisper_available = dependency_available("faster_whisper")

    ffmpeg_path = shutil.which("ffmpeg")
    model_status = model_cache_hint(args.model)
    checks = {
        "local_deps_dir": str(LOCAL_DEPS),
        "faster_whisper_available": faster_whisper_available,
        "ffmpeg_available": bool(ffmpeg_path),
        "ffmpeg_path": ffmpeg_path or "",
        **model_status,
        "install_command": "./scripts/setup_speech_local.sh --install",
        "download_small_model_command": "./scripts/setup_speech_local.sh --install --model small",
        "windows_install_command": ".\\scripts\\windows\\setup_speech_local.ps1 -Install -Model tiny.en",
        "windows_download_small_model_command": ".\\scripts\\windows\\setup_speech_local.ps1 -Install -Model small",
        "message": (
            "本地语音评分依赖可用。"
            if faster_whisper_available and ffmpeg_path
            else "本地语音评分模块未安装或 ffmpeg 不可用；录音仍可用，评分会返回中文不可用提示。"
        ),
    }
    print(json.dumps(checks, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
