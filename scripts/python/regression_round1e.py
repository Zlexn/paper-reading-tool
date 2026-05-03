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
    apply_global_glossary_to_paper,
    build_assistant_context_pack,
    delete_global_glossary_term,
    export_locked_terms_to_global_library,
    export_paper_glossary,
    get_paper_detail,
    get_paper_references,
    import_global_term_to_paper,
    LlmUnavailableError,
    list_global_glossary_terms,
    paper_assistant,
    preview_apply_global_glossary_to_paper,
    refresh_glossary_step,
    route_assistant_intent,
    search_related_papers,
    update_global_glossary_term,
    update_glossary_term,
)
from app.services.llm import _review_translation_system_prompt, cache_key_for_deep_assistant_answer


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

    export_result = export_locked_terms_to_global_library(paper_id)
    paper_export = export_paper_glossary(paper_id)
    global_library_after_export = list_global_glossary_terms()
    imported_result = None
    applied_result = None
    updated_global_term = None
    preview_result = None
    force_preview_result = None
    delete_result = None
    global_library_after_delete = global_library_after_export
    if global_library_after_export:
        updated_global_term = update_global_glossary_term(
            global_library_after_export[0]["id"],
            translation="全局本地优先",
            explanation="回归测试更新后的全局说明",
        )
        preview_result = preview_apply_global_glossary_to_paper(paper_id, force=False)
        force_preview_result = preview_apply_global_glossary_to_paper(paper_id, force=True)
        imported_result = import_global_term_to_paper(paper_id, global_library_after_export[0]["id"], force=False)
        applied_result = apply_global_glossary_to_paper(paper_id, force=False)
        delete_result = delete_global_glossary_term(global_library_after_export[0]["id"])
        global_library_after_delete = list_global_glossary_terms()

    glossary_refresh_result = None
    glossary_refresh_error = None
    try:
        glossary_refresh_result = refresh_glossary_step(paper_id)
    except LlmUnavailableError as exc:
        glossary_refresh_error = str(exc)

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
    related = search_related_papers(paper_id, query="这个论文相似的论文还有哪些？", limit=5, enable_network=False)
    references = get_paper_references(paper_id, enable_network=False)
    assistant_smart_no_key = paper_assistant(paper_id, "总结这篇论文", intent="auto", mode="smart")
    assistant_related = paper_assistant(paper_id, "给我推荐几篇跟这个文章类似方向的内容", intent="auto", mode="local")
    assistant_references = paper_assistant(paper_id, "参考文献下载链接", intent="auto", mode="local")
    assistant_external = paper_assistant(paper_id, "帮我搜一下这个领域最新论文", intent="auto", mode="local")
    assistant_summary = paper_assistant(paper_id, "总结这篇论文", intent="auto", mode="local")
    assistant_method = paper_assistant(paper_id, "这篇论文的方法是什么？", intent="auto", mode="local")
    assistant_limits = paper_assistant(paper_id, "这篇论文的贡献和不足是什么？", intent="auto", mode="local")
    assistant_ordinary = paper_assistant(paper_id, "What does the method validate?", intent="auto", mode="local")
    context_pack = build_assistant_context_pack(
        paper_id,
        "总结这篇论文",
        "paper_summary",
        selected_text="",
        limit=8,
        paper_metadata={
            "paper_id": paper_id,
            "title": detail_after["title"],
            "authors": detail_after["authors"],
        },
        locked_glossary=[],
        references=[],
        related_papers=[],
        external_results=[],
        legal_links=[],
    )
    assistant_cache_key = cache_key_for_deep_assistant_answer(
        paper_id=paper_id,
        user_question="总结这篇论文",
        detected_intent="paper_summary",
        mode="smart",
        selected_text="",
        paper_metadata={
            "paper_id": paper_id,
            "title": detail_after["title"],
            "authors": detail_after["authors"],
        },
        context_pack=context_pack,
        locked_glossary_terms=[],
        references=[],
        related_papers=[],
        external_results=[],
        legal_link_data=[],
    )
    review_prompt = _review_translation_system_prompt()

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
        "related_papers_ok": related["ok"],
        "related_papers_source": related["source"],
        "related_papers_count": len(related["papers"]),
        "related_papers_message": related["message"],
        "references_count": len(references["references"]),
        "references_message": references["message"],
        "assistant_related_intent": assistant_related["intent"],
        "assistant_related_mode": assistant_related["mode"],
        "assistant_related_count": len(assistant_related["related_papers"]),
        "assistant_references_intent": assistant_references["intent"],
        "assistant_references_count": len(assistant_references["references"]),
        "assistant_references_legal_links_count": len(assistant_references["legal_links"]),
        "assistant_external_intent": assistant_external["intent"],
        "assistant_external_count": len(assistant_external["external_results"]),
        "assistant_external_message": assistant_external["message"],
        "assistant_smart_no_key_mode": assistant_smart_no_key["mode"],
        "assistant_smart_no_key_used_llm": assistant_smart_no_key["used_llm"],
        "assistant_smart_no_key_fallback_available": assistant_smart_no_key["fallback_available"],
        "assistant_smart_no_key_answer": assistant_smart_no_key["answer"],
        "assistant_summary_intent": assistant_summary["intent"],
        "assistant_summary_used_llm": assistant_summary["used_llm"],
        "assistant_summary_evidence_count": len(assistant_summary["evidence"]),
        "assistant_method_intent": assistant_method["intent"],
        "assistant_method_evidence_count": len(assistant_method["evidence"]),
        "assistant_limits_intent": assistant_limits["intent"],
        "assistant_limits_evidence_count": len(assistant_limits["evidence"]),
        "assistant_ordinary_intent": assistant_ordinary["intent"],
        "assistant_ordinary_evidence_count": len(assistant_ordinary["evidence"]),
        "intent_related_direct": route_assistant_intent("给我推荐几篇跟这个文章类似方向的内容", "auto"),
        "intent_references_direct": route_assistant_intent("参考文献下载链接", "auto"),
        "intent_external_direct": route_assistant_intent("帮我搜一下这个领域最新论文", "auto"),
        "context_pack_keys": sorted(context_pack.keys()),
        "context_pack_budget": context_pack["context_budget"],
        "assistant_cache_key_length": len(assistant_cache_key),
        "assistant_cache_key_secret_free": all(secret not in assistant_cache_key for secret in ("DEEPSEEK", "SEMANTIC", "UNPAYWALL", "sk-", "api_key")),
        "review_prompt_requires_chinese": "Simplified Chinese" in review_prompt and "MUST" in review_prompt and "中文" in review_prompt,
        "glossary_count": len(detail_after["glossary"]),
        "glossary_lock_update_attempted": bool(first_glossary_id),
        "glossary_locked": glossary_locked,
        "glossary_user_edited": glossary_user_edited,
        "persisted_term_translation": persisted_term_translation,
        "persisted_term_locked": persisted_term_locked,
        "persisted_term_user_edited": persisted_term_user_edited,
        "global_library_count_after_export": len(global_library_after_export),
        "global_library_count_after_delete": len(global_library_after_delete),
        "exported_to_global_count": export_result["exported_count"],
        "paper_export_count": len(paper_export["terms"]),
        "updated_global_translation": updated_global_term["translation"] if updated_global_term else None,
        "glossary_refresh_result": glossary_refresh_result,
        "glossary_refresh_error": glossary_refresh_error,
        "preview_result": preview_result,
        "force_preview_result": force_preview_result,
        "import_result": imported_result,
        "apply_result": applied_result,
        "delete_result": delete_result,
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
    if checks["related_papers_source"] != "unavailable":
        raise RuntimeError("Expected related papers to use unavailable source in no-network regression")
    if checks["related_papers_count"] != 0:
        raise RuntimeError("Expected no fabricated related paper entries in no-network regression")
    if "编造" not in checks["related_papers_message"] and "离线" not in checks["related_papers_message"]:
        raise RuntimeError("Expected clean no-network related-papers message")
    if checks["references_count"] < 0:
        raise RuntimeError("References count is invalid")
    if "不会" not in checks["references_message"] and "不" not in checks["references_message"]:
        raise RuntimeError("Expected references response to avoid fabricated link wording")
    if checks["assistant_related_intent"] != "related_papers":
        raise RuntimeError("Expected assistant to route similar-paper query to related_papers")
    if checks["assistant_related_mode"] != "local":
        raise RuntimeError("Expected local fallback mode to be explicit")
    if checks["assistant_related_count"] != 0:
        raise RuntimeError("Expected no fabricated related papers in assistant offline path")
    if checks["assistant_references_intent"] != "references_lookup":
        raise RuntimeError("Expected assistant to route reference download query to references_lookup")
    if checks["assistant_external_intent"] != "external_scholarly_search":
        raise RuntimeError("Expected assistant to route broad scholarly search query to external_scholarly_search")
    if checks["assistant_external_count"] != 0:
        raise RuntimeError("Expected no fabricated external scholarly search papers in no-network regression")
    if "离线" not in checks["assistant_external_message"] and "不会" not in checks["assistant_external_message"]:
        raise RuntimeError("Expected clean no-network external scholarly search message")
    if checks["assistant_smart_no_key_mode"] != "smart":
        raise RuntimeError("Expected smart mode to remain explicit when key is missing")
    if checks["assistant_smart_no_key_used_llm"]:
        raise RuntimeError("Expected smart no-key path not to call DeepSeek")
    if not checks["assistant_smart_no_key_fallback_available"]:
        raise RuntimeError("Expected smart no-key path to advertise fallback")
    if "DEEPSEEK_API_KEY" not in checks["assistant_smart_no_key_answer"]:
        raise RuntimeError("Expected smart no-key response to mention DEEPSEEK_API_KEY setup")
    if checks["assistant_summary_intent"] != "paper_summary" or checks["assistant_summary_evidence_count"] < 1:
        raise RuntimeError("Expected assistant summary route to include evidence")
    if checks["assistant_summary_used_llm"]:
        raise RuntimeError("Expected local summary fallback not to use DeepSeek")
    if checks["assistant_method_intent"] != "method_explanation" or checks["assistant_method_evidence_count"] < 1:
        raise RuntimeError("Expected assistant method route to include evidence")
    if checks["assistant_limits_intent"] != "contributions_limitations" or checks["assistant_limits_evidence_count"] < 1:
        raise RuntimeError("Expected assistant contribution/limitation route to include evidence")
    if checks["assistant_ordinary_intent"] != "ordinary_grounded_qa":
        raise RuntimeError("Expected ordinary assistant question to preserve grounded QA route")
    if checks["assistant_ordinary_evidence_count"] < 1:
        raise RuntimeError("Expected ordinary assistant QA to include evidence contexts")
    if (
        checks["intent_related_direct"] != "related_papers"
        or checks["intent_references_direct"] != "references_lookup"
        or checks["intent_external_direct"] != "external_scholarly_search"
    ):
        raise RuntimeError("Expected direct intent router checks to pass")
    if "top_relevant_paragraphs" not in checks["context_pack_keys"] or "context_budget" not in checks["context_pack_keys"]:
        raise RuntimeError("Expected deep assistant context pack to include retrieval contexts and budget metadata")
    if checks["context_pack_budget"]["total_context_chars"] <= 0:
        raise RuntimeError("Expected context pack budget metadata")
    if checks["assistant_cache_key_length"] != 64 or not checks["assistant_cache_key_secret_free"]:
        raise RuntimeError("Expected assistant cache key to be a secret-free SHA-256 hash")
    if not checks["review_prompt_requires_chinese"]:
        raise RuntimeError("Expected review prompt to require Simplified Chinese feedback")
    if first_glossary_id:
        if checks["persisted_term_translation"] != updated_translation:
            raise RuntimeError("Expected glossary translation edit to persist")
        if not checks["persisted_term_locked"]:
            raise RuntimeError("Expected glossary term to remain locked")
        if not checks["persisted_term_user_edited"]:
            raise RuntimeError("Expected glossary term to be marked user edited")
    if checks["global_library_count_after_export"] < 1:
        raise RuntimeError("Expected at least one global glossary term after export")
    if checks["exported_to_global_count"] < 1:
        raise RuntimeError("Expected at least one exported locked term")
    if checks["paper_export_count"] != checks["glossary_count"]:
        raise RuntimeError("Expected paper glossary export to include every paper glossary term")
    if updated_global_term and checks["updated_global_translation"] != "全局本地优先":
        raise RuntimeError("Expected global glossary update to persist")
    if not checks["glossary_refresh_error"] or "not configured" not in checks["glossary_refresh_error"]:
        raise RuntimeError("Expected explicit glossary refresh to fail cleanly when DeepSeek is unavailable")
    if preview_result and preview_result["skipped_count"] < 1:
        raise RuntimeError("Expected conservative preview to skip locked target terms")
    if force_preview_result and force_preview_result["to_force_update_count"] < 1:
        raise RuntimeError("Expected force preview to show at least one overwrite")
    if imported_result and not imported_result["imported"] and imported_result["skipped_reason"] != "paper_locked_term_exists":
        raise RuntimeError("Unexpected single-term import result")
    if applied_result and applied_result["imported_count"] < 0:
        raise RuntimeError("Global glossary apply result is invalid")
    if delete_result and checks["global_library_count_after_delete"] != 0:
        raise RuntimeError("Expected deleted global glossary term to be removed from the library")

    print(json.dumps(checks, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
