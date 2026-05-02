from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any, Iterable

import httpx

from app.config import settings
from app.db import get_connection
from app.utils.json_utils import extract_json_payload


class DeepSeekClient:
    provider = "deepseek"

    def __init__(self) -> None:
        self.base_url = settings.deepseek_base_url
        self.model = settings.deepseek_model
        self.api_key = settings.deepseek_api_key
        self.timeout = settings.deepseek_timeout_seconds

    def _request_timeout(self, timeout_seconds: float | None) -> httpx.Timeout:
        total = timeout_seconds if timeout_seconds is not None else self.timeout
        return httpx.Timeout(timeout=total, connect=min(total, 10.0), read=total, write=min(total, 10.0), pool=min(total, 10.0))

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _cache_key(self, system_prompt: str, user_prompt: str, temperature: float) -> str:
        payload = {
            "provider": self.provider,
            "model": self.model,
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
            "temperature": temperature,
        }
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        timeout_seconds: float | None = None,
    ) -> str:
        cache_key = self._cache_key(system_prompt, user_prompt, temperature)
        with get_connection() as conn:
            row = conn.execute(
                "SELECT response_text FROM llm_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if row:
                return row[0]

        if not self.is_configured():
            raise RuntimeError("DeepSeek API key is not configured")

        payload = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        request_timeout = self._request_timeout(timeout_seconds)
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = httpx.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=request_timeout,
                )
                response.raise_for_status()
                data = response.json()
                content = data["choices"][0]["message"]["content"].strip()
                break
            except (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError, httpx.ReadTimeout) as exc:
                last_error = exc
                if attempt == 1:
                    raise
                time.sleep(1.0)
        else:
            assert last_error is not None
            raise last_error
        now = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache (cache_key, provider, model, prompt_hash, response_text, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (cache_key, self.provider, self.model, cache_key, content, now),
            )
            conn.commit()
        return content


client = DeepSeekClient()


def _coerce_score(value: Any) -> int:
    try:
        score = int(float(value))
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, score))


def _coerce_confidence(value: Any) -> str:
    candidate = str(value or "").strip().lower()
    if candidate in {"high", "medium", "low"}:
        return candidate
    return "low"


def repair_json_payload(raw_text: str, schema_hint: str) -> str:
    system_prompt = (
        "You repair malformed model outputs into strict JSON. "
        "Return valid JSON only. Do not include markdown fences or commentary."
    )
    user_prompt = json.dumps(
        {
            "schema_hint": schema_hint,
            "raw_text": raw_text,
        },
        ensure_ascii=False,
        indent=2,
    )
    return client.chat(system_prompt, user_prompt, temperature=0.0)


def parse_json_payload_with_repair(raw_text: str, schema_hint: str) -> tuple[Any, bool]:
    try:
        return extract_json_payload(raw_text), False
    except ValueError:
        repaired = repair_json_payload(raw_text, schema_hint)
        return extract_json_payload(repaired), True


