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


def paper_assistant(paper_id: str, question: str, selected_text: str = "", intent: str = "auto", limit: int = 8) -> dict[str, Any]:
    ensure_paper_exists(paper_id)
    routed_intent = route_assistant_intent(question, intent)
    safe_limit = max(1, min(int(limit or 8), 12))
    evidence: list[dict[str, Any]] = []
    references: list[dict[str, Any]] = []
    related_papers: list[dict[str, Any]] = []
    external_results: list[dict[str, Any]] = []
    message = ""
    source_result: dict[str, Any] | None = None
    if routed_intent == "references_lookup":
        source_result = get_paper_references(paper_id, limit=max(safe_limit, 8))
        references = source_result["references"]
        message = source_result["message"]
        pdf_count, link_count = _legal_link_counts(references)
        answer = (
            f"已找到 {len(references)} 条可核查参考文献；其中 {pdf_count} 条带有可验证合法 PDF 链接，{link_count} 条带有 DOI/论文主页等合法访问入口。"
            if references
            else "未能从当前解析文本中可靠识别参考文献；我不会编造参考文献或下载链接。"
        )
        confidence = "medium" if references else "low"
    elif routed_intent == "related_papers":
        source_result = search_related_papers(paper_id, query=question, limit=safe_limit)
        related_papers = source_result["papers"]
        message = source_result["message"]
        answer = (
            f"外部检索结果：找到 {len(related_papers)} 条相似论文，来源：{source_result['source']}。这些条目来自公开学术元数据源，未找到的字段不会补造。"
            if related_papers
            else source_result["message"]
        )
        confidence = "medium" if related_papers else "low"
    elif routed_intent == "external_scholarly_search":
        paper = get_paper_detail(paper_id)
        search_topic = _paper_search_topic(paper, question)
        source_result = search_external_scholarly_sources(search_topic, limit=safe_limit)
        external_results = source_result["papers"]
        message = source_result["message"]
        answer = (
            f"外部检索结果：以“{source_result.get('query') or search_topic}”检索到 {len(external_results)} 条公开学术元数据记录，来源：{source_result['source']}。"
            if external_results
            else source_result["message"]
        )
        confidence = "medium" if external_results else "low"
    else:
        qa = _answer_assistant_contextual(paper_id, question, routed_intent, selected_text=selected_text)
        evidence = qa.get("contexts", [])
        answer = _assistant_answer_with_sections(qa.get("answer", ""))
        confidence = qa.get("confidence", "low")
        message = "回答仅依据当前论文已解析文本；上下文不足时不会补造信息。"
        source_result = qa
    return {
        "intent": routed_intent,
        "answer": answer,
        "confidence": confidence,
        "evidence": evidence,
        "references": references,
        "related_papers": related_papers,
        "external_results": external_results,
        "message": message,
        "llm_step": source_result.get("llm_step") if isinstance(source_result, dict) else None,
        "source": (source_result.get("source") or "local") if isinstance(source_result, dict) else "local",
        "duration_seconds": source_result.get("duration_seconds") if isinstance(source_result, dict) else None,
        "cached": source_result.get("cached") if isinstance(source_result, dict) else False,
    }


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
