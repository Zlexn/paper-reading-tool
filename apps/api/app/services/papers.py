from __future__ import annotations

import json
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any

from fastapi import UploadFile

from app.config import settings
from app.db import get_connection
from app.services.llm import (
    answer_question as llm_answer_question,
    cache_key_for_deep_assistant_answer,
    cache_key_for_selected_text_translation,
    cache_key_for_text_explanation,
    cache_key_for_glossary_extraction,
    cache_key_for_qa,
    cache_key_for_review,
    cache_key_for_translation_batch,
    client as llm_client,
    explain_selected_text_payload,
    extract_glossary_entries,
    review_translation as llm_review_translation,
    synthesize_deep_assistant_answer,
    translate_paragraph_batch,
    translate_selected_text_plain,
)
from app.services.pdf_parser import ParsedPaper, parse_pdf
from app.services.references import references_response
from app.services.related_papers import (
    search_external_scholarly as search_external_scholarly_sources,
    search_related_papers as search_related_papers_for_detail,
)
from app.services.speech import speech_service
from app.utils.text import build_match_query


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PaperNotFoundError(FileNotFoundError):
    pass


class GlossaryTermNotFoundError(FileNotFoundError):
    pass


class GlobalGlossaryTermNotFoundError(FileNotFoundError):
    pass


class LlmUnavailableError(RuntimeError):
    pass


AssistantIntent = str
AssistantMode = str
SMART_ASSISTANT_KEY_MISSING_MESSAGE = "智能论文助手需要配置 DEEPSEEK_API_KEY。当前只能提供基础检索结果。"
SMART_ASSISTANT_KEY_MISSING_ROUTE_MESSAGE = "智能回答需要配置 DEEPSEEK_API_KEY。当前只能提供基础检索结果。"
SMART_ASSISTANT_EXTERNAL_DISABLED_MESSAGE = (
    "外部学术检索当前未启用；如需检索相似论文、最新论文或开放获取链接，请配置 "
    "RELATED_PAPERS_ENABLE_NETWORK=true 或 SCHOLARLY_SEARCH_ENABLE_NETWORK=true，并按需配置 UNPAYWALL_EMAIL。"
)


ASSISTANT_INTENTS = {
    "ordinary_grounded_qa",
    "paper_summary",
    "method_explanation",
    "contributions_limitations",
    "references_lookup",
    "related_papers",
    "external_scholarly_search",
}


def _llm_cache_has(cache_key: str) -> bool:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM llm_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
    return bool(row)


def _llm_step_meta(
    step: str,
    cache_key: str,
    started_at: float,
    status: str = "ok",
    error: str | None = None,
    cache_hit_expected: bool | None = None,
) -> dict[str, Any]:
    return {
        "step": step,
        "cache_hit_expected": _llm_cache_has(cache_key) if cache_hit_expected is None else cache_hit_expected,
        "duration_seconds": round(time.perf_counter() - started_at, 3),
        "status": status,
        "error": error,
    }


def _assistant_cache_meta(cache_key: str, started_at: float, step: str = "deep_assistant_synthesis", status: str = "ok", error: str | None = None, cache_hit_expected: bool | None = None) -> dict[str, Any]:
    return _llm_step_meta(step, cache_key, started_at, status=status, error=error, cache_hit_expected=cache_hit_expected)


def _coerce_llm_failure(exc: Exception) -> LlmUnavailableError:
    return LlmUnavailableError(str(exc))


def _normalize_term_key(term: str) -> str:
    return term.strip().lower()


def _paper_glossary_payload(row: Any) -> dict[str, Any]:
    return {
        **dict(row),
        "is_locked": bool(row["is_locked"]),
        "is_user_edited": bool(row["is_user_edited"]),
        "source_paragraph_ids": json.loads(row["source_paragraph_ids"] or "[]"),
    }


def _global_glossary_payload(row: Any) -> dict[str, Any]:
    return {
        **dict(row),
        "source_term_ids": json.loads(row["source_term_ids"] or "[]"),
        "source_paper_ids": json.loads(row["source_paper_ids"] or "[]"),
    }


def create_pending_paper(original_filename: str, source_type: str, source_path: str, stored_pdf_path: str) -> str:
    paper_id = str(uuid.uuid4())
    now = utc_now()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO papers (
                id, title, authors, original_filename, stored_pdf_path, source_type, source_path,
                status, translation_status, error_message, created_at, updated_at
            ) VALUES (?, '', '', ?, ?, ?, ?, 'processing', 'pending', '', ?, ?)
            """,
            (paper_id, original_filename, stored_pdf_path, source_type, source_path, now, now),
        )
        conn.commit()
    return paper_id


async def save_upload_to_storage(upload: UploadFile, paper_id: str) -> Path:
    suffix = Path(upload.filename or "paper.pdf").suffix or ".pdf"
    stored_path = settings.paper_dir / f"{paper_id}{suffix}"
    with stored_path.open("wb") as target:
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            target.write(chunk)
    await upload.close()
    return stored_path


def copy_registered_file(source_path: Path, paper_id: str) -> Path:
    suffix = source_path.suffix or ".pdf"
    stored_path = settings.paper_dir / f"{paper_id}{suffix}"
    shutil.copy2(source_path, stored_path)
    return stored_path


def _paper_translation_stats(conn, paper_id: str) -> dict[str, int]:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_count,
            SUM(CASE WHEN translation_status = 'done' AND translated_text != '' THEN 1 ELSE 0 END) AS translated_count,
            SUM(CASE WHEN translation_status = 'processing' THEN 1 ELSE 0 END) AS processing_count,
            SUM(CASE WHEN translation_status = 'error' THEN 1 ELSE 0 END) AS error_count,
            SUM(CASE WHEN translated_text = '' OR translation_status != 'done' THEN 1 ELSE 0 END) AS pending_count
        FROM paragraphs
        WHERE paper_id = ?
        """,
        (paper_id,),
    ).fetchone()
    return {
        "total_count": int(row["total_count"] or 0),
        "translated_count": int(row["translated_count"] or 0),
        "processing_count": int(row["processing_count"] or 0),
        "error_count": int(row["error_count"] or 0),
        "pending_count": int(row["pending_count"] or 0),
    }


def _paper_translation_overview(conn, paper_id: str) -> dict[str, Any]:
    stats = _paper_translation_stats(conn, paper_id)
    if stats["total_count"] == 0:
        paper_status = "pending"
    elif stats["translated_count"] == stats["total_count"]:
        paper_status = "ready"
    elif stats["processing_count"] > 0:
        paper_status = "processing"
    else:
        paper_status = "pending"
    return {
        "paper_status": paper_status,
        "paragraph_total": stats["total_count"],
        "paragraph_translated": stats["translated_count"],
        "paragraph_pending": stats["pending_count"],
        "paragraph_processing": stats["processing_count"],
        "paragraph_error": stats["error_count"],
    }


def _paragraph_translation_label(row: Any) -> str:
    if row["translation_status"] == "done" and row["translated_text"]:
        return "translated"
    if row["translation_status"] == "processing":
        return "translating"
    if row["translation_status"] == "error":
        return "error"
    return "not_translated"


def _locked_glossary_terms(conn, paper_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT term, translation, explanation FROM glossary_terms WHERE paper_id = ? AND is_locked = 1 ORDER BY term COLLATE NOCASE ASC",
        (paper_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def list_global_glossary_terms() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM global_glossary_terms ORDER BY term COLLATE NOCASE ASC"
        ).fetchall()
    return [_global_glossary_payload(row) for row in rows]


def get_global_glossary_term(global_term_id: str) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM global_glossary_terms WHERE id = ?",
            (global_term_id,),
        ).fetchone()
    if not row:
        raise GlobalGlossaryTermNotFoundError(global_term_id)
    return _global_glossary_payload(row)


def _rebuild_paragraphs_fts(conn, paper_id: str) -> None:
    conn.execute("DELETE FROM paragraphs_fts WHERE paper_id = ?", (paper_id,))
    rows = conn.execute(
        """
        SELECT id, paper_id, section_title, original_text, translated_text
        FROM paragraphs
        WHERE paper_id = ?
        ORDER BY paragraph_index ASC
        """,
        (paper_id,),
    ).fetchall()
    for row in rows:
        conn.execute(
            "INSERT INTO paragraphs_fts (paragraph_id, paper_id, section_title, original_text, translated_text) VALUES (?, ?, ?, ?, ?)",
            (
                row["id"],
                row["paper_id"],
                row["section_title"],
                row["original_text"],
                row["translated_text"],
            ),
        )


def _sync_paper_translation_status(conn, paper_id: str) -> str:
    overview = _paper_translation_overview(conn, paper_id)
    conn.execute(
        "UPDATE papers SET translation_status = ?, updated_at = ? WHERE id = ?",
        (overview["paper_status"], utc_now(), paper_id),
    )
    return str(overview["paper_status"])


