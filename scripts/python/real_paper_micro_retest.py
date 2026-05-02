from __future__ import annotations

import json
import os
import signal
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

import httpx

from app.config import settings
from app.db import get_connection, init_db
from app.services.llm import client as llm_client, extract_glossary_entries
from app.services.papers import (
    answer_question,
    copy_registered_file,
    create_pending_paper,
    get_paper_detail,
    process_paper_ingestion,
    review_translation,
    translate_paragraph,
    utc_now,
)


STEP_TIMEOUT_SECONDS = float(os.getenv("REAL_PAPER_MICRO_STEP_TIMEOUT_SECONDS", "45"))
TOTAL_TIMEOUT_SECONDS = float(os.getenv("REAL_PAPER_MICRO_TOTAL_TIMEOUT_SECONDS", "120"))


class MicroRetestTimeoutError(TimeoutError):
    pass


def llm_cache_count() -> int:
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) AS count FROM llm_cache").fetchone()
    return int(row["count"])


def register_local_pdf(source_path: Path) -> tuple[str, dict]:
    paper_id = create_pending_paper(
        original_filename=source_path.name,
        source_type="registered",
        source_path=str(source_path),
        stored_pdf_path="pending",
    )
    stored_path = copy_registered_file(source_path, paper_id)
    with get_connection() as conn:
        conn.execute(
            "UPDATE papers SET stored_pdf_path = ?, updated_at = ? WHERE id = ?",
            (str(stored_path), utc_now(), paper_id),
        )
        conn.commit()
    process_paper_ingestion(paper_id, str(stored_path))
    return paper_id, get_paper_detail(paper_id)


def pick_paragraph(detail: dict, section_title: str, ordinal: int = 0) -> dict:
    matches = [item for item in detail["paragraphs"] if item["section_title"] == section_title]
    if len(matches) <= ordinal:
        raise RuntimeError(f"Missing paragraph for section {section_title!r}")
    return matches[ordinal]


def timed_step(name: str, fn: Callable[[], Any]) -> tuple[Any | None, dict[str, Any]]:
    started = time.perf_counter()
    try:
        with hard_timeout(STEP_TIMEOUT_SECONDS):
            result = fn()
        duration = round(time.perf_counter() - started, 3)
        return result, {"step": name, "status": "ok", "duration_seconds": duration}
    except (httpx.TimeoutException, httpx.ConnectError, MicroRetestTimeoutError) as exc:
        duration = round(time.perf_counter() - started, 3)
        return None, {
            "step": name,
            "status": "timeout" if isinstance(exc, (httpx.TimeoutException, MicroRetestTimeoutError)) else "error",
            "duration_seconds": duration,
            "error": str(exc),
        }


def budget_exceeded(started_at: float) -> bool:
    return (time.perf_counter() - started_at) >= TOTAL_TIMEOUT_SECONDS


@contextmanager
def hard_timeout(timeout_seconds: float):
    if timeout_seconds <= 0:
        yield
        return

    def _raise_timeout(_signum, _frame):
        raise MicroRetestTimeoutError(f"Micro-retest step exceeded {timeout_seconds:.1f}s hard timeout")

    previous_handler = signal.getsignal(signal.SIGALRM)
    signal.signal(signal.SIGALRM, _raise_timeout)
    signal.setitimer(signal.ITIMER_REAL, timeout_seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)


