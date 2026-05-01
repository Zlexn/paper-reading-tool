from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from app.config import settings
from app.db import init_db
from app.services.papers import get_capabilities, get_paper_detail, answer_question


def latest_demo_paper_id() -> str:
    con = sqlite3.connect(settings.db_path)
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


def main() -> None:
    init_db()
    deepseek_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if deepseek_key:
        raise RuntimeError("Smoke test must not run with DEEPSEEK_API_KEY configured")

    paper_id = latest_demo_paper_id()
    detail = get_paper_detail(paper_id)
    capabilities = get_capabilities()
    qa = answer_question(paper_id, "What does the method validate?", top_k=3)

    checks = {
        "db_exists": Path(settings.db_path).exists(),
        "papers_dir_exists": settings.paper_dir.exists(),
        "audio_dir_exists": settings.audio_dir.exists(),
        "cache_dir_exists": settings.cache_dir.exists(),
        "paragraph_count": len(detail["paragraphs"]),
        "glossary_count": len(detail["glossary"]),
        "deepseek_configured": capabilities["deepseek_configured"],
        "faster_whisper_available": capabilities["faster_whisper_available"],
        "qa_confidence": qa["confidence"],
        "qa_language": qa["answer_language"],
        "qa_context_count": len(qa["contexts"]),
        "qa_answer": qa["answer"],
    }

    if checks["paragraph_count"] < 2:
        raise RuntimeError("Expected at least 2 paragraphs in the demo seed")
    if checks["deepseek_configured"]:
        raise RuntimeError("Smoke test expected DeepSeek to be disabled")
    if checks["qa_context_count"] < 1:
        raise RuntimeError("Expected at least one QA context in fallback mode")
    if "本地回答" not in checks["qa_answer"]:
        raise RuntimeError("Expected Chinese retrieval-only QA fallback answer")
    if checks["qa_language"] != "zh-CN":
        raise RuntimeError("Expected fallback QA answer language to be zh-CN")

    print(json.dumps(checks, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
