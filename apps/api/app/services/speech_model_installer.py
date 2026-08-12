from __future__ import annotations

import importlib
import os
from pathlib import Path
from typing import Any

ALLOWED_SPEECH_MODEL_SIZES = {"tiny.en", "small", "medium", "large"}


class SpeechModelInstallError(RuntimeError):
    pass


def normalize_speech_model_size(value: str | None) -> str:
    candidate = (value or "").strip().lower()
    if candidate == "tiny":
        candidate = "tiny.en"
    if candidate not in ALLOWED_SPEECH_MODEL_SIZES:
        raise SpeechModelInstallError("Unsupported speech model size")
    return candidate


def configure_model_cache(models_dir: Path) -> Path:
    cache_root = models_dir.expanduser().resolve()
    cache_root.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(cache_root)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(cache_root / "hub")
    return cache_root


def install_speech_model(model_size: str, models_dir: Path) -> dict[str, Any]:
    normalized = normalize_speech_model_size(model_size)
    cache_root = configure_model_cache(models_dir)
    try:
        faster_whisper = importlib.import_module("faster_whisper")
    except Exception as exc:
        raise SpeechModelInstallError(
            "faster-whisper is not available in this build. Install a build that includes local speech support."
        ) from exc

    try:
        faster_whisper.WhisperModel(normalized, device="cpu", compute_type="int8")
    except Exception as exc:
        raise SpeechModelInstallError(f"Failed to install speech model {normalized}: {exc}") from exc

    return {
        "installed": True,
        "model_size": normalized,
        "models_dir": str(cache_root),
        "message": f"本地语音模型 {normalized} 已安装或已缓存。",
    }
