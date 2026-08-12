from __future__ import annotations

from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import load_desktop_config, reload_settings, save_desktop_config, settings
from app.db import init_db
from app.services.papers import (
    delete_global_glossary_term,
    explain_selected_text,
    GlobalGlossaryTermNotFoundError,
    GlossaryTermNotFoundError,
    LlmUnavailableError,
    PaperNotFoundError,
    apply_global_glossary_to_paper,
    answer_question,
    copy_registered_file,
    create_pending_paper,
    export_locked_terms_to_global_library,
    export_paper_glossary,
    get_capabilities,
    get_paper_detail,
    get_paper_pdf_path,
    get_global_glossary_term,
    get_paper_references,
    import_global_term_to_paper,
    list_global_glossary_terms,
    list_papers,
    paper_assistant,
    preview_apply_global_glossary_to_paper,
    refresh_glossary_step,
    review_selected_text_translation,
    process_paper_ingestion,
    review_translation,
    run_speech_practice,
    run_selected_text_speech_practice,
    save_audio_upload,
    save_upload_to_storage,
    search_related_papers,
    translate_paper,
    translate_paragraph,
    translate_selected_text,
    update_global_glossary_term,
    update_glossary_term,
)
from app.services.speech import SpeechAdapterError
from app.services.speech_model_installer import SpeechModelInstallError, install_speech_model, normalize_speech_model_size


class RegisterPaperRequest(BaseModel):
    path: str = Field(..., description="Local filesystem path to a PDF accessible by the API process")


class TranslatePaperRequest(BaseModel):
    force: bool = False


class QuestionRequest(BaseModel):
    question: str
    top_k: int = 6


class RelatedPaperSearchRequest(BaseModel):
    query: str | None = None
    limit: int = 8


class PaperAssistantRequest(BaseModel):
    question: str
    selected_text: str = ""
    intent: str = "auto"
    mode: str = "smart"
    limit: int = 8


class ReviewTranslationRequest(BaseModel):
    user_translation: str


class SelectedTextRequest(BaseModel):
    text: str
    paper_id: str | None = None
    paper_title: str = ""


class SelectedTextReviewRequest(SelectedTextRequest):
    user_translation: str


class SelectedTextSpeechRequest(SelectedTextRequest):
    pass


class UpdateGlossaryTermRequest(BaseModel):
    translation: str
    explanation: str = ""
    is_locked: bool = True


class ApplyGlobalGlossaryRequest(BaseModel):
    force: bool = False


class UpdateGlobalGlossaryTermRequest(BaseModel):
    translation: str
    explanation: str = ""


class RuntimeSettingsRequest(BaseModel):
    deepseek_api_key: str | None = None
    clear_deepseek_api_key: bool = False
    related_papers_enable_network: bool = False
    scholarly_search_enable_network: bool = False
    semantic_scholar_api_key: str | None = None
    clear_semantic_scholar_api_key: bool = False
    unpaywall_email: str = ""
    speech_model_size: str = "tiny.en"
    data_dir: str | None = None


class SpeechModelInstallRequest(BaseModel):
    model_size: str = "tiny.en"


class SpeechModelInstallResponse(BaseModel):
    installed: bool
    model_size: str
    models_dir: str
    message: str
    capabilities: dict


ALLOWED_SPEECH_MODEL_SIZES = {"tiny.en", "small", "medium", "large"}


def masked_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "********"
    return f"{value[:4]}...{value[-4:]}"