def _chunked(items: list[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]


def _format_glossary_constraints(glossary_terms: list[dict[str, Any]] | None) -> str:
    if not glossary_terms:
        return ""
    lines = []
    for item in glossary_terms:
        term = str(item.get("term", "")).strip()
        translation = str(item.get("translation", "")).strip()
        if not term or not translation:
            continue
        lines.append(f"- {term} => {translation}")
    if not lines:
        return ""
    return "You must keep the following locked glossary translations consistent:\n" + "\n".join(lines)


def translate_paragraph_batch(
    paragraphs: list[dict[str, Any]],
    glossary_terms: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    schema_hint = '{"translations":[{"id":"...","translation":"..."}]}'
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You are an expert bilingual academic translator. Translate each English paragraph into accurate, natural, "
        "professional Simplified Chinese. Preserve scientific meaning, formulas, citations, and nuance. "
        "Return valid JSON only with the shape {\"translations\":[{\"id\":\"...\",\"translation\":\"...\"}]}. "
        "Prefer consistent Chinese terminology across the paper."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps({"paragraphs": paragraphs}, ensure_ascii=False, indent=2)
    content = client.chat(system_prompt, user_prompt)
    payload, _used_repair = parse_json_payload_with_repair(content, schema_hint)
    translations = payload.get("translations", []) if isinstance(payload, dict) else []
    valid: list[dict[str, str]] = []
    for item in translations:
        if not isinstance(item, dict):
            continue
        paragraph_id = str(item.get("id", "")).strip()
        translation = str(item.get("translation", "")).strip()
        if paragraph_id and translation:
            valid.append({"id": paragraph_id, "translation": translation})
    if valid:
        return valid

    fallback: list[dict[str, str]] = []
    for paragraph in paragraphs:
        fallback.append(
            {
                "id": paragraph["id"],
                "translation": translate_single_paragraph(paragraph["text"]),
            }
        )
    return fallback


def translate_single_paragraph(text: str) -> str:
    system_prompt = (
        "You are an expert bilingual academic translator. Translate the following English paragraph into accurate, "
        "natural, professional Simplified Chinese. Preserve terminology, formulas, citations, and tone. "
        "Return only the Chinese translation."
    )
    return client.chat(system_prompt, text)


def _selected_text_translation_prompts(text: str, glossary_terms: list[dict[str, Any]] | None = None) -> tuple[str, str, float]:
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You are an expert bilingual academic translator. Translate only the selected English text into accurate, "
        "natural, professional Simplified Chinese. Preserve terminology, formulas, citations, and nuance. "
        "Return only the Chinese translation, with no JSON and no commentary."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = text
    return system_prompt, user_prompt, 0.2


def translate_selected_text_plain(text: str, glossary_terms: list[dict[str, Any]] | None = None) -> str:
    system_prompt, user_prompt, temperature = _selected_text_translation_prompts(text, glossary_terms=glossary_terms)
    return client.chat(system_prompt, user_prompt, temperature=temperature, timeout_seconds=min(client.timeout, 45.0))


def cache_key_for_selected_text_translation(text: str, glossary_terms: list[dict[str, Any]] | None = None) -> str:
    system_prompt, user_prompt, temperature = _selected_text_translation_prompts(text, glossary_terms=glossary_terms)
    return client._cache_key(system_prompt, user_prompt, temperature)


def cache_key_for_translation_batch(
    paragraphs: list[dict[str, Any]],
    glossary_terms: list[dict[str, Any]] | None = None,
) -> str:
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You are an expert bilingual academic translator. Translate each English paragraph into accurate, natural, "
        "professional Simplified Chinese. Preserve scientific meaning, formulas, citations, and nuance. "
        "Return valid JSON only with the shape {\"translations\":[{\"id\":\"...\",\"translation\":\"...\"}]}. "
        "Prefer consistent Chinese terminology across the paper."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps({"paragraphs": paragraphs}, ensure_ascii=False, indent=2)
    return client._cache_key(system_prompt, user_prompt, 0.2)


def cache_key_for_glossary_extraction(
    paragraphs: list[dict[str, Any]],
    locked_terms: list[dict[str, Any]] | None = None,
) -> str:
    glossary_hint = _format_glossary_constraints(locked_terms)
    system_prompt = (
        "You build bilingual academic glossaries. From the paragraph batch, extract domain-specific terms, acronyms, "
        "and phrases that are useful for reading the paper. Return valid JSON only with the shape "
        "{\"terms\":[{\"term\":\"...\",\"translation\":\"...\",\"explanation\":\"...\",\"paragraph_ids\":[\"...\"]}]}. "
        "Keep entries concise and deduplicate obvious repeats. Respect any locked glossary translations already supplied."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps({"paragraphs": paragraphs}, ensure_ascii=False, indent=2)
    return client._cache_key(system_prompt, user_prompt, 0.2)


def cache_key_for_qa(
    question: str,
    contexts: list[dict[str, Any]],
    glossary_terms: list[dict[str, Any]] | None = None,
) -> str:
    schema_hint = '{"answer":"...","citations":["paragraph-id"],"confidence":"high|medium|low","answer_language":"zh-CN|en"}'
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You answer questions about a single academic paper. Use only the supplied context paragraphs. "
        "If the context is insufficient, say so explicitly. Respond in clear Simplified Chinese by default unless the user explicitly asks for another language. "
        "Return valid JSON only with the shape "
        "{\"answer\":\"...\",\"citations\":[\"paragraph-id\"],\"confidence\":\"high|medium|low\",\"answer_language\":\"zh-CN|en\"}."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps(
        {
            "question": question,
            "contexts": contexts,
        },
        ensure_ascii=False,
        indent=2,
    )
    return client._cache_key(system_prompt, user_prompt, 0.1)


def cache_key_for_review(
    source_text: str,
    reference_translation: str,
    user_translation: str,
    glossary_terms: list[dict[str, Any]] | None = None,
) -> str:
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You are a rigorous translation coach for academic English to Simplified Chinese. Score the user's translation on a 0-100 scale, "
        "identify the most important errors, provide a corrected translation, and explain the reasoning. "
        "Return valid JSON only with the shape "
        "{\"score\":0,\"dimension_scores\":{\"accuracy\":0,\"fluency\":0,\"terminology\":0},\"strengths\":[\"...\"],\"priority_improvements\":[\"...\"],\"error_analysis\":[{\"issue\":\"...\",\"severity\":\"high|medium|low\",\"source_fragment\":\"...\",\"user_fragment\":\"...\",\"advice\":\"...\"}],\"corrected_translation\":\"...\",\"explanation\":\"...\"}."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps(
        {
            "source_text": source_text,
            "reference_translation": reference_translation,
            "user_translation": user_translation,
        },
        ensure_ascii=False,
        indent=2,
    )
    return client._cache_key(system_prompt, user_prompt, 0.1)


def cache_key_for_text_explanation(text: str, paper_title: str = "") -> str:
    system_prompt = (
        "You explain selected academic text for a Chinese reader. "
        "Explain terminology, sentence meaning, and local context in concise Simplified Chinese. "
        "Return valid JSON only with the shape "
        "{\"explanation\":\"...\",\"key_points\":[\"...\"],\"answer_language\":\"zh-CN\"}."
    )
    user_prompt = json.dumps(
        {
            "paper_title": paper_title,
            "selected_text": text,
        },
        ensure_ascii=False,
        indent=2,
    )
    return client._cache_key(system_prompt, user_prompt, 0.1)


def explain_selected_text_payload(text: str, paper_title: str = "") -> dict[str, Any]:
    schema_hint = '{"explanation":"...","key_points":["..."],"answer_language":"zh-CN"}'
    system_prompt = (
        "You explain selected academic text for a Chinese reader. "
        "Explain terminology, sentence meaning, and local context in concise Simplified Chinese. "
        "Return valid JSON only with the shape "
        "{\"explanation\":\"...\",\"key_points\":[\"...\"],\"answer_language\":\"zh-CN\"}."
    )
    user_prompt = json.dumps(
        {
            "paper_title": paper_title,
            "selected_text": text,
        },
        ensure_ascii=False,
        indent=2,
    )
    content = client.chat(system_prompt, user_prompt, temperature=0.1)
    payload, _used_repair = parse_json_payload_with_repair(content, schema_hint)
    if isinstance(payload, dict):
        return payload
    return {
        "explanation": content,
        "key_points": [],
        "answer_language": "zh-CN",
    }


def extract_glossary_entries(
    paragraphs: list[dict[str, Any]],
    locked_terms: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    schema_hint = '{"terms":[{"term":"...","translation":"...","explanation":"...","paragraph_ids":["..."]}]}'
    glossary_hint = _format_glossary_constraints(locked_terms)
    system_prompt = (
        "You build bilingual academic glossaries. From the paragraph batch, extract domain-specific terms, acronyms, "
        "and phrases that are useful for reading the paper. Return valid JSON only with the shape "
        "{\"terms\":[{\"term\":\"...\",\"translation\":\"...\",\"explanation\":\"...\",\"paragraph_ids\":[\"...\"]}]}. "
        "Keep entries concise and deduplicate obvious repeats. Respect any locked glossary translations already supplied."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps({"paragraphs": paragraphs}, ensure_ascii=False, indent=2)
    content = client.chat(system_prompt, user_prompt)
    payload, _used_repair = parse_json_payload_with_repair(content, schema_hint)
    terms = payload.get("terms", []) if isinstance(payload, dict) else []
    valid: list[dict[str, Any]] = []
    for item in terms:
        if not isinstance(item, dict):
            continue
        term = str(item.get("term", "")).strip()
        translation = str(item.get("translation", "")).strip()
        explanation = str(item.get("explanation", "")).strip()
        paragraph_ids = item.get("paragraph_ids", [])
        if term and translation:
            valid.append(
                {
                    "term": term,
                    "translation": translation,
                    "explanation": explanation,
                    "paragraph_ids": [str(value) for value in paragraph_ids if str(value).strip()],
                }
            )
    return valid


def answer_question(
    question: str,
    contexts: list[dict[str, Any]],
    glossary_terms: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    schema_hint = '{"answer":"...","citations":["paragraph-id"],"confidence":"high|medium|low","answer_language":"zh-CN|en"}'
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You answer questions about a single academic paper. Use only the supplied context paragraphs. "
        "If the context is insufficient, say so explicitly. Respond in clear Simplified Chinese by default unless the user explicitly asks for another language. "
        "Return valid JSON only with the shape "
        "{\"answer\":\"...\",\"citations\":[\"paragraph-id\"],\"confidence\":\"high|medium|low\",\"answer_language\":\"zh-CN|en\"}."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps(
        {
            "question": question,
            "contexts": contexts,
        },
        ensure_ascii=False,
        indent=2,
    )
    content = client.chat(system_prompt, user_prompt, temperature=0.1)
    payload, _used_repair = parse_json_payload_with_repair(content, schema_hint)
    if isinstance(payload, dict) and payload.get("answer"):
        return {
            "answer": str(payload.get("answer", "")).strip(),
            "citations": [str(item) for item in payload.get("citations", [])],
            "confidence": _coerce_confidence(payload.get("confidence", "medium")),
            "answer_language": str(payload.get("answer_language", "zh-CN")).strip() or "zh-CN",
        }
    return {
        "answer": content,
        "citations": [context["id"] for context in contexts[:3]],
        "confidence": "low",
        "answer_language": "zh-CN",
    }


def review_translation(
    source_text: str,
    reference_translation: str,
    user_translation: str,
    glossary_terms: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    schema_hint = '{"score":0,"dimension_scores":{"accuracy":0,"fluency":0,"terminology":0},"strengths":["..."],"priority_improvements":["..."],"error_analysis":[{"issue":"...","severity":"high|medium|low","source_fragment":"...","user_fragment":"...","advice":"..."}],"corrected_translation":"...","explanation":"..."}'
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You are a rigorous translation coach for academic English to Simplified Chinese. Score the user's translation on a 0-100 scale, "
        "identify the most important errors, provide a corrected translation, and explain the reasoning. "
        "Return valid JSON only with the shape "
        "{\"score\":0,\"dimension_scores\":{\"accuracy\":0,\"fluency\":0,\"terminology\":0},\"strengths\":[\"...\"],\"priority_improvements\":[\"...\"],\"error_analysis\":[{\"issue\":\"...\",\"severity\":\"high|medium|low\",\"source_fragment\":\"...\",\"user_fragment\":\"...\",\"advice\":\"...\"}],\"corrected_translation\":\"...\",\"explanation\":\"...\"}."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    user_prompt = json.dumps(
        {
            "source_text": source_text,
            "reference_translation": reference_translation,
            "user_translation": user_translation,
        },
        ensure_ascii=False,
        indent=2,
    )
    content = client.chat(system_prompt, user_prompt, temperature=0.1)
    payload, _used_repair = parse_json_payload_with_repair(content, schema_hint)
    if isinstance(payload, dict):
        dimension_scores = payload.get("dimension_scores", {})
        if not isinstance(dimension_scores, dict):
            dimension_scores = {}
        return {
            "score": _coerce_score(payload.get("score", 0)),
            "error_analysis": payload.get("error_analysis", []) if isinstance(payload.get("error_analysis", []), list) else [],
            "dimension_scores": {
                "accuracy": _coerce_score(dimension_scores.get("accuracy", 0)),
                "fluency": _coerce_score(dimension_scores.get("fluency", 0)),
                "terminology": _coerce_score(dimension_scores.get("terminology", 0)),
            },
            "strengths": payload.get("strengths", []) if isinstance(payload.get("strengths", []), list) else [],
            "priority_improvements": payload.get("priority_improvements", []) if isinstance(payload.get("priority_improvements", []), list) else [],
            "corrected_translation": str(payload.get("corrected_translation", "")).strip(),
            "explanation": str(payload.get("explanation", "")).strip(),
        }
    raise ValueError("Unexpected review payload")
