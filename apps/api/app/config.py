from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class Settings:
    app_name: str
    root_dir: Path
    data_dir: Path
    paper_dir: Path
    audio_dir: Path
    cache_dir: Path
    db_path: Path
    deepseek_api_key: str
    deepseek_base_url: str
    deepseek_model: str
    deepseek_timeout_seconds: float
    auto_translate_on_ingest: bool
    glossary_chunk_size: int
    whisper_model_size: str
    enable_azure_pronunciation: bool
    azure_speech_key: str
    azure_speech_region: str
    related_papers_enable_network: bool
    scholarly_search_enable_network: bool
    semantic_scholar_api_key: str
    unpaywall_email: str


_DEF_ROOT = Path(__file__).resolve().parents[3]


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key or key in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        os.environ[key] = value


def bootstrap_env() -> None:
    for candidate in (_DEF_ROOT / ".env", _DEF_ROOT / ".env.local"):
        _load_env_file(candidate)


def _env_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_settings() -> Settings:
    data_dir = Path(os.getenv("DATA_DIR", _DEF_ROOT / "data")).resolve()
    paper_dir = Path(os.getenv("PAPER_DIR", data_dir / "papers")).resolve()
    audio_dir = Path(os.getenv("AUDIO_DIR", data_dir / "audio")).resolve()
    cache_dir = Path(os.getenv("CACHE_DIR", data_dir / "cache")).resolve()
    db_path = Path(os.getenv("DB_PATH", data_dir / "app.db")).resolve()
    return Settings(
        app_name=os.getenv("APP_NAME", "Paper Reading Tool"),
        root_dir=_DEF_ROOT,
        data_dir=data_dir,
        paper_dir=paper_dir,
        audio_dir=audio_dir,
        cache_dir=cache_dir,
        db_path=db_path,
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", "").strip(),
        deepseek_base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
        deepseek_model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
        deepseek_timeout_seconds=float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", "120")),
        auto_translate_on_ingest=_env_flag("AUTO_TRANSLATE_ON_INGEST", True),
        glossary_chunk_size=max(1, int(os.getenv("GLOSSARY_CHUNK_SIZE", "8"))),
        whisper_model_size=os.getenv("WHISPER_MODEL_SIZE", "tiny.en"),
        enable_azure_pronunciation=_env_flag("ENABLE_AZURE_PRONUNCIATION", False),
        azure_speech_key=os.getenv("AZURE_SPEECH_KEY", "").strip(),
        azure_speech_region=os.getenv("AZURE_SPEECH_REGION", "").strip(),
        related_papers_enable_network=_env_flag("RELATED_PAPERS_ENABLE_NETWORK", False),
        scholarly_search_enable_network=_env_flag("SCHOLARLY_SEARCH_ENABLE_NETWORK", False),
        semantic_scholar_api_key=os.getenv("SEMANTIC_SCHOLAR_API_KEY", "").strip(),
        unpaywall_email=os.getenv("UNPAYWALL_EMAIL", "").strip(),
    )


bootstrap_env()
settings = load_settings()


def ensure_directories() -> None:
    for path in (settings.data_dir, settings.paper_dir, settings.audio_dir, settings.cache_dir):
        path.mkdir(parents=True, exist_ok=True)