def _insert_parsed_paper(conn, paper_id: str, parsed: ParsedPaper) -> None:
    now = utc_now()
    conn.execute("DELETE FROM sections WHERE paper_id = ?", (paper_id,))
    conn.execute("DELETE FROM paragraphs WHERE paper_id = ?", (paper_id,))
    conn.execute("DELETE FROM paragraphs_fts WHERE paper_id = ?", (paper_id,))

    section_map: dict[str, str] = {}
    section_order: list[str] = []
    for paragraph in parsed.paragraphs:
        if paragraph.section_title not in section_map:
            section_id = str(uuid.uuid4())
            section_map[paragraph.section_title] = section_id
            section_order.append(paragraph.section_title)
            conn.execute(
                "INSERT INTO sections (id, paper_id, section_index, title, created_at) VALUES (?, ?, ?, ?, ?)",
                (section_id, paper_id, len(section_order) - 1, paragraph.section_title, now),
            )

    for paragraph in parsed.paragraphs:
        paragraph_id = str(uuid.uuid4())
        section_id = section_map[paragraph.section_title]
        conn.execute(
            """
            INSERT INTO paragraphs (
                id, paper_id, section_id, section_title, paragraph_index, page_number,
                original_text, translated_text, translation_status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '', 'pending', ?, ?)
            """,
            (
                paragraph_id,
                paper_id,
                section_id,
                paragraph.section_title,
                paragraph.paragraph_index,
                paragraph.page_number,
                paragraph.text,
                now,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO paragraphs_fts (paragraph_id, paper_id, section_title, original_text, translated_text) VALUES (?, ?, ?, ?, '')",
            (paragraph_id, paper_id, paragraph.section_title, paragraph.text),
        )

    conn.execute(
        "UPDATE papers SET title = ?, authors = ?, status = 'ready', updated_at = ? WHERE id = ?",
        (parsed.title, parsed.authors, now, paper_id),
    )


def process_paper_ingestion(paper_id: str, stored_pdf_path: str) -> None:
    try:
        with get_connection() as conn:
            paper = conn.execute(
                "SELECT original_filename FROM papers WHERE id = ?",
                (paper_id,),
            ).fetchone()
        display_name = str(paper["original_filename"]) if paper and paper["original_filename"] else None
        parsed = parse_pdf(Path(stored_pdf_path), display_name=display_name)
        with get_connection() as conn:
            _insert_parsed_paper(conn, paper_id, parsed)
            conn.commit()
        if settings.auto_translate_on_ingest and llm_client.is_configured():
            translate_paper(paper_id)
    except Exception as exc:  # noqa: BLE001
        with get_connection() as conn:
            table_exists = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'papers'"
            ).fetchone()
            if table_exists:
                conn.execute(
                    "UPDATE papers SET status = 'error', error_message = ?, updated_at = ? WHERE id = ?",
                    (str(exc), utc_now(), paper_id),
                )
            conn.commit()


