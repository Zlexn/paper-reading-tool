from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import importlib.util
import re
import shutil

from app.config import settings
from app.services.speech_model_installer import configure_model_cache
from app.utils.text import align_tokens


class SpeechAdapterError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def load_whisper_model(model_size: str):
    from faster_whisper import WhisperModel

    return WhisperModel(model_size, device="cpu", compute_type="int8")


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
        model_labels = {
            "tiny.en": "tiny.en：最快，适合试用和普通电脑。",
            "small": "small：较平衡，速度和准确率都较好。",
            "medium": "medium：更准确，但 CPU 上较慢。",
            "large": "large：最慢，占空间大，不建议默认使用。",
        }
        return {
            "faster_whisper_available": faster_whisper_available,
            "ffmpeg_available": bool(ffmpeg_path),
            "ffmpeg_path": ffmpeg_path,
            "model_size": self.model_size,
            "model_label": model_labels.get(self.model_size, self.model_size),
            "models_dir": str(configure_model_cache(settings.models_dir)),
            "setup_command": f"./scripts/setup_speech_local.sh --install --model {self.model_size}",
            "download_small_model_command": "./scripts/setup_speech_local.sh --install --model small",
            "install_commands": {
                "tiny.en": "./scripts/setup_speech_local.sh --install --model tiny.en",
                "small": "./scripts/setup_speech_local.sh --install --model small",
                "medium": "./scripts/setup_speech_local.sh --install --model medium",
                "large": "./scripts/setup_speech_local.sh --install --model large",
            },
            "windows_install_commands": {
                "tiny.en": ".\\scripts\\windows\\setup_speech_local.ps1 -Install -Model tiny.en",
                "small": ".\\scripts\\windows\\setup_speech_local.ps1 -Install -Model small",
                "medium": ".\\scripts\\windows\\setup_speech_local.ps1 -Install -Model medium",
                "large": ".\\scripts\\windows\\setup_speech_local.ps1 -Install -Model large",
            },
            "message": (
                "本地语音评分可用。"
                if faster_whisper_available and ffmpeg_path
                else "本地语音评分未安装，请运行 ./scripts/setup_speech_local.sh --install --model tiny.en；若要平衡速度和准确率，可改用 small。"
            ),
        }

    def _load_model(self):
        return load_whisper_model(self.model_size)

    def transcribe(self, audio_path: Path) -> str:
        if not self.is_available():
            raise SpeechAdapterError("faster-whisper is not installed")
        model = self._load_model()
        segments, _info = model.transcribe(
            str(audio_path),
            language="en",
            beam_size=1,
            best_of=1,
            vad_filter=True,
            condition_on_previous_text=False,
        )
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
        self.azure_adapter = AzurePronunciationAdapter()

    def _transcriber(self) -> FasterWhisperAdapter:
        return FasterWhisperAdapter(settings.speech_model_size)

    def transcription_available(self) -> bool:
        return self._transcriber().is_available()

    def capabilities(self) -> dict[str, object]:
        transcriber = self._transcriber()
        return {
            **transcriber.dependency_status(),
            "azure_pronunciation_enabled": self.azure_adapter.is_enabled(),
        }

    def _sample_words(self, words: list[str], limit: int = 8) -> str:
        return ", ".join(words[:limit])

    def _sample_substitutions(self, substitutions: list[dict[str, str]], limit: int = 6) -> str:
        return ", ".join(f"{item['expected']} -> {item['heard']}" for item in substitutions[:limit])

    def _likely_reason_for_substitution(self, expected: str, heard: str) -> str:
        if expected[:1] == heard[:1]:
            return "开头音接近，重点检查结尾辅音、元音长度或重音。"
        if expected[-1:] == heard[-1:]:
            return "结尾音接近，重点检查开头辅音和第一个元音。"
        if abs(len(expected) - len(heard)) <= 2:
            return "词长接近，可能是元音或重音位置不稳。"
        return "识别差异较大，建议单独慢读这个词。"

    def _phrase_windows(self, reference_text: str, target_words: list[str], limit: int = 3) -> list[str]:
        if not target_words:
            return []
        tokens = re.findall(r"[A-Za-z0-9']+|[^\w\s]", reference_text)
        lowered_targets = {word.lower() for word in target_words[:limit]}
        windows: list[str] = []
        for index, token in enumerate(tokens):
            if token.lower() not in lowered_targets:
                continue
            start = max(0, index - 4)
            end = min(len(tokens), index + 5)
            phrase = " ".join(tokens[start:end])
            phrase = re.sub(r"\s+([,.;:!?])", r"\1", phrase).strip()
            if phrase and phrase not in windows:
                windows.append(phrase)
            if len(windows) >= limit:
                break
        return windows

    def _feedback_for_alignment(self, reference_text: str, alignment) -> list[str]:
        feedback: list[str] = []
        if alignment.accuracy_score >= 95:
            feedback.append("识别结果与原文非常接近；下一步重点放在语速稳定、停顿自然和句末收音。")
        elif alignment.accuracy_score >= 80:
            feedback.append("大部分内容识别正确；优先复习下方漏读、替换或多读的词。")
        else:
            feedback.append("漏读或误读比较明显；建议把选中文本拆成 1-2 个短语慢读，再合并成整句。")

        if alignment.missing_words:
            sample = self._sample_words(alignment.missing_words)
            feedback.append(f"漏读/未识别词：{sample}。这些位置通常需要更清楚地发出弱读词或句尾词。")
        if alignment.substitutions:
            sample = self._sample_substitutions(alignment.substitutions)
            first = alignment.substitutions[0]
            feedback.append(
                f"疑似误读：{sample}。{self._likely_reason_for_substitution(first['expected'], first['heard'])}"
            )
        if alignment.extra_words:
            sample = self._sample_words(alignment.extra_words)
            feedback.append(f"多读/插入词：{sample}。检查是否有重复、犹豫音，或朗读时加入了原文没有的词。")

        focus_words = [*alignment.missing_words[:3], *(item["expected"] for item in alignment.substitutions[:3])]
        phrase_windows = self._phrase_windows(reference_text, focus_words)
        if phrase_windows:
            feedback.append("建议先单独练这些短语：" + " / ".join(phrase_windows))

        feedback.append("这是本地近似评分，依据转写相似度计算，不是专业音素级发音评分。")
        return feedback

    def analyze(self, audio_path: Path, reference_text: str) -> SpeechPracticeReport:
        transcriber = self._transcriber()
        if not transcriber.is_available():
            raise SpeechAdapterError(
                "本地语音评分模块不可用或未安装。请运行 ./scripts/setup_speech_local.sh --install --model tiny.en 安装 faster-whisper，"
                "并确认 ffmpeg 可用；如需更平衡的速度和准确率，可改用 small。"
            )
        transcript = transcriber.transcribe(audio_path)
        alignment = align_tokens(reference_text, transcript)
        return SpeechPracticeReport(
            transcript=transcript,
            mode="local_faster_whisper",
            accuracy_score=alignment.accuracy_score,
            wer=alignment.wer,
            missing_words=alignment.missing_words,
            extra_words=alignment.extra_words,
            substitutions=alignment.substitutions,
            feedback=self._feedback_for_alignment(reference_text, alignment),
        )


speech_service = SpeechPracticeService()
