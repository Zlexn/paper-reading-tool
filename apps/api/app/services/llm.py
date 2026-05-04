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
        self._settings = settings

    @property
    def base_url(self) -> str:
        return self._settings.deepseek_base_url

    @property
    def model(self) -> str:
        return self._settings.deepseek_model

    @property
    def api_key(self) -> str:
        return self._settings.deepseek_api_key

    @property
    def timeout(self) -> float:
        return self._settings.deepseek_timeout_seconds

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

DEEP_ASSISTANT_PROMPT_VERSION = "deep-assistant-v1"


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


def _json_hash(payload: Any) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _coerce_string_list(value: Any, limit: int = 6) -> list[str]:
    if not isinstance(value, list):
        return []
    results: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text:
            results.append(text[:500])
        if len(results) >= limit:
            break
    return results


def _coerce_dict_list(value: Any, limit: int = 12) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    results: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        cleaned: dict[str, Any] = {}
        for key, raw_value in item.items():
            key_text = str(key or "").strip()
            if not key_text:
                continue
            if isinstance(raw_value, (str, int, float, bool)) or raw_value is None:
                cleaned[key_text] = raw_value
            elif isinstance(raw_value, list):
                cleaned[key_text] = _coerce_string_list(raw_value, limit=8)
            elif isinstance(raw_value, dict):
                cleaned[key_text] = {
                    str(nested_key): nested_value
                    for nested_key, nested_value in raw_value.items()
                    if isinstance(nested_value, (str, int, float, bool)) or nested_value is None
                }
        if cleaned:
            results.append(cleaned)
        if len(results) >= limit:
            break
    return results


def _deep_assistant_system_prompt() -> str:
    return (
        "你是严谨的学术论文阅读与检索助手。必须用简体中文回答。"
        "你只能使用用户提供的证据：当前论文摘录、选中 PDF 文本、已解析参考文献、合法链接元数据、"
        "相似论文检索结果、外部学术检索结果、锁定术语表。"
        "不得编造事实、引用、论文、作者、年份、venue、DOI、arXiv ID、URL 或合法 PDF 链接。"
        "除非证据中的合法元数据明确给出 PDF 链接，否则不得声称存在合法 PDF。"
        "DOI 页面只能称为合法访问入口，不能称为 PDF 下载。"
        "证据不足时必须明确说：根据当前论文内容和已检索资料，无法可靠判断。"
        "回答必须区分论文内证据、外部检索结果、综合解释、不确定或无法确认的信息。"
        "可以说明分析依据、判断依据或证据来自哪里，但不要输出隐藏推理过程或 chain-of-thought。"
        "返回严格 JSON，不要 markdown 代码围栏，不要额外解释。"
    )


def _intent_structure_requirements(intent: str) -> list[str]:
    if intent == "paper_summary":
        return ["研究问题", "核心方法", "数据/实验", "主要发现", "贡献", "局限", "适合继续追问的问题"]
    if intent == "method_explanation":
        return ["方法直觉", "pipeline / 步骤", "关键模块", "输入输出", "为什么这样设计", "可能弱点", "与常见方法的区别"]
    if intent == "contributions_limitations":
        return ["作者声称的贡献", "由实验支撑的贡献", "明确写出的局限", "根据方法/实验可推断的局限", "后续研究方向"]
    if intent == "references_lookup":
        return ["参考文献条目", "DOI / arXiv / OA / publisher links", "哪些链接是合法 PDF", "哪些只是合法访问入口", "哪些参考文献缺少合法链接"]
    if intent == "related_papers":
        return ["只列真实返回的论文", "title", "authors/year/venue if available", "why related", "legal link if available", "source"]
    if intent == "external_scholarly_search":
        return ["已检索到的结果", "推荐阅读顺序", "与当前论文的关系", "检索局限"]
    return ["直接回答用户问题", "说明论文内证据", "说明证据不足处", "给出可继续追问的问题"]


