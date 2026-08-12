from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app


def test_install_speech_model_endpoint_returns_install_result_and_capabilities(monkeypatch, tmp_path: Path) -> None:
    calls: list[tuple[str, Path]] = []

    def fake_install_speech_model(model_size: str, models_dir: Path) -> dict[str, object]:
        calls.append((model_size, models_dir))
        return {
            "installed": True,
            "model_size": model_size,
            "models_dir": str(models_dir),
            "message": f"installed {model_size}",
        }

    monkeypatch.setattr("app.main.settings.models_dir", tmp_path)
    monkeypatch.setattr("app.main.install_speech_model", fake_install_speech_model)
    monkeypatch.setattr("app.main.get_capabilities", lambda: {"models_dir": str(tmp_path), "speech": "ok"})

    response = TestClient(app).post("/speech/model/install", json={"model_size": "tiny"})

    assert response.status_code == 200
    assert response.json() == {
        "installed": True,
        "model_size": "tiny.en",
        "models_dir": str(tmp_path),
        "message": "installed tiny.en",
        "capabilities": {"models_dir": str(tmp_path), "speech": "ok"},
    }
    assert calls == [("tiny.en", tmp_path)]


def test_install_speech_model_endpoint_maps_install_errors_to_conflict(monkeypatch, tmp_path: Path) -> None:
    from app.services.speech_model_installer import SpeechModelInstallError

    def fake_install_speech_model(_model_size: str, _models_dir: Path) -> dict[str, object]:
        raise SpeechModelInstallError("network unavailable")

    monkeypatch.setattr("app.main.settings.models_dir", tmp_path)
    monkeypatch.setattr("app.main.install_speech_model", fake_install_speech_model)

    response = TestClient(app).post("/speech/model/install", json={"model_size": "small"})

    assert response.status_code == 409
    assert response.json() == {"detail": "network unavailable"}
