from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import importlib.util
import shutil

from app.config import settings
from app.utils.text import align_tokens


class SpeechAdapterError(RuntimeError):
    pass


class SpeechTranscriberAdapter:
    def is_available(self) -> bool:
        raise NotImplementedError

    def transcribe(self, audio_path: Path) -> str:
        raise NotImplementedError


class FasterWhisperAdapter(SpeechTranscriberAdapter):
    def __init__(self, model_size: str) -> None:
        self.model_size = model_size

    def is_available(self) -> bool:
        return importlib.util.find_spec("faster_whisper") is not None and shutil.which("ffmpeg") is not None

    def dependency_status(self) -> dict[str, object]:
        faster_whisper_available = importlib.util.find_spec("faster_whisper") is not None
        ffmpeg_path = shutil.which("ffmpeg") or ""
        return {
            "faster_whisper_available": faster_whisper_available,
            "ffmpeg_available": bool(ffmpeg_path),
            "ffmpeg_path": ffmpeg_path,
            "model_size": self.model_size,
            "setup_command": "./scripts/setup_speech_local.sh --install",
            "download_small_model_command": "./scripts/setup_speech_local.sh --install --download-small-model",
            "message": (
                "本地语音评分可用。"
                if faster_whisper_available and ffmpeg_path
                else "本地语音评分未安装，请运行 ./scripts/setup_speech_local.sh --install；如需预先下载小模型，再追加 --download-small-model。"
            ),
        }

    @lru_cache(maxsize=1)
    def _load_model(self):
        from faster_whisper import WhisperModel

        return WhisperModel(self.model_size, device="cpu", compute_type="int8")

    def transcribe(self, audio_path: Path) -> str:
        if not self.is_available():
            raise SpeechAdapterError("faster-whisper is not installed")
        model = self._load_model()
        segments, _info = model.transcribe(str(audio_path), language="en", vad_filter=True)
        return " ".join(segment.text.strip() for segment in segments).strip()


class AzurePronunciationAdapter:
    def is_enabled(self) -> bool:
        return bool(
            settings.enable_azure_pronunciation
            and settings.azure_speech_key
            and settings.azure_speech_region
        )

    def assess(self, _audio_path: Path, _reference_text: str) -> dict:
        raise SpeechAdapterError(
            "Azure pronunciation assessment is intentionally disabled in Round 1. "
            "The adapter interface is here for future integration."
        )


@dataclass(slots=True)
class SpeechPracticeReport:
    transcript: str
    mode: str
    accuracy_score: float
    wer: float
    missing_words: list[str]
    extra_words: list[str]
    substitutions: list[dict[str, str]]
    feedback: list[str]


class SpeechPracticeService:
    def __init__(self) -> None:
        self.transcriber = FasterWhisperAdapter(settings.whisper_model_size)
        self.azure_adapter = AzurePronunciationAdapter()

    def transcription_available(self) -> bool:
        return self.transcriber.is_available()

    def capabilities(self) -> dict[str, bool]:
        return {
            **self.transcriber.dependency_status(),
            "azure_pronunciation_enabled": self.azure_adapter.is_enabled(),
        }

    def analyze(self, audio_path: Path, reference_text: str) -> SpeechPracticeReport:
        if not self.transcriber.is_available():
            raise SpeechAdapterError(
                "本地语音评分模块不可用或未安装。请运行 ./scripts/setup_speech_local.sh --install 安装 faster-whisper，"
                "并确认 ffmpeg 可用；如需预先下载小模型，再追加 --download-small-model。"
            )
        transcript = self.transcriber.transcribe(audio_path)
        alignment = align_tokens(reference_text, transcript)
        feedback: list[str] = []
        if alignment.accuracy_score >= 95:
            feedback.append("识别结果与原文非常接近，可以继续关注语速稳定性和停顿。")
        elif alignment.accuracy_score >= 80:
            feedback.append("大部分内容识别正确，请重点复习漏读或替换的词。")
        else:
            feedback.append("有较明显的漏读或误读，建议放慢速度，按短语分段练习。")
        if alignment.missing_words:
            feedback.append("漏词通常表示跳读，或对应位置发音不够清晰。")
        if alignment.substitutions:
            feedback.append("替换词通常提示发音、重音或连读不够稳定。")
        if alignment.extra_words:
            feedback.append("多出的词可能来自犹豫音、重复或朗读时插入的填充词。")
        feedback.append(
            "这是本地近似评分，依据转写相似度计算，不是专业音素级发音评分。"
        )
        return SpeechPracticeReport(
            transcript=transcript,
            mode="local_faster_whisper",
            accuracy_score=alignment.accuracy_score,
            wer=alignment.wer,
            missing_words=alignment.missing_words,
            extra_words=alignment.extra_words,
            substitutions=alignment.substitutions,
            feedback=feedback,
        )


speech_service = SpeechPracticeService()
