from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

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
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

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
            "faster_whisper_available": self.transcriber.is_available(),
            "azure_pronunciation_enabled": self.azure_adapter.is_enabled(),
        }

    def analyze(self, audio_path: Path, reference_text: str) -> SpeechPracticeReport:
        if not self.transcriber.is_available():
            raise SpeechAdapterError(
                "Local transcription is unavailable. Install the 'speech' extra for the API to enable faster-whisper."
            )
        transcript = self.transcriber.transcribe(audio_path)
        alignment = align_tokens(reference_text, transcript)
        feedback: list[str] = []
        if alignment.accuracy_score >= 95:
            feedback.append("Reading is very close to the reference paragraph. Focus on consistency and pacing.")
        elif alignment.accuracy_score >= 80:
            feedback.append("Most content was recognized correctly. Review the missing or substituted words for cleaner delivery.")
        else:
            feedback.append("A noticeable portion of the paragraph was missed or altered. Slow down and practice phrase by phrase.")
        if alignment.missing_words:
            feedback.append("Missing words suggest skipped content or weak articulation in those spots.")
        if alignment.substitutions:
            feedback.append("Substituted words often point to unclear pronunciation or unstable stress patterns.")
        if alignment.extra_words:
            feedback.append("Extra words can come from hesitation sounds or inserted filler while reading.")
        feedback.append(
            "This Round 1 report is based on transcription fidelity, not phoneme-level pronunciation scoring."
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