def _deep_assistant_user_prompt(
    *,
    paper_id: str,
    user_question: str,
    detected_intent: str,
    mode: str,
    selected_text: str,
    paper_metadata: dict[str, Any],
    context_pack: dict[str, Any],
    locked_glossary_terms: list[dict[str, Any]] | None = None,
    references: list[dict[str, Any]] | None = None,
    related_papers: list[dict[str, Any]] | None = None,
    external_results: list[dict[str, Any]] | None = None,
    legal_link_data: list[dict[str, Any]] | None = None,
) -> str:
    selected_hash = hashlib.sha256(selected_text.encode("utf-8")).hexdigest()
    context_hash = _json_hash(context_pack)
    external_hash = _json_hash(
        {
            "references": references or [],
            "related_papers": related_papers or [],
            "external_results": external_results or [],
            "legal_link_data": legal_link_data or [],
        }
    )
    payload = {
        "prompt_version": DEEP_ASSISTANT_PROMPT_VERSION,
        "cache_identity": {
            "paper_id": paper_id,
            "question": user_question,
            "intent": detected_intent,
            "mode": mode,
            "selected_text_sha256": selected_hash,
            "context_pack_sha256": context_hash,
            "external_results_sha256": external_hash,
        },
        "task": {
            "user_question": user_question,
            "detected_intent": detected_intent,
            "answer_language": "zh-CN",
            "required_structure": _intent_structure_requirements(detected_intent),
        },
        "strict_output_schema": {
            "answer": "string; Simplified Chinese; include the required intent structure when applicable",
            "confidence": "high|medium|low",
            "evidence": [
                {
                    "source": "paper|reference|related_paper|external_search|legal_link",
                    "id": "provided id/title/url only",
                    "quote": "short supporting excerpt if provided",
                    "reason": "why it supports the answer",
                }
            ],
            "paper_evidence": [
                {
                    "id": "provided paper context id only",
                    "section_title": "provided section title",
                    "page_number": "provided page number",
                    "quote": "short excerpt from provided paper text",
                    "reason": "why it matters",
                }
            ],
            "external_evidence": [
                {
                    "source": "semantic_scholar|arxiv|crossref|unpaywall|parsed|disabled|unavailable",
                    "title": "provided title only",
                    "url": "provided URL only",
                    "reason": "why it matters",
                }
            ],
            "limitations": "string; uncertainty and evidence gaps",
            "suggested_next_questions": ["short Chinese question"],
            "answer_language": "zh-CN",
        },
        "paper_metadata": paper_metadata,
        "locked_glossary_terms": locked_glossary_terms or [],
        "context_pack": context_pack,
        "references": references or [],
        "related_papers": related_papers or [],
        "external_scholarly_search_results": external_results or [],
        "legal_link_data": legal_link_data or [],
        "safety_rules": [
            "Use only provided evidence.",
            "Do not invent papers, citations, DOI, arXiv IDs, URLs, or legal PDF links.",
            "If external search is disabled or unavailable, state that and do not recommend fabricated papers.",
            "Never label a DOI page as a PDF download.",
            "Clearly state uncertainty when evidence is insufficient.",
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)


def cache_key_for_deep_assistant_answer(
    *,
    paper_id: str,
    user_question: str,
    detected_intent: str,
    mode: str,
    selected_text: str,
    paper_metadata: dict[str, Any],
    context_pack: dict[str, Any],
    locked_glossary_terms: list[dict[str, Any]] | None = None,
    references: list[dict[str, Any]] | None = None,
    related_papers: list[dict[str, Any]] | None = None,
    external_results: list[dict[str, Any]] | None = None,
    legal_link_data: list[dict[str, Any]] | None = None,
) -> str:
    return client._cache_key(
        _deep_assistant_system_prompt(),
        _deep_assistant_user_prompt(
            paper_id=paper_id,
            user_question=user_question,
            detected_intent=detected_intent,
            mode=mode,
            selected_text=selected_text,
            paper_metadata=paper_metadata,
            context_pack=context_pack,
            locked_glossary_terms=locked_glossary_terms,
            references=references,
            related_papers=related_papers,
            external_results=external_results,
            legal_link_data=legal_link_data,
        ),
        0.2,
    )


def synthesize_deep_assistant_answer(
    *,
    paper_id: str,
    user_question: str,
    detected_intent: str,
    selected_text: str = "",
    paper_metadata: dict[str, Any],
    context_pack: dict[str, Any],
    locked_glossary_terms: list[dict[str, Any]] | None = None,
    references: list[dict[str, Any]] | None = None,
    related_papers: list[dict[str, Any]] | None = None,
    external_results: list[dict[str, Any]] | None = None,
    legal_link_data: list[dict[str, Any]] | None = None,
    mode: str = "smart",
) -> dict[str, Any]:
    schema_hint = (
        '{"answer":"...","confidence":"high|medium|low","evidence":[],"paper_evidence":[],'
        '"external_evidence":[],"limitations":"...","suggested_next_questions":["..."],"answer_language":"zh-CN"}'
    )
    content = client.chat(
        _deep_assistant_system_prompt(),
        _deep_assistant_user_prompt(
            paper_id=paper_id,
            user_question=user_question,
            detected_intent=detected_intent,
            mode=mode,
            selected_text=selected_text,
            paper_metadata=paper_metadata,
            context_pack=context_pack,
            locked_glossary_terms=locked_glossary_terms,
            references=references,
            related_papers=related_papers,
            external_results=external_results,
            legal_link_data=legal_link_data,
        ),
        temperature=0.2,
        timeout_seconds=max(client.timeout, 90.0),
    )
    payload, _used_repair = parse_json_payload_with_repair(content, schema_hint)
    if not isinstance(payload, dict):
        payload = {}
    answer = str(payload.get("answer") or "").strip()
    if not answer:
        answer = "根据当前论文内容和已检索资料，无法可靠判断。"
    return {
        "answer": answer,
        "confidence": _coerce_confidence(payload.get("confidence", "low")),
        "evidence": _coerce_dict_list(payload.get("evidence"), limit=16),
        "paper_evidence": _coerce_dict_list(payload.get("paper_evidence"), limit=12),
        "external_evidence": _coerce_dict_list(payload.get("external_evidence"), limit=12),
        "limitations": str(payload.get("limitations") or "").strip(),
        "suggested_next_questions": _coerce_string_list(payload.get("suggested_next_questions"), limit=6),
        "answer_language": "zh-CN",
        "used_llm": True,
    }


def _review_translation_system_prompt(glossary_terms: list[dict[str, Any]] | None = None) -> str:
    glossary_hint = _format_glossary_constraints(glossary_terms)
    system_prompt = (
        "You are a rigorous translation coach for academic English to Simplified Chinese. "
        "All user-facing feedback values MUST be written in Simplified Chinese, including strengths, priority_improvements, "
        "error_analysis.issue, error_analysis.advice, corrected_translation, and explanation. "
        "The corrected_translation field MUST be a polished Simplified Chinese translation. "
        "Do not mix English narrative comments except unavoidable technical terms, source fragments, or user-provided fragments. "
        "Score the user's translation on a 0-100 scale, identify the most important errors, provide a corrected translation, "
        "and explain why the translation is wrong or incomplete. "
        "Return valid JSON only with the shape "
        "{\"score\":0,\"dimension_scores\":{\"accuracy\":0,\"fluency\":0,\"terminology\":0},\"strengths\":[\"中文优点\"],\"priority_improvements\":[\"中文改进建议\"],\"error_analysis\":[{\"issue\":\"中文问题说明\",\"severity\":\"high|medium|low\",\"source_fragment\":\"...\",\"user_fragment\":\"...\",\"advice\":\"中文修改建议\"}],\"corrected_translation\":\"中文修订译文\",\"explanation\":\"中文总体点评\"}."
    )
    if glossary_hint:
        system_prompt = f"{system_prompt}\n\n{glossary_hint}"
    return system_prompt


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
    system_prompt = _review_translation_system_prompt(glossary_terms)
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
    system_prompt = _review_translation_system_prompt(glossary_terms)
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
