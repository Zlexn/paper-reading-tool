from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from app.db import get_connection, init_db
from app.services.llm import client as llm_client, parse_json_payload_with_repair
from app.services.papers import (
    answer_question,
    get_paper_detail,
    refresh_glossary,
    review_translation,
    translate_paragraph,
)


def latest_demo_paper_id() -> str:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM papers WHERE original_filename = ? ORDER BY created_at DESC LIMIT 1",
            ("demo_seed.pdf",),
        ).fetchone()
    if not row:
        raise RuntimeError("No demo_seed.pdf paper found. Run ./scripts/seed_demo.sh first.")
    return str(row[0])


def llm_cache_count() -> int:
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) AS count FROM llm_cache").fetchone()
    return int(row["count"])


def first_paragraph_id(paper_id: str) -> str:
    detail = get_paper_detail(paper_id)
    if not detail["paragraphs"]:
        raise RuntimeError("Demo paper has no paragraphs")
    return str(detail["paragraphs"][0]["id"])


def glossary_paragraph_slice(paper_id: str) -> list[dict[str, str]]:
    detail = get_paper_detail(paper_id)
    subset = detail["paragraphs"][:2]
    return [
        {
            "id": item["id"],
            "text": item["original_text"],
            "translation": item["translated_text"],
        }
        for item in subset
    ]


def main() -> None:
    init_db()
    deepseek_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not deepseek_key:
        raise RuntimeError("DEEPSEEK_API_KEY is required for Round 1d real-call smoke")
    if not llm_client.is_configured():
        raise RuntimeError("DeepSeek client is not configured")

    paper_id = latest_demo_paper_id()
    paragraph_id = first_paragraph_id(paper_id)

    cache_before = llm_cache_count()
    translation_first = translate_paragraph(paragraph_id)
    cache_after_translation = llm_cache_count()

    translation_second = translate_paragraph(paragraph_id)
    cache_after_translation_repeat = llm_cache_count()

    glossary_count = refresh_glossary(paper_id)
    cache_after_glossary = llm_cache_count()

    review = review_translation(
        paragraph_id,
        "这篇合成论文用于测试本地系统，应该生成稳定的段落。",
    )
    cache_after_review = llm_cache_count()

    qa = answer_question(paper_id, "What does the method validate?", top_k=3)
    cache_after_qa = llm_cache_count()

    malformed = "Answer: ok; Citations: p1; Confidence: medium"
    repaired_payload, used_repair = parse_json_payload_with_repair(
        malformed,
        '{"answer":"...","citations":["paragraph-id"],"confidence":"high|medium|low"}',
    )
    cache_after_repair = llm_cache_count()

    result = {
        "paper_id": paper_id,
        "paragraph_id": paragraph_id,
        "translation_first": {
            "paragraph_translation_status": translation_first["paragraph_translation_status"],
            "paper_translation_status": translation_first["paper_translation_status"],
            "glossary_terms": translation_first["glossary_terms"],
            "translation_preview": translation_first["translation"][:120],
        },
        "translation_cache_delta": cache_after_translation - cache_before,
        "translation_second_cache_reused": cache_after_translation_repeat == cache_after_translation,
        "glossary_count": glossary_count,
        "review": {
            "score": review["score"],
            "error_analysis_count": len(review["error_analysis"]),
            "corrected_preview": review["corrected_translation"][:120],
        },
        "qa": {
            "confidence": qa["confidence"],
            "answer_language": qa["answer_language"],
            "citation_count": len(qa["citations"]),
            "answer_preview": qa["answer"][:160],
        },
        "json_repair": {
            "used_repair": used_repair,
            "payload": repaired_payload,
        },
        "llm_cache_counts": {
            "before": cache_before,
            "after_translation": cache_after_translation,
            "after_translation_repeat": cache_after_translation_repeat,
            "after_glossary": cache_after_glossary,
            "after_review": cache_after_review,
            "after_qa": cache_after_qa,
            "after_repair": cache_after_repair,
        },
    }

    if cache_after_translation < cache_before:
        raise RuntimeError("Translation cache count should not decrease")
    if cache_after_translation_repeat != cache_after_translation:
        raise RuntimeError("Expected second translation call to reuse cache")
    if glossary_count < 1:
        raise RuntimeError("Expected at least one glossary entry from tiny demo paper")
    if not (0 <= review["score"] <= 100):
        raise RuntimeError("Review score must be within 0-100")
    if len(qa["citations"]) < 1:
        raise RuntimeError("Expected grounded QA to return at least one citation")
    if qa["answer_language"] != "zh-CN":
        raise RuntimeError("Expected grounded QA to answer in zh-CN by default")
    if not used_repair:
        raise RuntimeError("Expected malformed JSON sample to trigger repair path")
    if not isinstance(repaired_payload, dict):
        raise RuntimeError("Expected repaired JSON payload to be a dict")

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
