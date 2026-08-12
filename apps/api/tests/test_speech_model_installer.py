from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.services.speech_model_installer import (
    SpeechModelInstallError,
    install_speech_model,
    normalize_speech_model_size,
)


def test_normalize_speech_model_size_accepts_tiny_alias() -> None:
    assert normalize_speech_model_size("tiny") == "tiny.en"
    assert normalize_speech_model_size(" SMALL ") == "small"


def test_normalize_speech_model_size_rejects_unknown() -> None:
    with pytest.raises(SpeechModelInstallError) as exc:
        normalize_speech_model_size("base")
    assert "Unsupported speech model size" in str(exc.value)


def test_install_speech_model_uses_configured_models_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[str, str, str]] = []

    class FakeWhisperModel:
        def __init__(self, model_size: str, device: str, compute_type: str) -> None:
            calls.append((model_size, device, compute_type))

    class FakeModule:
        WhisperModel = FakeWhisperModel

    monkeypatch.setitem(sys.modules, "faster_whisper", FakeModule())
    monkeypatch.setenv("HF_HOME", "will-be-overwritten")
    monkeypatch.setenv("HUGGINGFACE_HUB_CACHE", "will-be-overwritten")

    result = install_speech_model("tiny", tmp_path)

    assert result["installed"] is True
    assert result["model_size"] == "tiny.en"
    assert result["models_dir"] == str(tmp_path)
    assert result["message"] == "本地语音模型 tiny.en 已安装或已缓存。"
    assert calls == [("tiny.en", "cpu", "int8")]


def test_install_speech_model_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    with pytest.raises(SpeechModelInstallError) as exc:
        install_speech_model("tiny.en", tmp_path)
    assert "faster-whisper is not available" in str(exc.value)
