from __future__ import annotations

import json
import os

from app.db import get_connection, init_db
from app.services.llm import client as llm_client
from app.services.papers import paper_assistant


def latest_demo_paper_id() -> str:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT id FROM papers WHERE original_filename = ? ORDER BY created_at DESC LIMIT 1",
            ("demo_seed.pdf",),
        ).fetchone()
    if not row:
        raise RuntimeError("No demo_seed.pdf paper found. Run ./scripts/seed_demo.sh first.")
    return str(row[0])


def main() -> None:
    init_db()
    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        raise RuntimeError("DEEPSEEK_API_KEY is required for the deep assistant real smoke")
    if not llm_client.is_configured():
        raise RuntimeError("DeepSeek client is not configured")

    paper_id = latest_demo_paper_id()
    first = paper_assistant(paper_id, "请用三点总结这篇论文", intent="paper_summary", mode="smart", limit=6)
    second = paper_assistant(paper_id, "请用三点总结这篇论文", intent="paper_summary", mode="smart", limit=6)

    result = {
        "paper_id": paper_id,
        "first": {
            "intent": first["intent"],
            "mode": first["mode"],
            "used_llm": first["used_llm"],
            "confidence": first["confidence"],
            "answer_preview": first["answer"][:220],
            "evidence_count": len(first["evidence"]),
            "paper_evidence_count": len(first["paper_evidence"]),
            "external_evidence_count": len(first["external_evidence"]),
            "suggested_next_questions_count": len(first["suggested_next_questions"]),
        },
        "second_cache_hit_expected": bool(second.get("llm_step", {}).get("cache_hit_expected")),
        "second_cached": bool(second.get("cached")),
    }

    if first["intent"] != "paper_summary" or first["mode"] != "smart":
        raise RuntimeError("Expected smart summary assistant route")
    if not first["used_llm"]:
        raise RuntimeError("Expected DeepSeek synthesis to be used")
    if not first["answer"].strip():
        raise RuntimeError("Expected non-empty Chinese answer")
    if not any("\u4e00" <= ch <= "\u9fff" for ch in first["answer"]):
        raise RuntimeError("Expected Chinese answer")
    if not first["evidence"]:
        raise RuntimeError("Expected paper evidence contexts")
    if not first["paper_evidence"]:
        raise RuntimeError("Expected synthesized paper evidence field")
    if not second.get("llm_step") or not second["llm_step"]["cache_hit_expected"]:
        raise RuntimeError("Expected repeated smart question to hit LLM cache")

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
