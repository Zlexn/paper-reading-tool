from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.db import init_db
from app.services.papers import (
    answer_question,
    get_paper_detail,
    update_glossary_term,
)


def latest_demo_paper_id(db_path: Path) -> str:
    con = sqlite3.connect(db_path)
    try:
        row = con.execute(
            "SELECT id FROM papers WHERE original_filename = ? ORDER BY created_at DESC LIMIT 1",
            ("demo_seed.pdf",),
        ).fetchone()
    finally:
        con.close()
    if not row:
        raise RuntimeError("No demo_seed.pdf paper found. Run the demo seed script first.")
    return str(row[0])


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_local_glossary_seed(db_path: Path, paper_id: str) -> None:
    con = sqlite3.connect(db_path)
    try:
        row = con.execute(
            "SELECT id FROM glossary_terms WHERE paper_id = ? ORDER BY term COLLATE NOCASE ASC LIMIT 1",
            (paper_id,),
        ).fetchone()
        if row:
            return
        now = utc_now()
        con.execute(
            """
            INSERT INTO glossary_terms (
                id, paper_id, term, translation, explanation, is_locked, is_user_edited,
                source_paragraph_ids, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 0, 0, '[]', ?, ?)
            """,
            (
                str(uuid.uuid4()),
                paper_id,
                "local-first",
                "本地优先",
                "本地回归测试预置术语",
                now,
                now,
            ),
        )
        con.commit()
    finally:
        con.close()


def main() -> None:
    if os.getenv("DEEPSEEK_API_KEY", "").strip():
        raise RuntimeError("Round 1e regression must not run with DEEPSEEK_API_KEY configured")

    init_db()
    db_path = Path("data/app.db")
    paper_id = latest_demo_paper_id(db_path)
    ensure_local_glossary_seed(db_path, paper_id)
    detail_before = get_paper_detail(paper_id)
    if len(detail_before["paragraphs"]) < 2:
        raise RuntimeError("Expected at least two paragraphs in the demo paper")

    first_paragraph = detail_before["paragraphs"][0]
    second_paragraph = detail_before["paragraphs"][1]

    first_glossary_id = None
    glossary_locked = False
    glossary_user_edited = False
    updated_translation = "本地优先"
    if detail_before["glossary"]:
        target_term = detail_before["glossary"][0]
        first_glossary_id = target_term["id"]
        updated = update_glossary_term(
            glossary_term_id=target_term["id"],
            translation=updated_translation,
            explanation="回归测试锁定术语",
            is_locked=True,
        )
        glossary_locked = updated["is_locked"]
        glossary_user_edited = updated["is_user_edited"]

    detail_after = get_paper_detail(paper_id)
    persisted_term_translation = None
    persisted_term_locked = None
    persisted_term_user_edited = None
    if first_glossary_id:
        persisted = next(item for item in detail_after["glossary"] if item["id"] == first_glossary_id)
        persisted_term_translation = persisted["translation"]
        persisted_term_locked = persisted["is_locked"]
        persisted_term_user_edited = persisted["is_user_edited"]

    qa = answer_question(paper_id, "What does the method validate?", top_k=3)

    checks = {
        "paper_id": paper_id,
        "paper_translation_status": detail_after["translation_overview"]["paper_status"],
        "paper_translation_overview": detail_after["translation_overview"],
        "first_paragraph_label": first_paragraph["translation_label"],
        "second_paragraph_label": second_paragraph["translation_label"],
        "qa_answer_language": qa["answer_language"],
        "qa_confidence": qa["confidence"],
        "qa_context_count": len(qa["contexts"]),
        "qa_answer": qa["answer"],
        "glossary_count": len(detail_after["glossary"]),
        "glossary_lock_update_attempted": bool(first_glossary_id),
        "glossary_locked": glossary_locked,
        "glossary_user_edited": glossary_user_edited,
        "persisted_term_translation": persisted_term_translation,
        "persisted_term_locked": persisted_term_locked,
        "persisted_term_user_edited": persisted_term_user_edited,
    }

    if checks["paper_translation_status"] != "pending":
        raise RuntimeError("Expected paper-level translation status to remain pending in no-paid regression")
    if checks["first_paragraph_label"] not in {"translated", "not_translated"}:
        raise RuntimeError("Unexpected first paragraph translation label")
    if checks["second_paragraph_label"] != "not_translated":
        raise RuntimeError("Expected second paragraph to remain untranslated in demo regression")
    if checks["qa_answer_language"] != "zh-CN":
        raise RuntimeError("Expected Chinese-by-default QA answer language")
    if checks["qa_context_count"] < 1:
        raise RuntimeError("Expected at least one QA context")
    if "本地回答" not in checks["qa_answer"]:
        raise RuntimeError("Expected retrieval-only Chinese QA answer")
    if first_glossary_id:
        if checks["persisted_term_translation"] != updated_translation:
            raise RuntimeError("Expected glossary translation edit to persist")
        if not checks["persisted_term_locked"]:
            raise RuntimeError("Expected glossary term to remain locked")
        if not checks["persisted_term_user_edited"]:
            raise RuntimeError("Expected glossary term to be marked user edited")

    print(json.dumps(checks, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