def runtime_settings_payload() -> dict:
    return {
        "config_file": str(settings.config_file),
        "data_dir": str(settings.data_dir),
        "paper_dir": str(settings.paper_dir),
        "audio_dir": str(settings.audio_dir),
        "cache_dir": str(settings.cache_dir),
        "models_dir": str(settings.models_dir),
        "db_path": str(settings.db_path),
        "deepseek_configured": bool(settings.deepseek_api_key),
        "deepseek_key_masked": masked_secret(settings.deepseek_api_key),
        "related_papers_enable_network": settings.related_papers_enable_network,
        "scholarly_search_enable_network": settings.scholarly_search_enable_network,
        "semantic_scholar_configured": bool(settings.semantic_scholar_api_key),
        "semantic_scholar_key_masked": masked_secret(settings.semantic_scholar_api_key),
        "unpaywall_email": settings.unpaywall_email,
        "speech_model_size": settings.speech_model_size,
        "speech_model_options": [
            {"value": "tiny.en", "label": "tiny.en：最快，适合试用和普通电脑。"},
            {"value": "small", "label": "small：较平衡，速度和准确率都较好。"},
            {"value": "medium", "label": "medium：更准确，但 CPU 上较慢。"},
            {"value": "large", "label": "large：最慢，占空间大，不建议默认使用。"},
        ],
    }


app = FastAPI(title=settings.app_name)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    init_db()
@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "app": settings.app_name}
@app.get("/capabilities")
async def capabilities() -> dict:
    return get_capabilities()
@app.post("/speech/model/install")
async def install_local_speech_model(request: SpeechModelInstallRequest) -> SpeechModelInstallResponse:
    try:
        model_size = normalize_speech_model_size(request.model_size)
        result = install_speech_model(model_size, settings.models_dir)
    except SpeechModelInstallError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return SpeechModelInstallResponse(
        installed=bool(result["installed"]),
        model_size=str(result["model_size"]),
        models_dir=str(result["models_dir"]),
        message=str(result["message"]),
        capabilities=get_capabilities(),
    )
@app.get("/settings")
async def get_runtime_settings() -> dict:
    return runtime_settings_payload()
@app.put("/settings")
async def update_runtime_settings(request: RuntimeSettingsRequest) -> dict:
    speech_model_size = request.speech_model_size.strip().lower()
    if speech_model_size == "tiny":
        speech_model_size = "tiny.en"
    if speech_model_size not in ALLOWED_SPEECH_MODEL_SIZES:
        raise HTTPException(status_code=400, detail="Unsupported speech model size")

    existing = load_desktop_config()
    next_config = dict(existing)
    if request.data_dir and request.data_dir.strip():
        data_dir = Path(request.data_dir).expanduser().resolve()
        next_config["data_dir"] = str(data_dir)
        next_config["paper_dir"] = str(data_dir / "papers")
        next_config["audio_dir"] = str(data_dir / "audio")
        next_config["cache_dir"] = str(data_dir / "cache")
        next_config["models_dir"] = str(data_dir / "models")
        next_config["db_path"] = str(data_dir / "app.db")
    else:
        next_config.setdefault("data_dir", str(settings.data_dir))
        next_config.setdefault("paper_dir", str(settings.paper_dir))
        next_config.setdefault("audio_dir", str(settings.audio_dir))
        next_config.setdefault("cache_dir", str(settings.cache_dir))
        next_config.setdefault("models_dir", str(settings.models_dir))
        next_config.setdefault("db_path", str(settings.db_path))

    if request.clear_deepseek_api_key:
        next_config.pop("deepseek_api_key", None)
    elif request.deepseek_api_key is not None and request.deepseek_api_key.strip():
        next_config["deepseek_api_key"] = request.deepseek_api_key.strip()

    if request.clear_semantic_scholar_api_key:
        next_config.pop("semantic_scholar_api_key", None)
    elif request.semantic_scholar_api_key is not None and request.semantic_scholar_api_key.strip():
        next_config["semantic_scholar_api_key"] = request.semantic_scholar_api_key.strip()

    next_config["related_papers_enable_network"] = request.related_papers_enable_network
    next_config["scholarly_search_enable_network"] = request.scholarly_search_enable_network
    next_config["unpaywall_email"] = request.unpaywall_email.strip()
    next_config["speech_model_size"] = speech_model_size

    save_desktop_config(next_config)
    reload_settings()
    from app.db import init_db as refresh_db

    refresh_db()
    return runtime_settings_payload()


@app.get("/papers")
async def papers() -> list[dict]:
    return list_papers()