def main() -> None:
    if not llm_client.is_configured():
        raise RuntimeError("DeepSeek client is not configured for the micro-retest")

    shutil.rmtree(settings.data_dir, ignore_errors=True)
    init_db()

    mm24_id, mm24_detail = register_local_pdf(Path("paper/MM24.pdf").resolve())
    slim_id, slim_detail = register_local_pdf(
        Path("paper/NeurIPS-2024-slim-style-linguistics-mismatch-model-for-generalized-audio-deepfake-detection-Paper-Conference.pdf").resolve()
    )

    mm24_target = pick_paragraph(mm24_detail, "3.2 Overview of SiFSafer Framework", 0)
    slim_target = pick_paragraph(slim_detail, "3.2 Formulation of SLIM", 0)

    original_timeout = llm_client.timeout
    llm_client.timeout = STEP_TIMEOUT_SECONDS

    cache_before = llm_cache_count()
    step_reports: list[dict[str, Any]] = []
    run_started = time.perf_counter()

    try:
        mm24_first, step = timed_step("translate_mm24_first", lambda: translate_paragraph(mm24_target["id"]))
        step_reports.append(step)

        mm24_second = None
        slim_first = None
        mm24_glossary = None
        review = None
        qa = None

        if mm24_first is not None and not budget_exceeded(run_started):
            mm24_second, step = timed_step("translate_mm24_repeat", lambda: translate_paragraph(mm24_target["id"]))
            step_reports.append(step)
        if mm24_first is not None and not budget_exceeded(run_started):
            slim_first, step = timed_step("translate_slim_first", lambda: translate_paragraph(slim_target["id"]))
            step_reports.append(step)
        if mm24_first is not None and not budget_exceeded(run_started):
            mm24_detail_after = get_paper_detail(mm24_id)
            updated_mm24_target = next(item for item in mm24_detail_after["paragraphs"] if item["id"] == mm24_target["id"])
            mm24_glossary, step = timed_step(
                "extract_mm24_glossary",
                lambda: extract_glossary_entries(
                    [
                        {
                            "id": updated_mm24_target["id"],
                            "text": updated_mm24_target["original_text"],
                            "translation": updated_mm24_target["translated_text"],
                        }
                    ]
                ),
            )
            step_reports.append(step)
        if mm24_first is not None and not budget_exceeded(run_started):
            review, step = timed_step(
                "review_mm24_translation",
                lambda: review_translation(
                    updated_mm24_target["id"],
                    "SiFSafer 框架首先接收原始语音，然后使用两个自监督语音表示模型来提取上游特征。",
                ),
            )
            step_reports.append(step)
        if mm24_first is not None and not budget_exceeded(run_started):
            qa, step = timed_step(
                "qa_mm24",
                lambda: answer_question(mm24_id, "What is the first step of the SiFSafer framework?", top_k=2),
            )
            step_reports.append(step)

        if budget_exceeded(run_started):
            step_reports.append(
                {
                    "step": "run_budget",
                    "status": "stopped",
                    "duration_seconds": round(time.perf_counter() - run_started, 3),
                    "error": "Total micro-retest time budget exceeded",
                }
            )

    finally:
        llm_client.timeout = original_timeout

    cache_after = llm_cache_count()
    payload = {
        "step_timeout_seconds": STEP_TIMEOUT_SECONDS,
        "total_timeout_seconds": TOTAL_TIMEOUT_SECONDS,
        "papers": {
            "mm24": {
                "paper_id": mm24_id,
                "title": mm24_detail["title"],
                "paragraph_count": len(mm24_detail["paragraphs"]),
                "target_paragraph": {
                    "index": mm24_target["paragraph_index"] + 1,
                    "page_number": mm24_target["page_number"],
                    "section_title": mm24_target["section_title"],
                    "word_count": len(mm24_target["original_text"].split()),
                    "source_preview": mm24_target["original_text"][:220],
                },
            },
            "slim": {
                "paper_id": slim_id,
                "title": slim_detail["title"],
                "paragraph_count": len(slim_detail["paragraphs"]),
                "target_paragraph": {
                    "index": slim_target["paragraph_index"] + 1,
                    "page_number": slim_target["page_number"],
                    "section_title": slim_target["section_title"],
                    "word_count": len(slim_target["original_text"].split()),
                    "source_preview": slim_target["original_text"][:220],
                },
            },
        },
        "llm_cache_counts": {
            "before": cache_before,
            "after": cache_after,
        },
        "steps": step_reports,
    }

    for name, value in (
        ("mm24_translation_preview", mm24_first["translation"][:220] if mm24_first else None),
        ("mm24_repeat_same_text", mm24_first["translation"] == mm24_second["translation"] if mm24_first and mm24_second else None),
        ("slim_translation_preview", slim_first["translation"][:220] if slim_first else None),
        ("glossary_term_count", len(mm24_glossary) if isinstance(mm24_glossary, list) else None),
        ("review_score", review["score"] if review else None),
        ("qa_confidence", qa["confidence"] if qa else None),
    ):
        payload[name] = value

    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
