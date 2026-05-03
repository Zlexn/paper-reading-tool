from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import quote, quote_plus

import httpx

from app.config import settings


REQUEST_TIMEOUT = httpx.Timeout(timeout=8.0, connect=3.0, read=8.0, write=3.0, pool=3.0)
NETWORK_DISABLED_MESSAGE = "外部参考文献元数据查询默认关闭；当前仅返回 PDF 已解析出的参考文献，不会补造下载链接。"
NO_LEGAL_DOWNLOAD_MESSAGE = "合法 PDF 下载链接未找到；已提供 DOI/论文主页等合法访问入口。"
NO_LEGAL_LINK_MESSAGE = "未找到可验证的合法访问链接。可以尝试开启外部学术搜索或检查参考文献信息是否完整。"
UNPAYWALL_NOT_CONFIGURED_MESSAGE = "未配置 Unpaywall 邮箱，开放获取全文发现能力受限。"
REFERENCE_SECTION_PATTERN = re.compile(r"\b(references|bibliography|works cited|literature cited)\b|参考文献", re.IGNORECASE)
NUMBERED_REFERENCE_PATTERN = re.compile(r"^\s*(?:\[\d+\]|\d+[.)])\s+")
DOI_PATTERN = re.compile(r"\b(?:doi:\s*)?(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
ARXIV_PATTERN = re.compile(r"\b(?:arxiv:)?(\d{4}\.\d{4,5}(?:v\d+)?|[a-z-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?)\b", re.IGNORECASE)
YEAR_PATTERN = re.compile(r"\b(19\d{2}|20\d{2})\b")
URL_PATTERN = re.compile(r"https?://[^\s\"<>]+", re.IGNORECASE)


def legal_link(label: str, url: str, link_type: str, source: str) -> dict[str, str]:
    return {
        "label": label,
        "url": url,
        "type": link_type,
        "source": source,
    }


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _clean_doi(value: str) -> str:
    doi = _clean_text(value).rstrip(".,;)")
    return doi


def _clean_url(value: str) -> str:
    return _clean_text(value).rstrip(".,;)")


def _metadata_query(item: dict[str, Any]) -> str:
    title = _clean_text(item.get("title"))
    if title:
        return title
    raw = _clean_text(NUMBERED_REFERENCE_PATTERN.sub("", str(item.get("raw") or "")))
    if not raw:
        return ""
    raw = DOI_PATTERN.sub("", raw)
    raw = URL_PATTERN.sub("", raw)
    parts = [part.strip() for part in re.split(r"\.\s+", raw) if part.strip()]
    for part in parts:
        if YEAR_PATTERN.fullmatch(part):
            continue
        if re.search(r"\b(?:journal|proceedings|conference|transactions|doi|arxiv|vol|no|pp)\b", part, re.IGNORECASE):
            continue
        if len(part.split()) >= 4:
            return part[:240]
    return raw[:240]


def _reference_section_started(section_title: str, text: str) -> bool:
    return bool(REFERENCE_SECTION_PATTERN.search(section_title) or REFERENCE_SECTION_PATTERN.fullmatch(text.strip(": ")))


def _reference_like(text: str) -> bool:
    if NUMBERED_REFERENCE_PATTERN.search(text):
        return True
    if DOI_PATTERN.search(text) or ARXIV_PATTERN.search(text):
        return True
    if YEAR_PATTERN.search(text) and re.search(r"\b[A-Z][A-Za-z'`-]+,\s+[A-Z]", text):
        return True
    return False


def _collect_reference_lines(paragraphs: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    in_reference_section = False
    for paragraph in paragraphs:
        section_title = _clean_text(paragraph.get("section_title"))
        text = _clean_text(paragraph.get("original_text"))
        if not text:
            continue
        if _reference_section_started(section_title, text):
            in_reference_section = True
            if REFERENCE_SECTION_PATTERN.fullmatch(text.strip(": ")):
                continue
        if in_reference_section:
            lines.append(text)

    if lines:
        return lines

    tail = paragraphs[-80:] if len(paragraphs) > 80 else paragraphs
    for paragraph in tail:
        text = _clean_text(paragraph.get("original_text"))
        if text and _reference_like(text):
            lines.append(text)
    return lines


def _split_reference_lines(lines: list[str]) -> list[str]:
    raw_text = "\n".join(lines)
    if not raw_text.strip():
        return []
    marked = re.sub(r"\n(?=\s*(?:\[\d+\]|\d+[.)])\s+)", "\n@@REF@@", raw_text)
    marked = re.sub(r"(?<!^)\s+(?=(?:\[\d+\]|\d+[.)])\s+[A-Z])", "\n@@REF@@", marked)
    candidates = [part for part in marked.split("@@REF@@") if part.strip()]
    if len(candidates) <= 1:
        candidates = lines

    references: list[str] = []
    current = ""
    for candidate in candidates:
        text = _clean_text(candidate)
        if not text:
            continue
        starts_new = bool(NUMBERED_REFERENCE_PATTERN.match(text))
        if starts_new and current:
            references.append(current)
            current = text
            continue
        if current and not starts_new and len(current.split()) < 28:
            current = f"{current} {text}"
            continue
        if current:
            references.append(current)
        current = text
    if current:
        references.append(current)

    cleaned: list[str] = []
    seen: set[str] = set()
    for item in references:
        normalized = _clean_text(NUMBERED_REFERENCE_PATTERN.sub("", item))
        if len(normalized.split()) < 4:
            continue
        key = normalized.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(normalized[:1600])
    return cleaned[:80]


def _extract_title(raw: str) -> str:
    quoted = re.search(r"[\"“](.*?)[\"”]", raw)
    if quoted and len(quoted.group(1).split()) >= 3:
        return _clean_text(quoted.group(1)).rstrip(".")
    without_prefix = NUMBERED_REFERENCE_PATTERN.sub("", raw)
    parts = [part.strip() for part in re.split(r"\.\s+", without_prefix) if part.strip()]
    for part in parts:
        words = part.split()
        if 4 <= len(words) <= 24 and not re.search(r"\b(?:proceedings|journal|conference|transactions|arxiv|doi)\b", part, re.IGNORECASE):
            return part.rstrip(".")
    return ""


def _extract_authors(raw: str) -> list[str]:
    before_year = YEAR_PATTERN.split(raw, maxsplit=1)[0]
    before_title = before_year.split(".")[0]
    pieces = re.split(r"\s*(?:,|;|\band\b|&)\s*", before_title)
    authors = [_clean_text(piece).strip(".") for piece in pieces]
    return [author for author in authors if author and len(author) <= 80][:8]


def _reference_item(raw: str) -> dict[str, Any]:
    doi_match = DOI_PATTERN.search(raw)
    arxiv_match = ARXIV_PATTERN.search(raw)
    url_match = URL_PATTERN.search(raw)
    year_match = YEAR_PATTERN.search(raw)
    doi = _clean_doi(doi_match.group(1)) if doi_match else ""
    arxiv_id = _clean_text(arxiv_match.group(1)).rstrip(".,;)") if arxiv_match else ""
    url = _clean_url(url_match.group(0)) if url_match else ""
    open_access_url = ""
    links: list[dict[str, str]] = []
    if arxiv_id:
        normalized_arxiv_id = arxiv_id.removeprefix("arXiv:").removeprefix("arxiv:")
        open_access_url = f"https://arxiv.org/pdf/{normalized_arxiv_id}"
        if not url:
            url = f"https://arxiv.org/abs/{normalized_arxiv_id}"
        links.append(legal_link("arXiv", f"https://arxiv.org/abs/{normalized_arxiv_id}", "record", "arxiv"))
        links.append(legal_link("arXiv PDF", open_access_url, "pdf", "arxiv"))
    elif doi:
        url = url or f"https://doi.org/{doi}"
        links.append(legal_link("DOI", f"https://doi.org/{doi}", "doi", "parsed"))
    elif url:
        links.append(legal_link("论文主页", url, "record", "parsed"))
    return {
        "raw": raw,
        "title": _extract_title(raw),
        "authors": _extract_authors(raw),
        "year": int(year_match.group(1)) if year_match else None,
        "venue": "",
        "doi": doi,
        "arxiv_id": arxiv_id,
        "url": url,
        "open_access_url": open_access_url,
        "links": links,
        "source": "parsed",
        "message": _link_message(open_access_url, links),
    }


def extract_references_from_paragraphs(paragraphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lines = _collect_reference_lines(paragraphs)
    raw_references = _split_reference_lines(lines)
    return [_reference_item(raw) for raw in raw_references]


def _semantic_headers() -> dict[str, str]:
    if not settings.semantic_scholar_api_key:
        return {}
    return {"x-api-key": settings.semantic_scholar_api_key}


def _merge_metadata(item: dict[str, Any], metadata: dict[str, Any]) -> dict[str, Any]:
    result = {**item}
    links = list(result.get("links") or [])
    external_ids = metadata.get("externalIds") if isinstance(metadata.get("externalIds"), dict) else {}
    title = _clean_text(metadata.get("title"))
    if title and not result.get("title"):
        result["title"] = title
    authors_payload = metadata.get("authors")
    if isinstance(authors_payload, list) and not result.get("authors"):
        authors = []
        for author in authors_payload[:8]:
            if isinstance(author, dict):
                name = _clean_text(author.get("name") or " ".join([_clean_text(author.get("given")), _clean_text(author.get("family"))]))
            else:
                name = _clean_text(author)
            if name:
                authors.append(name)
        result["authors"] = authors
    if isinstance(metadata.get("year"), int) and not result.get("year"):
        result["year"] = metadata["year"]
    venue = _clean_text(metadata.get("venue") or metadata.get("container-title"))
    if venue and not result.get("venue"):
        result["venue"] = venue
    doi = _clean_doi(metadata.get("doi") or metadata.get("DOI") or external_ids.get("DOI") or "")
    if doi and not result.get("doi"):
        result["doi"] = doi
        result["url"] = result.get("url") or f"https://doi.org/{doi}"
    if doi:
        links = _append_unique_link(links, legal_link("DOI", f"https://doi.org/{doi}", "doi", _clean_text(metadata.get("source")) or "crossref"))
    external_url = _clean_url(metadata.get("url") or metadata.get("URL") or "")
    if external_url and not result.get("url"):
        result["url"] = external_url
    if external_url:
        links = _append_unique_link(links, legal_link("论文记录", external_url, "record", _clean_text(metadata.get("source")) or "metadata"))
    open_access_pdf = metadata.get("openAccessPdf") if isinstance(metadata.get("openAccessPdf"), dict) else {}
    open_access_url = _clean_url(metadata.get("open_access_url") or (open_access_pdf.get("url") if isinstance(open_access_pdf, dict) else ""))
    if open_access_url:
        result["open_access_url"] = open_access_url
        link_source = _clean_text(metadata.get("source")) or "semantic_scholar"
        links = _append_unique_link(links, legal_link("Open Access PDF", open_access_url, "pdf", link_source))
    metadata_links = metadata.get("links", [])
    if isinstance(metadata_links, list):
        for raw_link in metadata_links:
            if not isinstance(raw_link, dict):
                continue
            url = _clean_url(raw_link.get("url") or raw_link.get("URL") or "")
            if not url:
                continue
            link_type = _clean_text(raw_link.get("type") or "")
            if link_type not in {"pdf", "doi", "record"}:
                content_type = _clean_text(raw_link.get("content-type") or raw_link.get("content_type") or "")
                link_type = "pdf" if "pdf" in content_type.lower() or url.lower().endswith(".pdf") else "record"
            label = _clean_text(raw_link.get("label")) or ("Open Access PDF" if link_type == "pdf" else "论文记录")
            links = _append_unique_link(links, legal_link(label, url, link_type, _clean_text(raw_link.get("source")) or _clean_text(metadata.get("source")) or "metadata"))
    result["links"] = links
    if not result.get("open_access_url"):
        result["open_access_url"] = _first_pdf_url(links)
    result["source"] = _clean_text(metadata.get("source")) or result.get("source") or "parsed"
    result["message"] = _link_message(str(result.get("open_access_url") or ""), links)
    return result


def _append_unique_link(links: list[dict[str, str]], link: dict[str, str]) -> list[dict[str, str]]:
    url = link.get("url", "")
    if not url:
        return links
    if any(existing.get("url") == url for existing in links):
        return links
    return [*links, link]


def _first_pdf_url(links: list[dict[str, str]]) -> str:
    for link in links:
        if link.get("type") == "pdf" and link.get("url"):
            return link["url"]
    return ""


def _link_message(open_access_url: str, links: list[dict[str, str]]) -> str:
    if open_access_url:
        return ""
    if links:
        return NO_LEGAL_DOWNLOAD_MESSAGE
    return NO_LEGAL_LINK_MESSAGE


def _semantic_lookup(client: httpx.Client, item: dict[str, Any]) -> dict[str, Any] | None:
    fields = "paperId,title,authors,year,venue,url,openAccessPdf,externalIds"
    doi = item.get("doi")
    if doi:
        response = client.get(
            f"https://api.semanticscholar.org/graph/v1/paper/DOI:{doi}",
            params={"fields": fields},
            headers=_semantic_headers(),
            timeout=REQUEST_TIMEOUT,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, dict):
            return {**payload, "source": "semantic_scholar"}
    title = _metadata_query(item)
    if title:
        response = client.get(
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params={"query": title, "limit": 1, "fields": fields},
            headers=_semantic_headers(),
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data", []) if isinstance(payload, dict) else []
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return {**data[0], "source": "semantic_scholar"}
    return None


def _crossref_lookup(client: httpx.Client, item: dict[str, Any]) -> dict[str, Any] | None:
    doi = item.get("doi")
    if doi:
        response = client.get(f"https://api.crossref.org/works/{quote(doi, safe='')}", timeout=REQUEST_TIMEOUT)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        payload = response.json()
        message = payload.get("message", {}) if isinstance(payload, dict) else {}
        if isinstance(message, dict):
            title_payload = message.get("title", [])
            title = title_payload[0] if isinstance(title_payload, list) and title_payload else ""
            venue_payload = message.get("container-title", [])
            venue = venue_payload[0] if isinstance(venue_payload, list) and venue_payload else ""
            return {
                "title": title,
                "authors": message.get("author", []),
                "year": _crossref_year(message),
                "venue": venue,
                "DOI": message.get("DOI", ""),
                "URL": message.get("URL", ""),
                "links": message.get("link", []),
                "source": "crossref",
            }
    title = _metadata_query(item)
    if not title:
        return None
    response = client.get(
        "https://api.crossref.org/works",
        params={"query.bibliographic": title, "rows": 1},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    items = payload.get("message", {}).get("items", []) if isinstance(payload, dict) else []
    if isinstance(items, list) and items and isinstance(items[0], dict):
        found = items[0]
        title_payload = found.get("title", [])
        venue_payload = found.get("container-title", [])
        return {
            "title": title_payload[0] if isinstance(title_payload, list) and title_payload else "",
            "authors": found.get("author", []),
            "year": _crossref_year(found),
            "venue": venue_payload[0] if isinstance(venue_payload, list) and venue_payload else "",
            "DOI": found.get("DOI", ""),
            "URL": found.get("URL", ""),
            "links": found.get("link", []),
            "source": "crossref",
        }
    return None


def _unpaywall_lookup(client: httpx.Client, item: dict[str, Any]) -> dict[str, Any] | None:
    doi = _clean_doi(item.get("doi") or "")
    if not doi or not settings.unpaywall_email:
        return None
    response = client.get(
        f"https://api.unpaywall.org/v2/{doi}",
        params={"email": settings.unpaywall_email},
        timeout=REQUEST_TIMEOUT,
    )
    if response.status_code == 404:
        return None
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        return None
    best = payload.get("best_oa_location") if isinstance(payload.get("best_oa_location"), dict) else {}
    pdf_url = _clean_url(best.get("url_for_pdf") if isinstance(best, dict) else "")
    landing_url = _clean_url(best.get("url") if isinstance(best, dict) else "")
    links = []
    if pdf_url:
        links.append(legal_link("Open Access PDF", pdf_url, "pdf", "unpaywall"))
    if landing_url:
        links.append(legal_link("Open Access 页面", landing_url, "record", "unpaywall"))
    return {
        "title": _clean_text(payload.get("title")),
        "doi": doi,
        "url": landing_url,
        "open_access_url": pdf_url,
        "links": links,
        "source": "unpaywall",
    }


def _merge_crossref_links(item: dict[str, Any], crossref_payload: dict[str, Any]) -> dict[str, Any]:
    result = _merge_metadata(item, crossref_payload)
    source_links = crossref_payload.get("links", [])
    links = list(result.get("links") or [])
    if isinstance(source_links, list):
        for raw_link in source_links:
            if not isinstance(raw_link, dict):
                continue
            url = _clean_url(raw_link.get("URL") or raw_link.get("url") or "")
            content_type = _clean_text(raw_link.get("content-type") or raw_link.get("content_type") or "")
            if not url:
                continue
            link_type = "pdf" if "pdf" in content_type.lower() or url.lower().endswith(".pdf") else "record"
            label = "Crossref PDF" if link_type == "pdf" else "Crossref 链接"
            links = _append_unique_link(links, legal_link(label, url, link_type, "crossref"))
    result["links"] = links
    result["open_access_url"] = result.get("open_access_url") or _first_pdf_url(links)
    result["message"] = _link_message(str(result.get("open_access_url") or ""), links)
    return result


def _crossref_year(item: dict[str, Any]) -> int | None:
    for key in ("published-print", "published-online", "published"):
        parts = item.get(key, {}).get("date-parts", []) if isinstance(item.get(key), dict) else []
        if parts and isinstance(parts[0], list) and parts[0]:
            try:
                return int(parts[0][0])
            except (TypeError, ValueError):
                return None
    return None


_REFERENCE_METADATA_CACHE: dict[tuple[str, int], dict[str, Any]] = {}


def references_response(
    paper_id: str,
    paragraphs: list[dict[str, Any]],
    enable_network: bool | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    safe_limit = max(1, min(int(limit or 30), 80))
    references = extract_references_from_paragraphs(paragraphs)[:safe_limit]
    network_enabled = (
        settings.related_papers_enable_network or settings.scholarly_search_enable_network
        if enable_network is None
        else enable_network
    )
    sources = ["parsed"]
    message = "已从 PDF 解析文本中保守提取参考文献；外部链接只来自 DOI、arXiv 或公开学术元数据。"
    if not references:
        message = "未能从当前解析文本中可靠识别参考文献；系统不会编造参考文献或下载链接。"
    if not network_enabled:
        message = f"{message} {NETWORK_DISABLED_MESSAGE}"
        if not references:
            message = f"{message} 未找到参考文献时，系统不会编造参考文献或下载链接。"
        return {
            "paper_id": paper_id,
            "ok": bool(references),
            "references": references,
            "message": message,
            "sources": sources,
            "duration_seconds": round(time.perf_counter() - started_at, 3),
            "cached": False,
        }

    cache_key = (paper_id, safe_limit)
    cached = _REFERENCE_METADATA_CACHE.get(cache_key)
    if cached:
        return {**cached, "cached": True}

    enriched = []
    errors: list[str] = []
    unpaywall_note = "" if settings.unpaywall_email else UNPAYWALL_NOT_CONFIGURED_MESSAGE
    with httpx.Client() as client:
        for item in references:
            current = item
            try:
                semantic = _semantic_lookup(client, current)
                if semantic:
                    current = _merge_metadata(current, semantic)
                    sources.append("semantic_scholar")
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(f"Semantic Scholar: {type(exc).__name__}")
            try:
                if not current.get("open_access_url") and (current.get("doi") or current.get("title")):
                    crossref = _crossref_lookup(client, current)
                    if crossref:
                        current = _merge_crossref_links(current, crossref)
                        sources.append("crossref")
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(f"Crossref: {type(exc).__name__}")
            try:
                if not current.get("open_access_url") and current.get("doi") and settings.unpaywall_email:
                    unpaywall = _unpaywall_lookup(client, current)
                    if unpaywall:
                        current = _merge_metadata(current, unpaywall)
                        sources.append("unpaywall")
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(f"Unpaywall: {type(exc).__name__}")
            enriched.append(current)

    unique_sources = list(dict.fromkeys(sources))
    if errors:
        message = f"{message} 部分外部元数据查询失败：{'; '.join(errors[:3])}。"
    if unpaywall_note:
        message = f"{message} {unpaywall_note}"
    response = {
        "paper_id": paper_id,
        "ok": bool(enriched),
        "references": enriched,
        "message": message,
        "sources": unique_sources,
        "duration_seconds": round(time.perf_counter() - started_at, 3),
        "cached": False,
        "source_url": f"https://search.crossref.org/?q={quote_plus(references[0]['title'] or references[0]['raw'])}" if references else "",
    }
    _REFERENCE_METADATA_CACHE[cache_key] = response
    return response