@app.post("/papers/upload")
async def upload_paper(background_tasks: BackgroundTasks, file: UploadFile = File(...)) -> dict:
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Please upload a PDF file")
    paper_id = create_pending_paper(
        original_filename=file.filename or "paper.pdf",
        source_type="upload",
        source_path=file.filename or "",
        stored_pdf_path="pending",
    )
    stored_path = await save_upload_to_storage(file, paper_id)
    # Update stored path now that the file is saved.
    from app.db import get_connection
    from app.services.papers import utc_now

    with get_connection() as conn:
        conn.execute(
            "UPDATE papers SET stored_pdf_path = ?, updated_at = ? WHERE id = ?",
            (str(stored_path), utc_now(), paper_id),
        )
        conn.commit()
    background_tasks.add_task(process_paper_ingestion, paper_id, str(stored_path))
    return {"paper_id": paper_id, "status": "processing"}


@app.post("/papers/register")
async def register_paper(request: RegisterPaperRequest, background_tasks: BackgroundTasks) -> dict:
    source_path = Path(request.path).expanduser()
    if not source_path.exists() or source_path.suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Path must point to an existing PDF file")
    paper_id = create_pending_paper(
        original_filename=source_path.name,
        source_type="registered",
        source_path=str(source_path),
        stored_pdf_path="pending",
    )
    stored_path = copy_registered_file(source_path, paper_id)
    from app.db import get_connection
    from app.services.papers import utc_now

    with get_connection() as conn:
        conn.execute(
            "UPDATE papers SET stored_pdf_path = ?, updated_at = ? WHERE id = ?",
            (str(stored_path), utc_now(), paper_id),
        )
        conn.commit()
    background_tasks.add_task(process_paper_ingestion, paper_id, str(stored_path))
    return {"paper_id": paper_id, "status": "processing"}


@app.get("/papers/{paper_id}")
async def paper_detail(paper_id: str) -> dict:
    try:
        return get_paper_detail(paper_id)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.get("/papers/{paper_id}/pdf")
async def paper_pdf(paper_id: str) -> FileResponse:
    try:
        pdf_path = get_paper_pdf_path(paper_id)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail="Stored PDF not found")
    return FileResponse(pdf_path, media_type="application/pdf")


@app.get("/global-glossary")
async def global_glossary() -> list[dict]:
    return list_global_glossary_terms()


@app.get("/global-glossary/{global_term_id}")
async def global_glossary_term(global_term_id: str) -> dict:
    try:
        return get_global_glossary_term(global_term_id)
    except GlobalGlossaryTermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Global glossary term not found") from exc


@app.patch("/global-glossary/{global_term_id}")
async def patch_global_glossary_term(global_term_id: str, request: UpdateGlobalGlossaryTermRequest) -> dict:
    try:
        return update_global_glossary_term(
            global_term_id=global_term_id,
            translation=request.translation,
            explanation=request.explanation,
        )
    except GlobalGlossaryTermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Global glossary term not found") from exc


@app.delete("/global-glossary/{global_term_id}")
async def remove_global_glossary_term(global_term_id: str) -> dict:
    try:
        return delete_global_glossary_term(global_term_id)
    except GlobalGlossaryTermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Global glossary term not found") from exc


@app.get("/papers/{paper_id}/glossary/export")
async def paper_glossary_export(paper_id: str) -> dict:
    try:
        return export_paper_glossary(paper_id)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.post("/papers/{paper_id}/glossary/export-to-library")
async def export_to_global_library(paper_id: str) -> dict:
    try:
        return export_locked_terms_to_global_library(paper_id)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.post("/papers/{paper_id}/glossary/import/{global_term_id}")
async def import_one_global_term(paper_id: str, global_term_id: str, request: ApplyGlobalGlossaryRequest) -> dict:
    try:
        return import_global_term_to_paper(paper_id, global_term_id, force=request.force)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc
    except GlobalGlossaryTermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Global glossary term not found") from exc


@app.post("/papers/{paper_id}/glossary/apply-library/preview")
async def preview_apply_global_library(paper_id: str, request: ApplyGlobalGlossaryRequest) -> dict:
    try:
        return preview_apply_global_glossary_to_paper(paper_id, force=request.force)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.post("/papers/{paper_id}/glossary/apply-library")
