from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class Settings:
    app_name: str
    root_dir: Path
    config_file: Path
    data_dir: Path
    paper_dir: Path
    audio_dir: Path
    cache_dir: Path
    models_dir: Path
    db_path: Path
    deepseek_api_key: str
    deepseek_base_url: str
    deepseek_model: str
    deepseek_timeout_seconds: float
    auto_translate_on_ingest: bool
    glossary_chunk_size: int
    speech_model_size: str
    enable_azure_pronunciation: bool
    azure_speech_key: str
    azure_speech_region: str
    related_papers_enable_network: bool
    scholarly_search_enable_network: bool
    semantic_scholar_api_key: str
    unpaywall_email: str

    @property
    def whisper_model_size(self) -> str:
        return self.speech_model_size


_DEF_ROOT = Path(__file__).resolve().parents[3]
_ALLOWED_SPEECH_MODEL_SIZES = {"tiny.en", "small", "medium", "large"}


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


def _default_data_dir() -> Path:
    explicit = os.getenv("PAPER_TOOL_DATA_DIR", "").strip()
    if not explicit:
        explicit = os.getenv("DATA_DIR", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.name == "nt":
        appdata = os.getenv("APPDATA") or str(Path.home())
        return (Path(appdata).expanduser() / "PaperTool").resolve()
    return (_DEF_ROOT / "data").resolve()


def _default_config_file() -> Path:
    explicit = os.getenv("PAPER_TOOL_CONFIG_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.name == "nt":
        appdata = os.getenv("APPDATA") or str(Path.home())
        return (Path(appdata).expanduser() / "PaperTool" / "config.json").resolve()
    return (_DEF_ROOT / "data" / "config.json").resolve()


def _normalize_speech_model_size(value: str | None) -> str:
    candidate = (value or "").strip().lower()
    if candidate == "tiny":
        candidate = "tiny.en"
    if candidate in _ALLOWED_SPEECH_MODEL_SIZES:
        return candidate
    return "tiny.en"


def _read_desktop_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Desktop config file is not valid JSON: {path}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"Desktop config file must contain a JSON object: {path}")
    return payload


def _path_from_config(config: dict[str, Any], key: str) -> str:
    value = config.get(key, "")
    return str(value or "").strip()


def _sync_model_cache_env(models_dir: Path) -> None:
    cache_root = models_dir.resolve()
    os.environ["HF_HOME"] = str(cache_root)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(cache_root / "hub")


def _build_settings() -> Settings:
    config_file = _default_config_file()
    desktop_config = _read_desktop_config(config_file)

    default_data_dir = _default_data_dir()
    data_dir = Path(
        os.getenv("PAPER_TOOL_DATA_DIR", "").strip()
        or os.getenv("DATA_DIR", "").strip()
        or _path_from_config(desktop_config, "data_dir")
        or str(default_data_dir)
    ).expanduser().resolve()

    paper_dir = Path(os.getenv("PAPER_DIR", _path_from_config(desktop_config, "paper_dir") or data_dir / "papers")).resolve()
    audio_dir = Path(os.getenv("AUDIO_DIR", _path_from_config(desktop_config, "audio_dir") or data_dir / "audio")).resolve()
    cache_dir = Path(os.getenv("CACHE_DIR", _path_from_config(desktop_config, "cache_dir") or data_dir / "cache")).resolve()
    models_dir = Path(os.getenv("MODELS_DIR", _path_from_config(desktop_config, "models_dir") or data_dir / "models")).resolve()
    db_path = Path(os.getenv("DB_PATH", _path_from_config(desktop_config, "db_path") or data_dir / "app.db")).resolve()
    speech_model_size = _normalize_speech_model_size(
        os.getenv("SPEECH_MODEL_SIZE")
        or os.getenv("WHISPER_MODEL_SIZE")
        or _path_from_config(desktop_config, "speech_model_size")
        or _path_from_config(desktop_config, "whisper_model_size")
    )
    settings = Settings(
        app_name=os.getenv("APP_NAME", "Paper Reading Tool"),
        root_dir=_DEF_ROOT,
        config_file=config_file,
        data_dir=data_dir,
        paper_dir=paper_dir,
        audio_dir=audio_dir,
        cache_dir=cache_dir,
        models_dir=models_dir,
        db_path=db_path,
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", _path_from_config(desktop_config, "deepseek_api_key")).strip(),
        deepseek_base_url=os.getenv("DEEPSEEK_BASE_URL", _path_from_config(desktop_config, "deepseek_base_url") or "https://api.deepseek.com").rstrip("/"),
        deepseek_model=os.getenv("DEEPSEEK_MODEL", _path_from_config(desktop_config, "deepseek_model") or "deepseek-chat"),
        deepseek_timeout_seconds=float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", _path_from_config(desktop_config, "deepseek_timeout_seconds") or "120")),
        auto_translate_on_ingest=_env_flag(
            "AUTO_TRANSLATE_ON_INGEST",
            str(desktop_config.get("auto_translate_on_ingest", "true")).strip().lower() in {"1", "true", "yes", "on"},
        ),
        glossary_chunk_size=max(1, int(os.getenv("GLOSSARY_CHUNK_SIZE", _path_from_config(desktop_config, "glossary_chunk_size") or "8"))),
        speech_model_size=speech_model_size,
        enable_azure_pronunciation=_env_flag(
            "ENABLE_AZURE_PRONUNCIATION",
            str(desktop_config.get("enable_azure_pronunciation", "false")).strip().lower() in {"1", "true", "yes", "on"},
        ),
        azure_speech_key=os.getenv("AZURE_SPEECH_KEY", _path_from_config(desktop_config, "azure_speech_key")).strip(),
        azure_speech_region=os.getenv("AZURE_SPEECH_REGION", _path_from_config(desktop_config, "azure_speech_region")).strip(),
        related_papers_enable_network=_env_flag(
            "RELATED_PAPERS_ENABLE_NETWORK",
            str(desktop_config.get("related_papers_enable_network", "false")).strip().lower() in {"1", "true", "yes", "on"},
        ),
        scholarly_search_enable_network=_env_flag(
            "SCHOLARLY_SEARCH_ENABLE_NETWORK",
            str(desktop_config.get("scholarly_search_enable_network", "false")).strip().lower() in {"1", "true", "yes", "on"},
        ),
        semantic_scholar_api_key=os.getenv("SEMANTIC_SCHOLAR_API_KEY", _path_from_config(desktop_config, "semantic_scholar_api_key")).strip(),
        unpaywall_email=os.getenv("UNPAYWALL_EMAIL", _path_from_config(desktop_config, "unpaywall_email")).strip(),
    )
    _sync_model_cache_env(settings.models_dir)
    return settings


def load_settings() -> Settings:
    return _build_settings()


bootstrap_env()
settings = load_settings()


def ensure_directories() -> None:
    for path in (settings.data_dir, settings.paper_dir, settings.audio_dir, settings.cache_dir, settings.models_dir):
        path.mkdir(parents=True, exist_ok=True)


def load_desktop_config(path: Path | None = None) -> dict[str, Any]:
    return _read_desktop_config(path or settings.config_file)


def save_desktop_config(payload: dict[str, Any], path: Path | None = None) -> Path:
    target = (path or settings.config_file).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target.with_name(f"{target.name}.tmp")
    temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temp_path.replace(target)
    return target


def reload_settings() -> Settings:
    next_settings = _build_settings()
    for field in next_settings.__dataclass_fields__:
        setattr(settings, field, getattr(next_settings, field))
    return settings