def ensure_paper_exists(paper_id: str) -> None:
    with get_connection() as conn:
        row = conn.execute("SELECT id FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if not row:
            raise PaperNotFoundError(paper_id)


def list_papers() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                p.id,
                p.title,
                p.authors,
                p.original_filename,
                p.status,
                p.translation_status,
                p.error_message,
                p.created_at,
                p.updated_at,
                COUNT(par.id) AS paragraph_count,
                COALESCE(SUM(CASE WHEN par.translated_text != '' THEN 1 ELSE 0 END), 0) AS translated_paragraphs
            FROM papers p
            LEFT JOIN paragraphs par ON par.paper_id = p.id
            GROUP BY p.id
            ORDER BY p.created_at DESC
            """
        ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            payload = dict(row)
            overview = _paper_translation_overview(conn, payload["id"])
            payload["translation_overview"] = overview
            results.append(payload)
    return results


def get_paper_detail(paper_id: str) -> dict[str, Any]:
    with get_connection() as conn:
        paper = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if not paper:
            raise PaperNotFoundError(paper_id)
        paragraphs = conn.execute(
            "SELECT * FROM paragraphs WHERE paper_id = ? ORDER BY paragraph_index ASC",
            (paper_id,),
        ).fetchall()
        glossary = conn.execute(
            "SELECT * FROM glossary_terms WHERE paper_id = ? ORDER BY term COLLATE NOCASE ASC",
            (paper_id,),
        ).fetchall()
        overview = _paper_translation_overview(conn, paper_id)
    result = dict(paper)
    result["translation_overview"] = overview
    result["paragraphs"] = [
        {
            **dict(row),
            "translation_label": _paragraph_translation_label(row),
        }
        for row in paragraphs
    ]
    result["glossary"] = [_paper_glossary_payload(row) for row in glossary]
    return result


def get_paper_pdf_path(paper_id: str) -> Path:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT stored_pdf_path FROM papers WHERE id = ?",
            (paper_id,),
        ).fetchone()
    if not row:
        raise PaperNotFoundError(paper_id)
    return Path(str(row["stored_pdf_path"]))


def update_glossary_term(
    glossary_term_id: str,
    translation: str,
    explanation: str,
    is_locked: bool,
) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM glossary_terms WHERE id = ?",
            (glossary_term_id,),
        ).fetchone()
        if not row:
            raise GlossaryTermNotFoundError(glossary_term_id)
        now = utc_now()
        conn.execute(
            """
            UPDATE glossary_terms
            SET translation = ?, explanation = ?, is_locked = ?, is_user_edited = 1, updated_at = ?
            WHERE id = ?
            """,
            (translation.strip(), explanation.strip(), int(is_locked), now, glossary_term_id),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM glossary_terms WHERE id = ?",
            (glossary_term_id,),
        ).fetchone()
    return _paper_glossary_payload(updated)


def update_global_glossary_term(
    global_term_id: str,
    translation: str,
    explanation: str,
) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM global_glossary_terms WHERE id = ?",
            (global_term_id,),
        ).fetchone()
        if not row:
            raise GlobalGlossaryTermNotFoundError(global_term_id)
        now = utc_now()
        conn.execute(
            """
            UPDATE global_glossary_terms
            SET translation = ?, explanation = ?, updated_at = ?
            WHERE id = ?
            """,
            (translation.strip(), explanation.strip(), now, global_term_id),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM global_glossary_terms WHERE id = ?",
            (global_term_id,),
        ).fetchone()
    return _global_glossary_payload(updated)


def delete_global_glossary_term(global_term_id: str) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM global_glossary_terms WHERE id = ?",
            (global_term_id,),
        ).fetchone()
        if not row:
            raise GlobalGlossaryTermNotFoundError(global_term_id)
        payload = _global_glossary_payload(row)
        conn.execute(
            "DELETE FROM global_glossary_terms WHERE id = ?",
            (global_term_id,),
        )
        conn.commit()
    return {
        "deleted": True,
        "global_term_id": global_term_id,
        "term": payload["term"],
        "global_library_count": len(list_global_glossary_terms()),
    }


def export_paper_glossary(paper_id: str) -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM glossary_terms WHERE paper_id = ? ORDER BY term COLLATE NOCASE ASC",
            (paper_id,),
        ).fetchall()
        paper = conn.execute(
            "SELECT title, original_filename FROM papers WHERE id = ?",
            (paper_id,),
        ).fetchone()
    return {
        "paper_id": paper_id,
        "paper_title": paper["title"] or paper["original_filename"],
        "terms": [_paper_glossary_payload(row) for row in rows],
    }


def export_locked_terms_to_global_library(paper_id: str) -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    now = utc_now()
    exported_count = 0
    with get_connection() as conn:
        locked_terms = conn.execute(
            "SELECT * FROM glossary_terms WHERE paper_id = ? AND is_locked = 1 ORDER BY term COLLATE NOCASE ASC",
            (paper_id,),
        ).fetchall()
        for row in locked_terms:
            item = _paper_glossary_payload(row)
            existing = conn.execute(
                "SELECT * FROM global_glossary_terms WHERE term = ?",
                (item["term"],),
            ).fetchone()
            source_term_ids = sorted(
                {
                    *(json.loads(existing["source_term_ids"] or "[]") if existing else []),
                    item["id"],
                }
            )
            source_paper_ids = sorted(
                {
                    *(json.loads(existing["source_paper_ids"] or "[]") if existing else []),
                    paper_id,
                }
            )
            if existing:
                conn.execute(
                    """
                    UPDATE global_glossary_terms
                    SET translation = ?, explanation = ?, source_term_ids = ?, source_paper_ids = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        item["translation"],
                        item["explanation"],
                        json.dumps(source_term_ids, ensure_ascii=False),
                        json.dumps(source_paper_ids, ensure_ascii=False),
                        now,
                        existing["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO global_glossary_terms (
                        id, term, translation, explanation, source_term_ids, source_paper_ids, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        item["term"],
                        item["translation"],
                        item["explanation"],
                        json.dumps(source_term_ids, ensure_ascii=False),
                        json.dumps(source_paper_ids, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
            exported_count += 1
        conn.commit()
    return {
        "paper_id": paper_id,
        "exported_count": exported_count,
        "global_library_count": len(list_global_glossary_terms()),
    }


def preview_apply_global_glossary_to_paper(paper_id: str, force: bool = False) -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    with get_connection() as conn:
        global_rows = conn.execute(
            "SELECT * FROM global_glossary_terms ORDER BY term COLLATE NOCASE ASC"
        ).fetchall()
        paper_rows = conn.execute(
            "SELECT * FROM glossary_terms WHERE paper_id = ?",
            (paper_id,),
        ).fetchall()

    paper_terms_by_key = {
        _normalize_term_key(row["term"]): _paper_glossary_payload(row)
        for row in paper_rows
    }

    results: list[dict[str, Any]] = []
    to_insert_count = 0
    to_update_count = 0
    to_force_update_count = 0
    skipped_count = 0

    for row in global_rows:
        global_term = _global_glossary_payload(row)
        existing = paper_terms_by_key.get(_normalize_term_key(global_term["term"]))
        if not existing:
            action = "insert"
            reason = "missing_in_paper"
            to_insert_count += 1
        elif existing["is_locked"] and not force:
            action = "skip"
            reason = "paper_locked_term_exists"
            skipped_count += 1
        elif existing["is_locked"] and force:
            action = "force_update"
            reason = "paper_locked_term_will_be_overwritten"
            to_force_update_count += 1
        else:
            action = "update"
            reason = "paper_term_will_be_updated"
            to_update_count += 1

        results.append(
            {
                "global_term_id": global_term["id"],
                "term": global_term["term"],
                "translation": global_term["translation"],
                "explanation": global_term["explanation"],
                "action": action,
                "reason": reason,
                "existing_term": existing,
            }
        )

    return {
        "paper_id": paper_id,
        "force": force,
        "global_library_count": len(results),
        "to_insert_count": to_insert_count,
        "to_update_count": to_update_count,
        "to_force_update_count": to_force_update_count,
        "skipped_count": skipped_count,
        "results": results,
    }


def import_global_term_to_paper(paper_id: str, global_term_id: str, force: bool = False) -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    now = utc_now()
    with get_connection() as conn:
        global_row = conn.execute(
            "SELECT * FROM global_glossary_terms WHERE id = ?",
            (global_term_id,),
        ).fetchone()
        if not global_row:
            raise GlobalGlossaryTermNotFoundError(global_term_id)
        existing = conn.execute(
            "SELECT * FROM glossary_terms WHERE paper_id = ? AND term = ?",
            (paper_id, global_row["term"]),
        ).fetchone()
        if existing and bool(existing["is_locked"]) and not force:
            return {
                "paper_id": paper_id,
                "global_term_id": global_term_id,
                "imported": False,
                "skipped_reason": "paper_locked_term_exists",
                "term": _paper_glossary_payload(existing),
            }
        if existing:
            conn.execute(
                """
                UPDATE glossary_terms
                SET translation = ?, explanation = ?, is_locked = 1, updated_at = ?
                WHERE id = ?
                """,
                (
                    global_row["translation"],
                    global_row["explanation"],
                    now,
                    existing["id"],
                ),
            )
            term_id = existing["id"]
        else:
            term_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO glossary_terms (
                    id, paper_id, term, translation, explanation, is_locked, is_user_edited,
                    source_paragraph_ids, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 1, 0, '[]', ?, ?)
                """,
                (
                    term_id,
                    paper_id,
                    global_row["term"],
                    global_row["translation"],
                    global_row["explanation"],
                    now,
                    now,
                ),
            )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM glossary_terms WHERE id = ?",
            (term_id,),
        ).fetchone()
    return {
        "paper_id": paper_id,
        "global_term_id": global_term_id,
        "imported": True,
        "skipped_reason": None,
        "term": _paper_glossary_payload(updated),
    }


def apply_global_glossary_to_paper(paper_id: str, force: bool = False) -> dict[str, Any]:
    preview = preview_apply_global_glossary_to_paper(paper_id, force=force)
    imported_count = 0
    skipped_count = 0
    for item in preview["results"]:
        result = import_global_term_to_paper(paper_id, item["global_term_id"], force=force)
        if result["imported"]:
            imported_count += 1
        else:
            skipped_count += 1
    return {
        "paper_id": paper_id,
        "force": force,
        "imported_count": imported_count,
        "skipped_count": skipped_count,
        "global_library_count": preview["global_library_count"],
        "preview": preview,
    }


def translate_paper(paper_id: str, force: bool = False) -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")

    with get_connection() as conn:
        conn.execute(
            "UPDATE papers SET translation_status = 'processing', updated_at = ? WHERE id = ?",
            (utc_now(), paper_id),
        )
        if force:
            conn.execute(
                "UPDATE paragraphs SET translated_text = '', translation_status = 'pending', updated_at = ? WHERE paper_id = ?",
                (utc_now(), paper_id),
            )
            conn.execute(
                "DELETE FROM glossary_terms WHERE paper_id = ? AND is_locked = 0",
                (paper_id,),
            )
            _rebuild_paragraphs_fts(conn, paper_id)
        paragraphs = conn.execute(
            "SELECT id, original_text FROM paragraphs WHERE paper_id = ? AND (translated_text = '' OR translation_status != 'done') ORDER BY paragraph_index ASC",
            (paper_id,),
        ).fetchall()
        locked_terms = _locked_glossary_terms(conn, paper_id)
        conn.commit()

    if not paragraphs:
        glossary_count = 0
        with get_connection() as conn:
            glossary_row = conn.execute(
                "SELECT COUNT(*) AS glossary_count FROM glossary_terms WHERE paper_id = ?",
                (paper_id,),
            ).fetchone()
            paragraph_row = conn.execute(
                "SELECT COUNT(*) AS paragraph_count FROM paragraphs WHERE paper_id = ?",
                (paper_id,),
            ).fetchone()
            glossary_count = int(glossary_row["glossary_count"] or 0)
            paragraph_count = int(paragraph_row["paragraph_count"] or 0)
        if glossary_count == 0 and paragraph_count > 0:
            glossary_count = refresh_glossary(paper_id)
        with get_connection() as conn:
            status = _sync_paper_translation_status(conn, paper_id)
            overview = _paper_translation_overview(conn, paper_id)
            conn.commit()
        return {"translated": 0, "glossary_terms": glossary_count, "translation_status": status, "translation_overview": overview}

    translated_count = 0
    for index in range(0, len(paragraphs), 6):
        batch_rows = paragraphs[index : index + 6]
        batch_payload = [{"id": row["id"], "text": row["original_text"]} for row in batch_rows]
        translations = translate_paragraph_batch(batch_payload, glossary_terms=locked_terms)
        translation_map = {item["id"]: item["translation"] for item in translations}
        with get_connection() as conn:
            for row in batch_rows:
                translation = translation_map.get(row["id"], "")
                if not translation:
                    continue
                translated_count += 1
                now = utc_now()
                conn.execute(
                    "UPDATE paragraphs SET translated_text = ?, translation_status = 'done', updated_at = ? WHERE id = ?",
                    (translation, now, row["id"]),
                )
            conn.commit()
    with get_connection() as conn:
        _rebuild_paragraphs_fts(conn, paper_id)
        conn.commit()

    glossary_count = refresh_glossary(paper_id)
    with get_connection() as conn:
        status = _sync_paper_translation_status(conn, paper_id)
        overview = _paper_translation_overview(conn, paper_id)
        conn.commit()
    return {
        "translated": translated_count,
        "glossary_terms": glossary_count,
        "translation_status": status,
        "translation_overview": overview,
    }


def translate_paragraph(paragraph_id: str) -> dict[str, Any]:
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id, paper_id, section_title, original_text FROM paragraphs WHERE id = ?",
            (paragraph_id,),
        ).fetchone()
        if not row:
            raise PaperNotFoundError(paragraph_id)
        locked_terms = _locked_glossary_terms(conn, row["paper_id"])
        payload = [{"id": row["id"], "text": row["original_text"]}]
        cache_key = cache_key_for_translation_batch(payload, glossary_terms=locked_terms)
    started_at = time.perf_counter()
    try:
        translation = translate_paragraph_batch(
            payload,
            glossary_terms=locked_terms,
        )[0]["translation"]
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    with get_connection() as conn:
        now = utc_now()
        conn.execute(
            "UPDATE paragraphs SET translated_text = ?, translation_status = 'done', updated_at = ? WHERE id = ?",
            (translation, now, paragraph_id),
        )
        _rebuild_paragraphs_fts(conn, row["paper_id"])
        paper_status = _sync_paper_translation_status(conn, row["paper_id"])
        overview = _paper_translation_overview(conn, row["paper_id"])
        conn.commit()
    return {
        "paragraph_id": paragraph_id,
        "paper_id": row["paper_id"],
        "translation": translation,
        "paragraph_translation_status": "translated",
        "paper_translation_status": paper_status,
        "translation_overview": overview,
        "glossary_terms": None,
        "llm_step": _llm_step_meta("translate_paragraph", cache_key, started_at),
    }


def refresh_glossary(paper_id: str) -> int:
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, original_text, translated_text FROM paragraphs WHERE paper_id = ? ORDER BY paragraph_index ASC",
            (paper_id,),
        ).fetchall()
        locked_terms = _locked_glossary_terms(conn, paper_id)
        existing_rows = conn.execute(
            "SELECT * FROM glossary_terms WHERE paper_id = ?",
            (paper_id,),
        ).fetchall()
    chunks: list[list[dict[str, Any]]] = []
    chunk_size = settings.glossary_chunk_size
    current: list[dict[str, Any]] = []
    for row in rows:
        current.append(
            {
                "id": row["id"],
                "text": row["original_text"],
                "translation": row["translated_text"],
            }
        )
        if len(current) >= chunk_size:
            chunks.append(current)
            current = []
    if current:
        chunks.append(current)

    merged: dict[str, dict[str, Any]] = {}
    existing_by_key = {dict(row)["term"].strip().lower(): dict(row) for row in existing_rows}
    for chunk in chunks:
        for item in extract_glossary_entries(chunk, locked_terms=locked_terms):
            key = item["term"].strip().lower()
            existing = existing_by_key.get(key)
            if existing and existing.get("is_locked"):
                merged[key] = {
                    "term": existing["term"].strip(),
                    "translation": existing["translation"].strip(),
                    "explanation": (existing.get("explanation") or "").strip(),
                    "paragraph_ids": sorted({*json.loads(existing.get("source_paragraph_ids") or "[]"), *item.get("paragraph_ids", [])}),
                    "is_locked": 1,
                    "is_user_edited": existing.get("is_user_edited", 0),
                    "id": existing["id"],
                }
                continue
            if existing and existing.get("is_user_edited"):
                merged[key] = {
                    "term": existing["term"].strip(),
                    "translation": existing["translation"].strip(),
                    "explanation": (existing.get("explanation") or item.get("explanation", "")).strip(),
                    "paragraph_ids": sorted({*json.loads(existing.get("source_paragraph_ids") or "[]"), *item.get("paragraph_ids", [])}),
                    "is_locked": int(existing.get("is_locked", 0)),
                    "is_user_edited": 1,
                    "id": existing["id"],
                }
                continue
            if key not in merged:
                merged[key] = {
                    "term": item["term"].strip(),
                    "translation": item["translation"].strip(),
                    "explanation": item.get("explanation", "").strip(),
                    "paragraph_ids": list(item.get("paragraph_ids", [])),
                    "is_locked": int(existing.get("is_locked", 0)) if existing else 0,
                    "is_user_edited": int(existing.get("is_user_edited", 0)) if existing else 0,
                    "id": existing["id"] if existing else str(uuid.uuid4()),
                }
                continue
            current_entry = merged[key]
            current_entry["paragraph_ids"] = sorted(
                {*(current_entry["paragraph_ids"]), *item.get("paragraph_ids", [])}
            )
            if not current_entry["explanation"] and item.get("explanation"):
                current_entry["explanation"] = item["explanation"].strip()

    for key, existing in existing_by_key.items():
        if int(existing.get("is_locked", 0)) and key not in merged:
            merged[key] = {
                "term": existing["term"].strip(),
                "translation": existing["translation"].strip(),
                "explanation": (existing.get("explanation") or "").strip(),
                "paragraph_ids": json.loads(existing.get("source_paragraph_ids") or "[]"),
                "is_locked": 1,
                "is_user_edited": int(existing.get("is_user_edited", 0)),
                "id": existing["id"],
            }

    now = utc_now()
    with get_connection() as conn:
        conn.execute("DELETE FROM glossary_terms WHERE paper_id = ?", (paper_id,))
        for entry in merged.values():
            conn.execute(
                """
                INSERT INTO glossary_terms (
                    id, paper_id, term, translation, explanation, is_locked, is_user_edited,
                    source_paragraph_ids, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["id"],
                    paper_id,
                    entry["term"],
                    entry["translation"],
                    entry["explanation"],
                    int(entry["is_locked"]),
                    int(entry["is_user_edited"]),
                    json.dumps(entry["paragraph_ids"], ensure_ascii=False),
                    now,
                    now,
                ),
            )
        conn.commit()
    return len(merged)


def refresh_glossary_step(paper_id: str) -> dict[str, Any]:
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, original_text, translated_text FROM paragraphs WHERE paper_id = ? ORDER BY paragraph_index ASC",
            (paper_id,),
        ).fetchall()
        locked_terms = _locked_glossary_terms(conn, paper_id)
    current = [
        {
            "id": row["id"],
            "text": row["original_text"],
            "translation": row["translated_text"],
        }
        for row in rows[: settings.glossary_chunk_size]
    ]
    cache_key = cache_key_for_glossary_extraction(current, locked_terms=locked_terms) if current else ""
    started_at = time.perf_counter()
    try:
        glossary_count = refresh_glossary(paper_id)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    return {
        "paper_id": paper_id,
        "glossary_terms": glossary_count,
        "llm_step": _llm_step_meta("refresh_glossary", cache_key, started_at) if cache_key else None,
    }


def translate_selected_text(text: str, paper_id: str | None = None) -> dict[str, Any]:
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")
    glossary_terms = []
    if paper_id:
        with get_connection() as conn:
            glossary_terms = _locked_glossary_terms(conn, paper_id)
    cache_key = cache_key_for_selected_text_translation(text, glossary_terms=glossary_terms)
    cache_hit_expected = _llm_cache_has(cache_key)
    started_at = time.perf_counter()
    try:
        translation = translate_selected_text_plain(text, glossary_terms=glossary_terms)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    return {
        "selected_text": text,
        "translation": translation,
        "llm_step": _llm_step_meta("translate_selected_text", cache_key, started_at, cache_hit_expected=cache_hit_expected),
    }


def explain_selected_text(text: str, paper_title: str = "") -> dict[str, Any]:
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")
    cache_key = cache_key_for_text_explanation(text, paper_title=paper_title)
    cache_hit_expected = _llm_cache_has(cache_key)
    started_at = time.perf_counter()
    try:
        payload = explain_selected_text_payload(text, paper_title=paper_title)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    return {
        "selected_text": text,
        "explanation": str(payload.get("explanation", "")).strip(),
        "key_points": payload.get("key_points", []) if isinstance(payload.get("key_points", []), list) else [],
        "answer_language": str(payload.get("answer_language", "zh-CN")).strip() or "zh-CN",
        "llm_step": _llm_step_meta("explain_selected_text", cache_key, started_at, cache_hit_expected=cache_hit_expected),
    }


def review_selected_text_translation(source_text: str, user_translation: str, paper_id: str | None = None) -> dict[str, Any]:
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")
    glossary_terms = []
    if paper_id:
        with get_connection() as conn:
            glossary_terms = _locked_glossary_terms(conn, paper_id)
    cache_key = cache_key_for_review(
        source_text=source_text,
        reference_translation="",
        user_translation=user_translation,
        glossary_terms=glossary_terms,
    )
    started_at = time.perf_counter()
    try:
        result = llm_review_translation(
            source_text=source_text,
            reference_translation="",
            user_translation=user_translation,
            glossary_terms=glossary_terms,
        )
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    result["llm_step"] = _llm_step_meta("review_selected_text_translation", cache_key, started_at)
    result["selected_text"] = source_text
    return result


def answer_question(paper_id: str, question: str, top_k: int = 6) -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    query = build_match_query(question)
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                p.id,
                p.section_title,
                p.page_number,
                p.original_text,
                p.translated_text,
                bm25(paragraphs_fts) AS score
            FROM paragraphs_fts
            JOIN paragraphs p ON p.id = paragraphs_fts.paragraph_id
            WHERE paragraphs_fts.paper_id = ? AND paragraphs_fts MATCH ?
            ORDER BY score
            LIMIT ?
            """,
            (paper_id, query, top_k),
        ).fetchall()
        if len(rows) < top_k:
            fallback_rows = conn.execute(
                "SELECT id, section_title, page_number, original_text, translated_text, 999.0 AS score FROM paragraphs WHERE paper_id = ? ORDER BY paragraph_index ASC LIMIT ?",
                (paper_id, top_k),
            ).fetchall()
            seen_ids = {row["id"] for row in rows}
            merged_rows = list(rows)
            for row in fallback_rows:
                if row["id"] in seen_ids:
                    continue
                merged_rows.append(row)
                if len(merged_rows) >= top_k:
                    break
            rows = merged_rows
        glossary_terms = _locked_glossary_terms(conn, paper_id)

    contexts = [
        {
            "id": row["id"],
            "section_title": row["section_title"],
            "page_number": row["page_number"],
            "original_text": row["original_text"],
            "translated_text": row["translated_text"],
        }
        for row in rows
    ]
    if not llm_client.is_configured():
        return {
            "answer": "DeepSeek 尚未配置，因此当前返回的是基于检索段落的本地回答。请结合下方原文上下文继续判断。",
            "citations": [context["id"] for context in contexts],
            "confidence": "low",
            "answer_language": "zh-CN",
            "contexts": contexts,
            "llm_step": None,
        }

    cache_key = cache_key_for_qa(question, contexts, glossary_terms=glossary_terms)
    started_at = time.perf_counter()
    try:
        answer = llm_answer_question(question, contexts, glossary_terms=glossary_terms)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    answer["contexts"] = contexts
    answer["llm_step"] = _llm_step_meta("paper_qa", cache_key, started_at)
    return answer


def get_paper_references(paper_id: str, enable_network: bool | None = None, limit: int = 30) -> dict[str, Any]:
    paper = get_paper_detail(paper_id)
    return references_response(paper_id, paper["paragraphs"], enable_network=enable_network, limit=limit)


def route_assistant_intent(question: str, intent: str = "auto") -> AssistantIntent:
    explicit = intent.strip().lower() if intent else "auto"
    if explicit in ASSISTANT_INTENTS:
        return explicit
    text = question.strip().lower()
    if re.search(r"参考文献|引用的论文|文中引用|下载链接|download links?|references?|bibliography", text, re.IGNORECASE):
        return "references_lookup"
    if re.search(r"相似(的)?论文|类似(的)?论文|相关(的)?论文|相似(的)?文献|类似(的)?文献|相关研究|类似方向|相似方向|同方向|推荐几篇|related papers?|similar papers?|related work|similar work|literature", text, re.IGNORECASE):
        return "related_papers"
    if re.search(r"帮我搜|搜一下|检索|最新论文|经典论文|这个领域|这个方向|哪些改进|scholarly search|search (?:this )?(?:field|topic)|recent papers?|classic papers?", text, re.IGNORECASE):
        return "external_scholarly_search"
    if re.search(r"总结|概括|主要讲了什么|summary|summari[sz]e|main idea|selected section|选中", text, re.IGNORECASE):
        return "paper_summary"
    if re.search(r"方法是什么|模型结构|怎么做|怎么做的|methodology|explain (?:the )?methods?|what (?:is|are) (?:the )?methods?|approach|model architecture|pipeline", text, re.IGNORECASE):
        return "method_explanation"
    if re.search(r"贡献|不足|局限|限制|优缺点|contribution|limitation|weakness|strength", text, re.IGNORECASE):
        return "contributions_limitations"
    return "ordinary_grounded_qa"


def _paragraph_payload(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "section_title": row["section_title"],
        "page_number": row["page_number"],
        "original_text": row["original_text"],
        "translated_text": row["translated_text"],
    }


def _section_contexts(paper_id: str, patterns: tuple[str, ...], limit: int = 8) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, section_title, page_number, original_text, translated_text FROM paragraphs WHERE paper_id = ? ORDER BY paragraph_index ASC",
            (paper_id,),
        ).fetchall()
    contexts: list[dict[str, Any]] = []
    lowered_patterns = tuple(pattern.lower() for pattern in patterns)
    for row in rows:
        title = str(row["section_title"] or "").lower()
        text = str(row["original_text"] or "").lower()
        if any(pattern in title or pattern in text[:240] for pattern in lowered_patterns):
            contexts.append(_paragraph_payload(row))
            if len(contexts) >= limit:
                break
    if contexts:
        return contexts
    return [_paragraph_payload(row) for row in rows[:limit]]


def _selected_context(selected_text: str) -> list[dict[str, Any]]:
    text = selected_text.strip()
    if not text:
        return []
    return [
        {
            "id": "selected_text",
            "section_title": "当前选中文本",
            "page_number": 0,
            "original_text": text,
            "translated_text": "",
        }
    ]


def _normalize_assistant_mode(mode: str | None) -> AssistantMode:
    candidate = str(mode or "smart").strip().lower()
    return "local" if candidate == "local" else "smart"


def _clean_snippet(value: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= limit:
        return text
    return f"{text[: max(0, limit - 15)].rstrip()} [truncated]"


def _paper_metadata_for_assistant(paper: dict[str, Any]) -> dict[str, Any]:
    paragraphs = paper.get("paragraphs", [])
    abstract = ""
    if isinstance(paragraphs, list):
        for paragraph in paragraphs[:20]:
            if not isinstance(paragraph, dict):
                continue
            section = str(paragraph.get("section_title") or "").lower()
            text = str(paragraph.get("original_text") or "").strip()
            if "abstract" in section and text:
                abstract = _clean_snippet(text, 1800)
                break
    return {
        "paper_id": str(paper.get("id") or ""),
        "title": str(paper.get("title") or paper.get("original_filename") or "").strip(),
        "authors": str(paper.get("authors") or "").strip(),
        "original_filename": str(paper.get("original_filename") or "").strip(),
        "status": str(paper.get("status") or "").strip(),
        "paragraph_count": len(paragraphs) if isinstance(paragraphs, list) else 0,
        "abstract": abstract,
    }


def _assistant_context_payload(row: Any, reason: str = "", max_chars: int = 1400) -> dict[str, Any]:
    payload = _paragraph_payload(row)
    payload["original_text"] = _clean_snippet(payload["original_text"], max_chars)
    payload["translated_text"] = _clean_snippet(payload["translated_text"], max(300, max_chars // 2))
    if reason:
        payload["reason"] = reason
    return payload


def _all_paragraph_rows(paper_id: str) -> list[Any]:
    with get_connection() as conn:
        return conn.execute(
            "SELECT id, section_title, page_number, paragraph_index, original_text, translated_text FROM paragraphs WHERE paper_id = ? ORDER BY paragraph_index ASC",
            (paper_id,),
        ).fetchall()


def _fallback_contexts(paper_id: str, limit: int = 6, max_chars: int = 1400) -> list[dict[str, Any]]:
    return [
        _assistant_context_payload(row, reason="fallback_first_paragraphs", max_chars=max_chars)
        for row in _all_paragraph_rows(paper_id)[: max(1, limit)]
    ]


def _question_contexts(paper_id: str, question: str, limit: int = 8, max_chars: int = 1400) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit or 8), 18))
    query = build_match_query(question)
    rows: list[Any] = []
    with get_connection() as conn:
        try:
            rows = conn.execute(
                """
                SELECT
                    p.id,
                    p.section_title,
                    p.page_number,
                    p.paragraph_index,
                    p.original_text,
                    p.translated_text,
                    bm25(paragraphs_fts) AS score
                FROM paragraphs_fts
                JOIN paragraphs p ON p.id = paragraphs_fts.paragraph_id
                WHERE paragraphs_fts.paper_id = ? AND paragraphs_fts MATCH ?
                ORDER BY score
                LIMIT ?
                """,
                (paper_id, query, safe_limit),
            ).fetchall()
        except Exception:  # noqa: BLE001 - FTS can reject edge-case queries; fallback stays conservative.
            rows = []
    contexts = [
        _assistant_context_payload(row, reason="fts_relevant_to_question", max_chars=max_chars)
        for row in rows
    ]
    if len(contexts) >= safe_limit:
        return contexts
    seen_ids = {context["id"] for context in contexts}
    for fallback in _fallback_contexts(paper_id, limit=safe_limit, max_chars=max_chars):
        if fallback["id"] in seen_ids:
            continue
        contexts.append(fallback)
        seen_ids.add(fallback["id"])
        if len(contexts) >= safe_limit:
            break
    return contexts


def _nearby_question_contexts(paper_id: str, question_contexts: list[dict[str, Any]], limit: int = 4, max_chars: int = 1200) -> list[dict[str, Any]]:
    if not question_contexts:
        return []
    target_ids = [str(context.get("id") or "") for context in question_contexts[:3]]
    if not target_ids:
        return []
    rows = _all_paragraph_rows(paper_id)
    index_by_id = {row["id"]: index for index, row in enumerate(rows)}
    seen = set(target_ids)
    contexts: list[dict[str, Any]] = []
    for paragraph_id in target_ids:
        row_index = index_by_id.get(paragraph_id)
        if row_index is None:
            continue
        for neighbor_index in (row_index - 1, row_index + 1):
            if neighbor_index < 0 or neighbor_index >= len(rows):
                continue
            neighbor = rows[neighbor_index]
            if neighbor["id"] in seen:
                continue
            contexts.append(_assistant_context_payload(neighbor, reason="nearby_retrieved_paragraph", max_chars=max_chars))
            seen.add(neighbor["id"])
            if len(contexts) >= limit:
                return contexts
    return contexts


def _keyword_contexts(
    paper_id: str,
    patterns: tuple[str, ...],
    limit: int = 6,
    max_chars: int = 1400,
    reason: str = "section_or_keyword_match",
) -> list[dict[str, Any]]:
    contexts: list[dict[str, Any]] = []
    lowered_patterns = tuple(pattern.lower() for pattern in patterns)
    for row in _all_paragraph_rows(paper_id):
        title = str(row["section_title"] or "").lower()
        text = str(row["original_text"] or "").lower()
        if any(pattern in title or pattern in text[:900] for pattern in lowered_patterns):
            contexts.append(_assistant_context_payload(row, reason=reason, max_chars=max_chars))
            if len(contexts) >= limit:
                break
    return contexts


def _compact_links(links: list[dict[str, Any]], limit: int = 8) -> list[dict[str, str]]:
    compact: list[dict[str, str]] = []
    for link in links[:limit]:
        if not isinstance(link, dict):
            continue
        url = str(link.get("url") or "").strip()
        if not url:
            continue
        compact.append(
            {
                "label": str(link.get("label") or "").strip(),
                "url": url,
                "type": str(link.get("type") or "").strip(),
                "source": str(link.get("source") or "").strip(),
            }
        )
    return compact


def _compact_reference(item: dict[str, Any]) -> dict[str, Any]:
    links = _compact_links(item.get("links", []) if isinstance(item.get("links", []), list) else [])
    return {
        "raw": _clean_snippet(item.get("raw"), 650),
        "title": _clean_snippet(item.get("title"), 260),
        "authors": [str(author) for author in item.get("authors", [])[:8]] if isinstance(item.get("authors"), list) else [],
        "year": item.get("year") if isinstance(item.get("year"), int) else None,
        "venue": _clean_snippet(item.get("venue"), 180),
        "doi": str(item.get("doi") or "").strip(),
        "arxiv_id": str(item.get("arxiv_id") or "").strip(),
        "url": str(item.get("url") or "").strip(),
        "open_access_url": str(item.get("open_access_url") or "").strip(),
        "links": links,
        "source": str(item.get("source") or "").strip(),
        "message": str(item.get("message") or "").strip(),
    }


def _compact_scholarly_result(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id") or "").strip(),
        "title": _clean_snippet(item.get("title"), 260),
        "authors": [str(author) for author in item.get("authors", [])[:8]] if isinstance(item.get("authors"), list) else [],
        "year": item.get("year") if isinstance(item.get("year"), int) else None,
        "venue": _clean_snippet(item.get("venue"), 180),
        "url": str(item.get("url") or "").strip(),
        "abstract": _clean_snippet(item.get("abstract"), 900),
        "reason": _clean_snippet(item.get("reason"), 400),
        "source": str(item.get("source") or "").strip(),
        "citation_count": item.get("citation_count") if isinstance(item.get("citation_count"), int) else None,
        "doi": str(item.get("doi") or "").strip(),
        "open_access_pdf": str(item.get("open_access_pdf") or "").strip(),
    }


def _legal_link_data_from_sources(
    references: list[dict[str, Any]],
    related_papers: list[dict[str, Any]],
    external_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    links: list[dict[str, Any]] = []
    for reference in references:
        title = reference.get("title") or reference.get("raw") or "reference"
        for link in reference.get("links", []) if isinstance(reference.get("links"), list) else []:
            if not isinstance(link, dict) or not link.get("url"):
                continue
            link_type = str(link.get("type") or "")
            links.append(
                {
                    "item_title": _clean_snippet(title, 240),
                    "url": str(link.get("url") or "").strip(),
                    "label": str(link.get("label") or "").strip(),
                    "type": link_type,
                    "is_legal_pdf": link_type == "pdf",
                    "is_access_page": link_type != "pdf",
                    "source": str(link.get("source") or reference.get("source") or "").strip(),
                    "note": "" if link_type == "pdf" else "这是合法访问入口，不一定是 PDF 下载。",
                }
            )
        if reference.get("doi"):
            doi_url = f"https://doi.org/{reference['doi']}"
            if not any(item.get("url") == doi_url for item in links):
                links.append(
                    {
                        "item_title": _clean_snippet(title, 240),
                        "url": doi_url,
                        "label": "DOI",
                        "type": "doi",
                        "is_legal_pdf": False,
                        "is_access_page": True,
                        "source": "parsed",
                        "note": "这是合法访问入口，不一定是 PDF 下载。",
                    }
                )
    for paper in [*related_papers, *external_results]:
        title = paper.get("title") or "external result"
        if paper.get("open_access_pdf"):
            links.append(
                {
                    "item_title": _clean_snippet(title, 240),
                    "url": str(paper.get("open_access_pdf") or "").strip(),
                    "label": "Open Access PDF",
                    "type": "pdf",
                    "is_legal_pdf": True,
                    "is_access_page": False,
                    "source": str(paper.get("source") or "").strip(),
                    "note": "",
                }
            )
        if paper.get("url"):
            links.append(
                {
                    "item_title": _clean_snippet(title, 240),
                    "url": str(paper.get("url") or "").strip(),
                    "label": "论文记录",
                    "type": "record",
                    "is_legal_pdf": False,
                    "is_access_page": True,
                    "source": str(paper.get("source") or "").strip(),
                    "note": "这是合法访问入口，不一定是 PDF 下载。",
                }
            )
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for link in links:
        url = str(link.get("url") or "")
        if not url or url in seen:
            continue
        seen.add(url)
        deduped.append(link)
    return deduped[:40]


def _dedupe_contexts(contexts: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, Any]]:
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for context in contexts:
        context_id = str(context.get("id") or "")
        if not context_id or context_id in seen:
            continue
        seen.add(context_id)
        deduped.append(context)
        if limit is not None and len(deduped) >= limit:
            break
    return deduped


def _paper_evidence_from_context_pack(context_pack: dict[str, Any], limit: int = 18) -> list[dict[str, Any]]:
    contexts: list[dict[str, Any]] = []
    for key in (
        "selected_text_context",
        "abstract_intro_conclusion",
        "top_relevant_paragraphs",
        "method_context",
        "experiment_context",
        "contribution_context",
        "limitation_context",
        "nearby_paragraphs",
    ):
        value = context_pack.get(key)
        if isinstance(value, list):
            contexts.extend(item for item in value if isinstance(item, dict))
    return _dedupe_contexts(contexts, limit=limit)


def _context_char_count(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(_context_char_count(item) for item in value.values())
    if isinstance(value, list):
        return sum(_context_char_count(item) for item in value)
    return 0


def _budget_context_list(items: list[dict[str, Any]], max_items: int, max_chars_per_context: int, remaining_budget: int) -> tuple[list[dict[str, Any]], int, int]:
    kept: list[dict[str, Any]] = []
    dropped = 0
    budget = max(0, remaining_budget)
    for item in items[:max_items]:
        copied = dict(item)
        if "original_text" in copied:
            copied["original_text"] = _clean_snippet(copied["original_text"], max_chars_per_context)
        if "translated_text" in copied:
            copied["translated_text"] = _clean_snippet(copied["translated_text"], max(300, max_chars_per_context // 2))
        item_chars = _context_char_count(copied)
        if kept and item_chars > budget:
            dropped += 1
            continue
        kept.append(copied)
        budget -= min(item_chars, budget)
        if budget <= 0:
            dropped += 1
            break
    if len(items) > max_items:
        dropped += len(items) - max_items
    return kept, budget, dropped


def build_assistant_context_pack(
    paper_id: str,
    question: str,
    intent: AssistantIntent,
    selected_text: str = "",
    limit: int = 8,
    *,
    paper_metadata: dict[str, Any] | None = None,
    locked_glossary: list[dict[str, Any]] | None = None,
    references: list[dict[str, Any]] | None = None,
    related_papers: list[dict[str, Any]] | None = None,
    external_results: list[dict[str, Any]] | None = None,
    legal_links: list[dict[str, Any]] | None = None,
    source_messages: list[str] | None = None,
) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 8), 12))
    max_chars_per_context = 1600 if intent in {"paper_summary", "method_explanation", "contributions_limitations"} else 1200
    total_budget = 28000
    selected = _clean_snippet(selected_text, 4000)
    selected_context = _selected_context(selected)
    if selected_context:
        selected_context[0]["reason"] = "user_selected_pdf_text"

    top_relevant = _question_contexts(paper_id, question, limit=max(safe_limit, 8), max_chars=max_chars_per_context)
    nearby = _nearby_question_contexts(paper_id, top_relevant, limit=4, max_chars=1000)
    abstract_intro_conclusion = _keyword_contexts(
        paper_id,
        ("abstract", "introduction", "conclusion", "discussion"),
        limit=8,
        max_chars=max_chars_per_context,
        reason="abstract_intro_conclusion",
    )
    method_context: list[dict[str, Any]] = []
    experiment_context: list[dict[str, Any]] = []
    contribution_context: list[dict[str, Any]] = []
    limitation_context: list[dict[str, Any]] = []

    if intent in {"paper_summary", "method_explanation", "ordinary_grounded_qa"}:
        method_context = _keyword_contexts(
            paper_id,
            ("method", "methods", "methodology", "approach", "model", "framework", "pipeline", "algorithm", "formulation", "equation", "objective"),
            limit=8 if intent == "method_explanation" else 5,
            max_chars=max_chars_per_context,
            reason="method_or_algorithm_context",
        )
    if intent in {"paper_summary", "contributions_limitations", "ordinary_grounded_qa"}:
        experiment_context = _keyword_contexts(
            paper_id,
            ("experiment", "experimental", "result", "evaluation", "dataset", "benchmark", "ablation", "table", "figure"),
            limit=6,
            max_chars=max_chars_per_context,
            reason="experiment_or_result_context",
        )
    if intent in {"paper_summary", "contributions_limitations", "related_papers", "external_scholarly_search"}:
        contribution_context = _keyword_contexts(
            paper_id,
            ("contribution", "we propose", "we present", "we introduce", "we show", "our contributions", "novel"),
            limit=6,
            max_chars=max_chars_per_context,
            reason="contribution_context",
        )
    if intent in {"paper_summary", "contributions_limitations", "ordinary_grounded_qa"}:
        limitation_context = _keyword_contexts(
            paper_id,
            ("limitation", "limitations", "future work", "discussion", "weakness", "threat"),
            limit=5,
            max_chars=max_chars_per_context,
            reason="limitation_or_future_work_context",
        )

    reference_context = []
    if intent == "references_lookup":
        reference_context = _keyword_contexts(
            paper_id,
            ("references", "bibliography", "works cited", "literature cited"),
            limit=6,
            max_chars=max_chars_per_context,
            reason="references_section_context",
        )

    remaining_budget = total_budget
    dropped_total = 0
    lists_to_budget = {
        "selected_text_context": selected_context,
        "abstract_intro_conclusion": abstract_intro_conclusion,
        "top_relevant_paragraphs": top_relevant,
        "nearby_paragraphs": nearby,
        "method_context": method_context,
        "experiment_context": experiment_context,
        "contribution_context": contribution_context,
        "limitation_context": limitation_context,
        "reference_section_context": reference_context,
    }
    budgeted: dict[str, list[dict[str, Any]]] = {}
    max_items_by_key = {
        "selected_text_context": 1,
        "abstract_intro_conclusion": 8,
        "top_relevant_paragraphs": 10 if intent == "ordinary_grounded_qa" else 8,
        "nearby_paragraphs": 4,
        "method_context": 8,
        "experiment_context": 6,
        "contribution_context": 6,
        "limitation_context": 5,
        "reference_section_context": 6,
    }
    for key, items in lists_to_budget.items():
        kept, remaining_budget, dropped = _budget_context_list(
            _dedupe_contexts(items),
            max_items=max_items_by_key.get(key, 6),
            max_chars_per_context=max_chars_per_context,
            remaining_budget=remaining_budget,
        )
        budgeted[key] = kept
        dropped_total += dropped

    compact_references = [_compact_reference(item) for item in (references or [])[:20]]
    compact_related = [_compact_scholarly_result(item) for item in (related_papers or [])[:12]]
    compact_external = [_compact_scholarly_result(item) for item in (external_results or [])[:12]]
    compact_glossary = [
        {
            "term": str(item.get("term") or "").strip(),
            "translation": str(item.get("translation") or "").strip(),
            "explanation": _clean_snippet(item.get("explanation"), 240),
        }
        for item in (locked_glossary or [])[:40]
        if str(item.get("term") or "").strip()
    ]
    pack = {
        "paper_metadata": paper_metadata or {},
        "selected_text": selected,
        **budgeted,
        "references": compact_references,
        "legal_links": (legal_links or [])[:40],
        "related_papers": compact_related,
        "external_results": compact_external,
        "locked_glossary": compact_glossary,
        "source_messages": source_messages or [],
        "context_budget": {
            "max_paper_contexts": 18,
            "max_chars_per_context": max_chars_per_context,
            "total_context_chars": total_budget,
            "dropped_context_count": dropped_total,
            "budget_exhausted": remaining_budget <= 0,
            "limitation_note": "部分上下文因预算限制被省略。" if dropped_total else "",
        },
    }
    return pack


def _local_context_answer(intent: AssistantIntent, contexts: list[dict[str, Any]], paper: dict[str, Any]) -> dict[str, Any]:
    title = paper.get("title") or paper.get("original_filename") or "当前论文"
    if intent == "paper_summary":
        lead = f"本地摘要：{title} 的生成式整合总结需要配置 DeepSeek；当前先给出可核查的论文片段线索。"
    elif intent == "method_explanation":
        lead = "本地方法解释：DeepSeek 未配置，当前列出方法相关段落，避免编造流程细节。"
    elif intent == "contributions_limitations":
        lead = "本地贡献与不足梳理：DeepSeek 未配置，当前只基于可检索段落提示可能位置，不扩展未出现的信息。"
    else:
        lead = "DeepSeek 尚未配置，因此当前返回的是基于检索段落的本地回答。请结合下方原文上下文继续判断。"
    evidence_lines = []
    for context in contexts[:5]:
        section = context.get("section_title") or "正文"
        page = context.get("page_number") or "-"
        snippet = str(context.get("original_text") or "")[:220]
        evidence_lines.append(f"- {section} p.{page}：{snippet}")
    answer = lead
    if evidence_lines:
        answer = f"{lead}\n" + "\n".join(evidence_lines)
    return {
        "answer": answer,
        "citations": [context["id"] for context in contexts],
        "confidence": "low",
        "answer_language": "zh-CN",
        "contexts": contexts,
        "llm_step": None,
    }


def _assistant_answer_with_sections(answer: str, heading: str = "论文内证据") -> str:
    if not answer.strip():
        return answer
    if "论文内证据" in answer or "外部检索结果" in answer:
        return answer
    return f"{answer.strip()}\n\n{heading}：见下方证据卡片。"


def _assistant_question_for_intent(intent: AssistantIntent, question: str, selected_text: str) -> str:
    if intent == "paper_summary":
        target = "当前选中文本" if selected_text.strip() else "整篇论文"
        return f"请用简体中文总结{target}。要求覆盖研究问题、方法、主要发现、贡献和局限；只依据给定上下文。用户原问题：{question}"
    if intent == "method_explanation":
        return f"请用简体中文解释这篇论文的方法、模型结构或实验流程；只依据给定上下文，不足之处要说明。用户原问题：{question}"
    if intent == "contributions_limitations":
        return f"请用简体中文列出这篇论文的贡献、创新点、局限和可能不足；只依据给定上下文，不要猜测。用户原问题：{question}"
    return question


def _paper_search_topic(paper: dict[str, Any], question: str) -> str:
    cleaned_question = re.sub(
        r"帮我|请|搜一下|搜索|检索|这个领域|这个方向|最新论文|相关论文|相似论文|有哪些|哪些|scholarly search|search|recent papers?|related papers?|similar papers?",
        " ",
        question,
        flags=re.IGNORECASE,
    )
    cleaned_question = re.sub(r"\s+", " ", cleaned_question).strip(" ：:，,。.?")
    if len(cleaned_question.split()) >= 2 and len(cleaned_question) >= 8:
        return cleaned_question

    title = str(paper.get("title") or "").strip()
    if title and title.lower() != "untitled paper":
        return title

    paragraphs = paper.get("paragraphs", [])
    if isinstance(paragraphs, list):
        for paragraph in paragraphs[:12]:
            if not isinstance(paragraph, dict):
                continue
            section = str(paragraph.get("section_title") or "").lower()
            text = str(paragraph.get("original_text") or "").strip()
            if "abstract" in section and len(text) > 80:
                return text[:320]
    return question


def _answer_assistant_contextual(
    paper_id: str,
    question: str,
    intent: AssistantIntent,
    selected_text: str = "",
) -> dict[str, Any]:
    paper = get_paper_detail(paper_id)
    contexts = _selected_context(selected_text)
    if not contexts:
        if intent == "paper_summary":
            contexts = _section_contexts(paper_id, ("abstract", "introduction", "conclusion", "discussion", "limitations"), limit=10)
        elif intent == "method_explanation":
            contexts = _section_contexts(paper_id, ("method", "methods", "methodology", "approach", "model", "framework", "pipeline", "formulation"), limit=10)
        elif intent == "contributions_limitations":
            contexts = _section_contexts(paper_id, ("contribution", "limitation", "discussion", "conclusion", "future work", "we propose", "we present"), limit=10)
        else:
            return answer_question(paper_id, question, top_k=6)
    if not llm_client.is_configured():
        return _local_context_answer(intent, contexts, paper)
    glossary_terms: list[dict[str, Any]] = []
    with get_connection() as conn:
        glossary_terms = _locked_glossary_terms(conn, paper_id)
    routed_question = _assistant_question_for_intent(intent, question, selected_text)
    cache_key = cache_key_for_qa(routed_question, contexts, glossary_terms=glossary_terms)
    started_at = time.perf_counter()
    try:
        answer = llm_answer_question(routed_question, contexts, glossary_terms=glossary_terms)
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    answer["contexts"] = contexts
    answer["llm_step"] = _llm_step_meta(f"paper_assistant_{intent}", cache_key, started_at)
    return answer


def _legal_link_counts(items: list[dict[str, Any]]) -> tuple[int, int]:
    pdf_count = 0
    link_count = 0
    for item in items:
        has_pdf = bool(item.get("open_access_url"))
        has_link = bool(item.get("url") or item.get("doi") or item.get("open_access_url"))
        links = item.get("links", [])
        if isinstance(links, list):
            has_link = has_link or any(isinstance(link, dict) and bool(link.get("url")) for link in links)
            has_pdf = has_pdf or any(isinstance(link, dict) and link.get("type") == "pdf" and bool(link.get("url")) for link in links)
        if has_pdf:
            pdf_count += 1
        if has_link:
            link_count += 1
    return pdf_count, link_count


def _assistant_external_needed(intent: AssistantIntent) -> bool:
    return intent in {"references_lookup", "related_papers", "external_scholarly_search"}


def _base_assistant_response(
    *,
    intent: AssistantIntent,
    answer: str,
    confidence: str,
    evidence: list[dict[str, Any]] | None = None,
    references: list[dict[str, Any]] | None = None,
    related_papers: list[dict[str, Any]] | None = None,
    external_results: list[dict[str, Any]] | None = None,
    message: str = "",
    llm_step: dict[str, Any] | None = None,
    source: str = "local",
    duration_seconds: float | None = None,
    cached: bool = False,
    mode: AssistantMode = "smart",
    used_llm: bool = False,
    fallback_available: bool = False,
    paper_evidence: list[dict[str, Any]] | None = None,
    external_evidence: list[dict[str, Any]] | None = None,
    limitations: str = "",
    suggested_next_questions: list[str] | None = None,
    legal_links: list[dict[str, Any]] | None = None,
    context_pack: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "intent": intent,
        "mode": mode,
        "answer": answer,
        "confidence": confidence if confidence in {"high", "medium", "low"} else "low",
        "evidence": evidence or [],
        "paper_evidence": paper_evidence or [],
        "external_evidence": external_evidence or [],
        "references": references or [],
        "related_papers": related_papers or [],
        "external_results": external_results or [],
        "legal_links": legal_links or [],
        "limitations": limitations,
        "suggested_next_questions": suggested_next_questions or [],
        "message": message,
        "used_llm": used_llm,
        "llm_step": llm_step,
        "source": source,
        "duration_seconds": duration_seconds,
        "cached": cached,
        "fallback_available": fallback_available,
        "context_pack": context_pack,
    }


def _local_assistant_response(
    paper_id: str,
    question: str,
    intent: AssistantIntent,
    selected_text: str,
    limit: int,
    *,
    smart_missing_key: bool = False,
) -> dict[str, Any]:
    safe_limit = max(1, min(int(limit or 8), 12))
    evidence: list[dict[str, Any]] = []
    references: list[dict[str, Any]] = []
    related_papers: list[dict[str, Any]] = []
    external_results: list[dict[str, Any]] = []
    legal_links: list[dict[str, Any]] = []
    message = SMART_ASSISTANT_KEY_MISSING_MESSAGE if smart_missing_key else ""
    source_result: dict[str, Any] | None = None
    paper = get_paper_detail(paper_id)
    answer = ""
    confidence = "low"
    source = "local"
    duration_seconds: float | None = None
    cached = False

    if intent == "references_lookup":
        source_result = get_paper_references(paper_id, limit=max(safe_limit, 8))
        references = source_result["references"]
        legal_links = _legal_link_data_from_sources(references, [], [])
        source_message = source_result["message"]
        message = f"{message} {source_message}".strip()
        pdf_count, link_count = _legal_link_counts(references)
        answer = (
            f"已找到 {len(references)} 条可核查参考文献；其中 {pdf_count} 条带有可验证合法 PDF 链接，{link_count} 条带有 DOI/论文主页等合法访问入口。DOI 页面只是合法访问入口，不一定是 PDF 下载。"
            if references
            else "未能从当前解析文本中可靠识别参考文献；我不会编造参考文献或下载链接。"
        )
        confidence = "medium" if references else "low"
    elif intent == "related_papers":
        source_result = search_related_papers(paper_id, query=question, limit=safe_limit)
        related_papers = source_result["papers"]
        legal_links = _legal_link_data_from_sources([], related_papers, [])
        message = f"{message} {source_result['message']}".strip()
        answer = (
            f"外部检索结果：找到 {len(related_papers)} 条相似论文，来源：{source_result['source']}。这些条目来自公开学术元数据源，未找到的字段不会补造。"
            if related_papers
            else source_result["message"]
        )
        confidence = "medium" if related_papers else "low"
    elif intent == "external_scholarly_search":
        search_topic = _paper_search_topic(paper, question)
        source_result = search_external_scholarly_sources(search_topic, limit=safe_limit)
        external_results = source_result["papers"]
        legal_links = _legal_link_data_from_sources([], [], external_results)
        message = f"{message} {source_result['message']}".strip()
        answer = (
            f"外部检索结果：以“{source_result.get('query') or search_topic}”检索到 {len(external_results)} 条公开学术元数据记录，来源：{source_result['source']}。"
            if external_results
            else source_result["message"]
        )
        confidence = "medium" if external_results else "low"
    else:
        qa = _answer_assistant_contextual(paper_id, question, intent, selected_text=selected_text)
        evidence = qa.get("contexts", [])
        answer = _assistant_answer_with_sections(qa.get("answer", ""))
        confidence = qa.get("confidence", "low")
        source_message = "回答仅依据当前论文已解析文本；上下文不足时不会补造信息。"
        message = f"{message} {source_message}".strip()
        source_result = qa
    if isinstance(source_result, dict):
        source = str(source_result.get("source") or "local")
        duration_seconds = source_result.get("duration_seconds")
        cached = bool(source_result.get("cached"))
    return _base_assistant_response(
        intent=intent,
        mode="local",
        answer=answer,
        confidence=confidence,
        evidence=evidence,
        paper_evidence=evidence,
        external_evidence=[],
        references=references,
        related_papers=related_papers,
        external_results=external_results,
        legal_links=legal_links,
        limitations="基础检索不会进行 DeepSeek 综合推理；请以证据卡片为准。",
        suggested_next_questions=[],
        message=message,
        llm_step=source_result.get("llm_step") if isinstance(source_result, dict) else None,
        source=source,
        duration_seconds=duration_seconds,
        cached=cached,
        used_llm=False,
        fallback_available=False,
    )


def paper_assistant(paper_id: str, question: str, selected_text: str = "", intent: str = "auto", limit: int = 8, mode: str = "smart") -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    routed_intent = route_assistant_intent(question, intent)
    safe_limit = max(1, min(int(limit or 8), 12))
    assistant_mode = _normalize_assistant_mode(mode)
    if assistant_mode == "local":
        return _local_assistant_response(paper_id, question, routed_intent, selected_text, safe_limit)

    if not llm_client.is_configured():
        return _base_assistant_response(
            intent=routed_intent,
            mode="smart",
            answer=SMART_ASSISTANT_KEY_MISSING_ROUTE_MESSAGE,
            confidence="low",
            message=SMART_ASSISTANT_KEY_MISSING_MESSAGE,
            used_llm=False,
            fallback_available=True,
            source="local",
            limitations="DeepSeek 未配置，智能综合回答不可用；可改用基础检索。",
        )

    started_at = time.perf_counter()
    paper = get_paper_detail(paper_id)
    paper_metadata = _paper_metadata_for_assistant(paper)
    with get_connection() as conn:
        locked_glossary = _locked_glossary_terms(conn, paper_id)

    references: list[dict[str, Any]] = []
    related_papers: list[dict[str, Any]] = []
    external_results: list[dict[str, Any]] = []
    legal_links: list[dict[str, Any]] = []
    external_messages: list[str] = []
    source = "deepseek"
    external_cached = False

    if routed_intent == "references_lookup":
        reference_result = get_paper_references(paper_id, limit=max(safe_limit, 20))
        references = reference_result.get("references", [])
        external_messages.append(str(reference_result.get("message") or ""))
        external_cached = external_cached or bool(reference_result.get("cached"))
    elif routed_intent == "related_papers":
        related_result = search_related_papers(paper_id, query=question, limit=safe_limit)
        related_papers = related_result.get("papers", [])
        external_messages.append(str(related_result.get("message") or ""))
        source = f"deepseek+{related_result.get('source') or 'external'}"
        external_cached = external_cached or bool(related_result.get("cached"))
    elif routed_intent == "external_scholarly_search":
        search_topic = _paper_search_topic(paper, question)
        external_result = search_external_scholarly_sources(search_topic, limit=safe_limit)
        external_results = external_result.get("papers", [])
        external_messages.append(str(external_result.get("message") or ""))
        source = f"deepseek+{external_result.get('source') or 'external'}"
        external_cached = external_cached or bool(external_result.get("cached"))

    if _assistant_external_needed(routed_intent) and not (settings.related_papers_enable_network or settings.scholarly_search_enable_network):
        external_messages.append(SMART_ASSISTANT_EXTERNAL_DISABLED_MESSAGE)
    legal_links = _legal_link_data_from_sources(references, related_papers, external_results)
    context_pack = build_assistant_context_pack(
        paper_id,
        question,
        routed_intent,
        selected_text=selected_text,
        limit=safe_limit,
        paper_metadata=paper_metadata,
        locked_glossary=locked_glossary,
        references=references,
        related_papers=related_papers,
        external_results=external_results,
        legal_links=legal_links,
        source_messages=[message for message in external_messages if message],
    )
    paper_evidence = _paper_evidence_from_context_pack(context_pack)
    compact_references = [_compact_reference(item) for item in references[:20]]
    compact_related = [_compact_scholarly_result(item) for item in related_papers[:12]]
    compact_external = [_compact_scholarly_result(item) for item in external_results[:12]]
    cache_key = cache_key_for_deep_assistant_answer(
        paper_id=paper_id,
        user_question=question,
        detected_intent=routed_intent,
        mode="smart",
        selected_text=selected_text,
        paper_metadata=paper_metadata,
        context_pack=context_pack,
        locked_glossary_terms=locked_glossary,
        references=compact_references,
        related_papers=compact_related,
        external_results=compact_external,
        legal_link_data=legal_links,
    )
    cache_hit_expected = _llm_cache_has(cache_key)
    try:
        synthesis = synthesize_deep_assistant_answer(
            paper_id=paper_id,
            user_question=question,
            detected_intent=routed_intent,
            selected_text=selected_text,
            paper_metadata=paper_metadata,
            context_pack=context_pack,
            locked_glossary_terms=locked_glossary,
            references=compact_references,
            related_papers=compact_related,
            external_results=compact_external,
            legal_link_data=legal_links,
            mode="smart",
        )
        llm_step = _assistant_cache_meta(cache_key, started_at, cache_hit_expected=cache_hit_expected)
    except Exception as exc:  # noqa: BLE001
        fallback = _local_assistant_response(paper_id, question, routed_intent, selected_text, safe_limit)
        fallback["mode"] = "smart"
        fallback["message"] = f"DeepSeek 智能回答暂时失败，已保留基础检索结果：{type(exc).__name__}。"
        fallback["fallback_available"] = True
        fallback["llm_step"] = _assistant_cache_meta(cache_key, started_at, status="error", error=type(exc).__name__, cache_hit_expected=cache_hit_expected)
        return fallback

    synthesized_paper_evidence = synthesis.get("paper_evidence", [])
    synthesized_external_evidence = synthesis.get("external_evidence", [])
    message = "智能回答会调用 DeepSeek API，并可能产生费用。当前策略以回答质量优先。"
    if external_messages:
        message = f"{message} {' '.join(message for message in external_messages if message)}"
    budget_note = context_pack.get("context_budget", {}).get("limitation_note") if isinstance(context_pack.get("context_budget"), dict) else ""
    if budget_note:
        message = f"{message} {budget_note}"
    return _base_assistant_response(
        intent=routed_intent,
        mode="smart",
        answer=str(synthesis.get("answer") or "").strip(),
        confidence=str(synthesis.get("confidence") or "low"),
        evidence=paper_evidence,
        paper_evidence=synthesized_paper_evidence or paper_evidence,
        external_evidence=synthesized_external_evidence,
        references=compact_references,
        related_papers=compact_related,
        external_results=compact_external,
        legal_links=legal_links,
        limitations=str(synthesis.get("limitations") or "").strip(),
        suggested_next_questions=synthesis.get("suggested_next_questions", []) if isinstance(synthesis.get("suggested_next_questions"), list) else [],
        message=message,
        used_llm=True,
        llm_step=llm_step,
        source=source,
        duration_seconds=round(time.perf_counter() - started_at, 3),
        cached=cache_hit_expected or external_cached,
        fallback_available=True,
        context_pack={
            "context_budget": context_pack.get("context_budget", {}),
            "paper_context_count": len(paper_evidence),
            "reference_count": len(compact_references),
            "related_paper_count": len(compact_related),
            "external_result_count": len(compact_external),
            "locked_glossary_count": len(context_pack.get("locked_glossary", [])),
        },
    )


def search_related_papers(paper_id: str, query: str | None = None, limit: int = 8, enable_network: bool | None = None) -> dict[str, Any]:
    paper = get_paper_detail(paper_id)
    return search_related_papers_for_detail(paper, query=query, limit=limit, enable_network=enable_network)


def review_translation(paragraph_id: str, user_translation: str) -> dict[str, Any]:
    if not llm_client.is_configured():
        raise LlmUnavailableError("DeepSeek API key is not configured")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT original_text, translated_text, paper_id FROM paragraphs WHERE id = ?",
            (paragraph_id,),
        ).fetchone()
        if not row:
            raise PaperNotFoundError(paragraph_id)
        glossary_terms = _locked_glossary_terms(conn, row["paper_id"])
    cache_key = cache_key_for_review(
        source_text=row["original_text"],
        reference_translation=row["translated_text"],
        user_translation=user_translation,
        glossary_terms=glossary_terms,
    )
    started_at = time.perf_counter()
    try:
        result = llm_review_translation(
            source_text=row["original_text"],
            reference_translation=row["translated_text"],
            user_translation=user_translation,
            glossary_terms=glossary_terms,
        )
    except Exception as exc:  # noqa: BLE001
        raise _coerce_llm_failure(exc) from exc
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO translation_reviews (id, paragraph_id, user_translation, review_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                paragraph_id,
                user_translation,
                json.dumps(result, ensure_ascii=False),
                utc_now(),
            ),
        )
        conn.commit()
    result["llm_step"] = _llm_step_meta("review_translation", cache_key, started_at)
    return result


async def save_audio_upload(filename: str, content: bytes) -> Path:
    suffix = Path(filename or "practice.webm").suffix or ".webm"
    stored_path = settings.audio_dir / f"{uuid.uuid4()}{suffix}"
    stored_path.write_bytes(content)
    return stored_path


def run_speech_practice(paragraph_id: str, audio_path: Path) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT original_text FROM paragraphs WHERE id = ?",
            (paragraph_id,),
        ).fetchone()
        if not row:
            raise PaperNotFoundError(paragraph_id)
    report = speech_service.analyze(audio_path, row["original_text"])
    payload = {
        "transcript": report.transcript,
        "mode": report.mode,
        "accuracy_score": report.accuracy_score,
        "wer": report.wer,
        "missing_words": report.missing_words,
        "extra_words": report.extra_words,
        "substitutions": report.substitutions,
        "feedback": report.feedback,
    }
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO speech_practice_results (id, paragraph_id, audio_path, transcript, report_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                paragraph_id,
                str(audio_path),
                report.transcript,
                json.dumps(payload, ensure_ascii=False),
                utc_now(),
            ),
        )
        conn.commit()
    return payload


def run_selected_text_speech_practice(reference_text: str, audio_path: Path) -> dict[str, Any]:
    if not speech_service.transcription_available():
        return {
            "transcript": "",
            "mode": "recording_unscored",
            "accuracy_score": 0,
            "wer": 0,
            "missing_words": [],
            "extra_words": [],
            "substitutions": [],
            "feedback": [
                "当前本地语音评分模块不可用或未安装；可先进行朗读练习。若要启用评分，请运行 ./scripts/setup_speech_local.sh --install，并确认 ffmpeg 可用；如需预先下载小模型，再追加 --download-small-model。"
            ],
        }
    report = speech_service.analyze(audio_path, reference_text)
    return {
        "transcript": report.transcript,
        "mode": report.mode,
        "accuracy_score": report.accuracy_score,
        "wer": report.wer,
        "missing_words": report.missing_words,
        "extra_words": report.extra_words,
        "substitutions": report.substitutions,
        "feedback": report.feedback,
    }


def get_capabilities() -> dict[str, Any]:
    return {
        "deepseek_configured": llm_client.is_configured(),
        **speech_service.capabilities(),
        "related_papers_network_enabled": settings.related_papers_enable_network,
        "scholarly_search_network_enabled": settings.scholarly_search_enable_network,
        "unpaywall_configured": bool(settings.unpaywall_email),
    }