async def apply_global_library(paper_id: str, request: ApplyGlobalGlossaryRequest) -> dict:
    try:
        return apply_global_glossary_to_paper(paper_id, force=request.force)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.post("/papers/{paper_id}/translate")
async def trigger_paper_translation(paper_id: str, request: TranslatePaperRequest) -> dict:
    try:
        return translate_paper(paper_id, force=request.force)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/papers/{paper_id}/refresh-glossary")
async def trigger_glossary_refresh(paper_id: str) -> dict:
    try:
        return refresh_glossary_step(paper_id)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/papers/{paper_id}/qa")
async def paper_qa(paper_id: str, request: QuestionRequest) -> dict:
    try:
        return answer_question(paper_id, request.question, request.top_k)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.get("/papers/{paper_id}/references")
async def paper_references(paper_id: str) -> dict:
    try:
        return get_paper_references(paper_id)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.post("/papers/{paper_id}/assistant")
async def paper_assistant_route(paper_id: str, request: PaperAssistantRequest) -> dict:
    try:
        return paper_assistant(
            paper_id,
            question=request.question,
            selected_text=request.selected_text,
            intent=request.intent,
            mode=request.mode,
            limit=request.limit,
        )
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.post("/papers/{paper_id}/related-papers")
async def related_papers(paper_id: str, request: RelatedPaperSearchRequest) -> dict:
    try:
        return search_related_papers(paper_id, query=request.query, limit=request.limit)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paper not found") from exc


@app.patch("/glossary/{glossary_term_id}")
async def patch_glossary_term(glossary_term_id: str, request: UpdateGlossaryTermRequest) -> dict:
    try:
        return update_glossary_term(
            glossary_term_id=glossary_term_id,
            translation=request.translation,
            explanation=request.explanation,
            is_locked=request.is_locked,
        )
    except GlossaryTermNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Glossary term not found") from exc


@app.post("/paragraphs/{paragraph_id}/translate")
async def trigger_paragraph_translation(paragraph_id: str) -> dict:
    try:
        return translate_paragraph(paragraph_id)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paragraph not found") from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/paragraphs/{paragraph_id}/review-translation")
async def paragraph_review_translation(paragraph_id: str, request: ReviewTranslationRequest) -> dict:
    try:
        return review_translation(paragraph_id, request.user_translation)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paragraph not found") from exc
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/selected-text/translate")
async def translate_selected_text_route(request: SelectedTextRequest) -> dict:
    try:
        return translate_selected_text(request.text, paper_id=request.paper_id)
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/selected-text/explain")
async def explain_selected_text_route(request: SelectedTextRequest) -> dict:
    try:
        return explain_selected_text(request.text, paper_title=request.paper_title)
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/selected-text/review-translation")
async def review_selected_text_route(request: SelectedTextReviewRequest) -> dict:
    try:
        return review_selected_text_translation(request.text, request.user_translation, paper_id=request.paper_id)
    except LlmUnavailableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/selected-text/speech-practice")
async def selected_text_speech_practice(
    text: str = Form(...),
    audio: UploadFile = File(...),
    source: str = Form(default="recording"),
) -> dict:
    if source != "recording":
        raise HTTPException(status_code=400, detail="Selected-text speech practice only supports real-time recording.")
    content = await audio.read()
    await audio.close()
    stored_path = await save_audio_upload(audio.filename or f"{source}.webm", content)
    try:
        return run_selected_text_speech_practice(text, stored_path)
    except SpeechAdapterError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/paragraphs/{paragraph_id}/speech-practice")
async def paragraph_speech_practice(
    paragraph_id: str,
    audio: UploadFile = File(...),
    source: str = Form(default="upload"),
) -> dict:
    content = await audio.read()
    await audio.close()
    stored_path = await save_audio_upload(audio.filename or f"{source}.webm", content)
    try:
        report = run_speech_practice(paragraph_id, stored_path)
    except PaperNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Paragraph not found") from exc
    except SpeechAdapterError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return report
