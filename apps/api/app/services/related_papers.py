from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus
from xml.etree import ElementTree

import httpx

from app.config import settings


UNAVAILABLE_MESSAGE = "外部文献检索当前不可用；系统不会根据当前 PDF 猜测或编造相似论文。"
WEAK_METADATA_MESSAGE = "当前论文元数据不足，无法可靠检索相似论文。请确认 PDF 标题/摘要解析正常。"
NETWORK_DISABLED_MESSAGE = (
    "外部文献检索默认处于离线回归模式；启用 RELATED_PAPERS_ENABLE_NETWORK=true "
    "或 SCHOLARLY_SEARCH_ENABLE_NETWORK=true 后可检索 Semantic Scholar、arXiv 和 Crossref。"
)
REQUEST_TIMEOUT = httpx.Timeout(timeout=10.0, connect=4.0, read=10.0, write=4.0, pool=4.0)


@dataclass(slots=True)
class PaperMetadata:
    paper_id: str
    title: str
    authors: list[str]
    abstract: str
    doi: str
    arxiv_id: str
    keywords: list[str]
    original_filename: str


def unavailable_response(paper_id: str, query: str = "", message: str = UNAVAILABLE_MESSAGE) -> dict[str, Any]:
    return {
        "ok": False,
        "source": "unavailable",
        "papers": [],
        "message": message,
        "query": query,
        "source_url": "",
        "duration_seconds": 0.0,
    }


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _split_authors(value: Any) -> list[str]:
    text = _clean_text(value)
    if not text:
        return []
    parts = re.split(r"\s*(?:,|;|\band\b|&)\s*", text)
    return [part for part in (_clean_text(item) for item in parts) if part][:8]


def _is_weak_title(title: str) -> bool:
    normalized = _clean_text(title)
    if len(normalized) < 12:
        return True
    lowered = normalized.casefold()
    weak_exact = {"untitled", "unknown", "paper", "demo", "demo seed", "document", "pdf"}
    if lowered in weak_exact:
        return True
    if lowered.startswith(("demo_", "demo-", "test_", "test-", "sample_", "sample-")):
        return True
    uuid_like = re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", lowered)
    mostly_symbols = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", normalized)) < 8
    return bool(uuid_like or mostly_symbols)


def _first_abstract(paragraphs: list[dict[str, Any]]) -> str:
    for paragraph in paragraphs[:12]:
        section = _clean_text(paragraph.get("section_title")).casefold()
        text = _clean_text(paragraph.get("original_text"))
        if "abstract" in section and len(text) > 80:
            return text[:1600]
    return ""


def extract_metadata(paper: dict[str, Any]) -> PaperMetadata:
    paragraphs = paper.get("paragraphs", [])
    paragraph_list = paragraphs if isinstance(paragraphs, list) else []
    title = _clean_text(paper.get("title"))
    original_filename = _clean_text(paper.get("original_filename"))
    joined_text = "\n".join(_clean_text(item.get("original_text")) for item in paragraph_list[:40] if isinstance(item, dict))
    return PaperMetadata(
        paper_id=_clean_text(paper.get("id")),
        title=title,
        authors=_split_authors(paper.get("authors")),
        abstract=_first_abstract(paragraph_list),
        doi=_extract_doi(joined_text),
        arxiv_id=_extract_arxiv_id(joined_text),
        keywords=[],
        original_filename=original_filename,
    )


def _extract_doi(text: str) -> str:
    match = re.search(r"\b(?:doi:\s*)?(10\.\d{4,9}/[^\s\"<>]+)", text, re.IGNORECASE)
    return _clean_text(match.group(1)).rstrip(".,;)") if match else ""


def _extract_arxiv_id(text: str) -> str:
    match = re.search(r"\b(?:arxiv:)?(\d{4}\.\d{4,5}(?:v\d+)?)\b", text, re.IGNORECASE)
    return _clean_text(match.group(1)).rstrip(".,;)") if match else ""


def metadata_is_searchable(metadata: PaperMetadata) -> bool:
    return not _is_weak_title(metadata.title)


def _search_query(metadata: PaperMetadata, query: str | None) -> str:
    user_query = _clean_text(query)
    if user_query and not _looks_like_related_paper_question(user_query):
        return user_query
    if metadata.title:
        return metadata.title
    return ""


def _looks_like_related_paper_question(query: str) -> bool:
    return bool(
        re.search(
            r"相似(的)?论文|类似(的)?论文|相关(的)?论文|相似(的)?文献|类似(的)?文献|相关(的)?文献|类似方向|相似方向|同方向|还有哪些论文|推荐几篇|相关研究|related papers?|similar papers?|related work|literature",
            query,
            re.IGNORECASE,
        )
    )


def _semantic_headers() -> dict[str, str]:
    if not settings.semantic_scholar_api_key:
        return {}
    return {"x-api-key": settings.semantic_scholar_api_key}


def _semantic_result(item: dict[str, Any]) -> dict[str, Any] | None:
    title = _clean_text(item.get("title"))
    if not title:
        return None
    authors_payload = item.get("authors", [])
    authors = []
    if isinstance(authors_payload, list):
        authors = [_clean_text(author.get("name")) for author in authors_payload if isinstance(author, dict)]
        authors = [author for author in authors if author][:8]
    open_access_pdf = item.get("openAccessPdf") if isinstance(item.get("openAccessPdf"), dict) else {}
    pdf_url = _clean_text(open_access_pdf.get("url")) if isinstance(open_access_pdf, dict) else ""
    url = _clean_text(item.get("url")) or pdf_url
    external_ids = item.get("externalIds") if isinstance(item.get("externalIds"), dict) else {}
    doi = _clean_text(external_ids.get("DOI") if isinstance(external_ids, dict) else "")
    return {
        "id": _clean_text(item.get("paperId")),
        "title": title,
        "authors": authors,
        "year": item.get("year") if isinstance(item.get("year"), int) else None,
        "venue": _clean_text(item.get("venue")),
        "url": url,
        "abstract": _clean_text(item.get("abstract")),
        "citation_count": item.get("citationCount") if isinstance(item.get("citationCount"), int) else None,
        "doi": doi,
        "open_access_pdf": pdf_url,
        "source": "semantic_scholar",
        "reason": "",
    }


def _semantic_search(client: httpx.Client, query: str, limit: int) -> tuple[list[dict[str, Any]], str]:
    fields = "paperId,title,authors,year,venue,url,abstract,citationCount,openAccessPdf,externalIds"
    response = client.get(
        "https://api.semanticscholar.org/graph/v1/paper/search",
        params={"query": query, "limit": min(max(limit, 1), 20), "fields": fields},
        headers=_semantic_headers(),
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data", []) if isinstance(payload, dict) else []
    papers = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                paper = _semantic_result(item)
                if paper:
                    papers.append(paper)
    best_id = papers[0]["id"] if papers else ""
    return papers, best_id


def _semantic_recommendations(client: httpx.Client, semantic_id: str, limit: int) -> list[dict[str, Any]]:
    fields = "paperId,title,authors,year,venue,url,abstract,citationCount,openAccessPdf,externalIds"
    response = client.get(
        f"https://api.semanticscholar.org/recommendations/v1/papers/forpaper/{semantic_id}",
        params={"limit": min(max(limit, 1), 20), "fields": fields},
        headers=_semantic_headers(),
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("recommendedPapers", payload.get("papers", [])) if isinstance(payload, dict) else []
    papers = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                paper = _semantic_result(item)
                if paper:
                    papers.append(paper)
    return papers


def _arxiv_search(client: httpx.Client, query: str, limit: int) -> list[dict[str, Any]]:
    response = client.get(
        "https://export.arxiv.org/api/query",
        params={"search_query": f'all:"{query}"', "start": 0, "max_results": min(max(limit, 1), 20)},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    root = ElementTree.fromstring(response.text)
    ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    papers = []
    for entry in root.findall("atom:entry", ns):
        title = _clean_text(entry.findtext("atom:title", default="", namespaces=ns))
        if not title:
            continue
        authors = [
            _clean_text(author.findtext("atom:name", default="", namespaces=ns))
            for author in entry.findall("atom:author", ns)
        ]
        published = _clean_text(entry.findtext("atom:published", default="", namespaces=ns))
        year = int(published[:4]) if re.match(r"^\d{4}", published) else None
        papers.append(
            {
                "id": _clean_text(entry.findtext("atom:id", default="", namespaces=ns)),
                "title": title,
                "authors": [author for author in authors if author][:8],
                "year": year,
                "venue": "arXiv",
                "url": _clean_text(entry.findtext("atom:id", default="", namespaces=ns)),
                "abstract": _clean_text(entry.findtext("atom:summary", default="", namespaces=ns)),
                "citation_count": None,
                "doi": _clean_text(entry.findtext("arxiv:doi", default="", namespaces=ns)),
                "open_access_pdf": _arxiv_pdf_url(_clean_text(entry.findtext("atom:id", default="", namespaces=ns))),
                "source": "arxiv",
                "reason": "",
            }
        )
    return papers


def _crossref_search(client: httpx.Client, query: str, limit: int) -> list[dict[str, Any]]:
    select_fields = ",".join(
        [
            "DOI",
            "title",
            "author",
            "published-print",
                "published-online",
                "container-title",
                "URL",
                "link",
                "is-referenced-by-count",
                "abstract",
        ]
    )
    response = client.get(
        "https://api.crossref.org/works",
        params={"query.bibliographic": query, "rows": min(max(limit, 1), 20), "select": select_fields},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    items = payload.get("message", {}).get("items", []) if isinstance(payload, dict) else []
    papers = []
    if not isinstance(items, list):
        return papers
    for item in items:
        if not isinstance(item, dict):
            continue
        title_payload = item.get("title", [])
        title = _clean_text(title_payload[0] if isinstance(title_payload, list) and title_payload else "")
        if not title:
            continue
        authors = []
        author_payload = item.get("author", [])
        if isinstance(author_payload, list):
            for author in author_payload[:8]:
                if not isinstance(author, dict):
                    continue
                name = _clean_text(" ".join([_clean_text(author.get("given")), _clean_text(author.get("family"))]))
                if name:
                    authors.append(name)
        venue_payload = item.get("container-title", [])
        venue = _clean_text(venue_payload[0] if isinstance(venue_payload, list) and venue_payload else "")
        year = _crossref_year(item)
        papers.append(
            {
                "id": _clean_text(item.get("DOI")),
                "title": title,
                "authors": authors,
                "year": year,
                "venue": venue,
                "url": _clean_text(item.get("URL")),
                "abstract": _clean_text(re.sub(r"<[^>]+>", "", str(item.get("abstract", "")))),
                "citation_count": item.get("is-referenced-by-count") if isinstance(item.get("is-referenced-by-count"), int) else None,
                "doi": _clean_text(item.get("DOI")),
                "open_access_pdf": _crossref_pdf_link(item),
                "source": "crossref",
                "reason": "",
            }
        )
    return papers


def _arxiv_pdf_url(entry_id: str) -> str:
    match = re.search(r"arxiv\.org/abs/([^/?#]+)", entry_id)
    if not match:
        return ""
    return f"https://arxiv.org/pdf/{match.group(1)}"


def _crossref_pdf_link(item: dict[str, Any]) -> str:
    links = item.get("link", [])
    if not isinstance(links, list):
        return ""
    for link in links:
        if not isinstance(link, dict):
            continue
        url = _clean_text(link.get("URL") or link.get("url"))
        content_type = _clean_text(link.get("content-type") or link.get("content_type")).lower()
        if url and ("pdf" in content_type or url.lower().endswith(".pdf")):
            return url
    return ""


def _crossref_year(item: dict[str, Any]) -> int | None:
    for key in ("published-print", "published-online"):
        parts = item.get(key, {}).get("date-parts", []) if isinstance(item.get(key), dict) else []
        if parts and isinstance(parts[0], list) and parts[0]:
            try:
                return int(parts[0][0])
            except (TypeError, ValueError):
                return None
    return None


def _dedupe_and_explain(papers: list[dict[str, Any]], metadata: PaperMetadata, limit: int) -> list[dict[str, Any]]:
    current_title = metadata.title.casefold()
    seen: set[str] = set()
    results = []
    for paper in papers:
        title = _clean_text(paper.get("title"))
        if not title or title.casefold() == current_title:
            continue
        key = _clean_text(paper.get("doi")).casefold() or _clean_text(paper.get("url")).casefold() or title.casefold()
        if key in seen:
            continue
        seen.add(key)
        source = _clean_text(paper.get("source")) or "external"
        paper["reason"] = _related_reason(paper, metadata)
        paper["source"] = source
        paper["open_access_pdf"] = _clean_text(paper.get("open_access_pdf"))
        results.append(paper)
        if len(results) >= limit:
            break
    return results


def _related_reason(paper: dict[str, Any], metadata: PaperMetadata) -> str:
    bits = []
    if paper.get("source") == "semantic_scholar":
        bits.append("来自 Semantic Scholar 对当前论文标题的检索或推荐结果")
    elif paper.get("source") == "arxiv":
        bits.append("来自 arXiv 与当前论文标题/主题相近的公开记录")
    elif paper.get("source") == "crossref":
        bits.append("来自 Crossref 书目信息检索结果")
    if metadata.authors and set(author.casefold() for author in metadata.authors) & set(str(author).casefold() for author in paper.get("authors", [])):
        bits.append("作者信息有交集")
    if metadata.title:
        bits.append("题名或摘要主题与当前论文相近")
    return "；".join(bits) + "。"


def search_external_scholarly(
    query: str,
    limit: int = 8,
    enable_network: bool | None = None,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    safe_limit = max(1, min(int(limit or 8), 12))
    search_query = _clean_text(query)
    if not search_query:
        return {
            **unavailable_response("", "", "请提供要检索的研究方向或关键词；系统不会凭空生成论文列表。"),
            "duration_seconds": round(time.perf_counter() - started_at, 3),
        }
    network_enabled = settings.scholarly_search_enable_network if enable_network is None else enable_network
    if not network_enabled:
        return {
            **unavailable_response("", search_query, NETWORK_DISABLED_MESSAGE),
            "duration_seconds": round(time.perf_counter() - started_at, 3),
        }

    cache_key = ("external", search_query.casefold(), safe_limit)
    cached = _CACHE.get(cache_key)
    if cached:
        return {**cached, "cached": True}

    errors: list[str] = []
    metadata = PaperMetadata("", search_query, [], "", "", "", [], "")
    with httpx.Client() as client:
        try:
            papers = _dedupe_and_explain(_semantic_search(client, search_query, safe_limit + 3)[0], metadata, safe_limit)
            if papers:
                response = _ok_response("semantic_scholar", papers, search_query, f"https://www.semanticscholar.org/search?q={quote_plus(search_query)}", started_at)
                _CACHE[cache_key] = response
                return response
        except (httpx.HTTPError, ValueError, ElementTree.ParseError) as exc:
            errors.append(f"Semantic Scholar: {type(exc).__name__}")

        try:
            papers = _dedupe_and_explain(_arxiv_search(client, search_query, safe_limit + 3), metadata, safe_limit)
            if papers:
                response = _ok_response("arxiv", papers, search_query, "https://arxiv.org/search/?query=" + quote_plus(search_query), started_at)
                _CACHE[cache_key] = response
                return response
        except (httpx.HTTPError, ValueError, ElementTree.ParseError) as exc:
            errors.append(f"arXiv: {type(exc).__name__}")

        try:
            papers = _dedupe_and_explain(_crossref_search(client, search_query, safe_limit + 3), metadata, safe_limit)
            if papers:
                response = _ok_response("crossref", papers, search_query, "https://search.crossref.org/?q=" + quote_plus(search_query), started_at)
                _CACHE[cache_key] = response
                return response
        except (httpx.HTTPError, ValueError) as exc:
            errors.append(f"Crossref: {type(exc).__name__}")

    message = UNAVAILABLE_MESSAGE
    if errors:
        message = f"{UNAVAILABLE_MESSAGE} 最近一次错误：{'; '.join(errors[:3])}。"
    return {
        **unavailable_response("", search_query, message),
        "duration_seconds": round(time.perf_counter() - started_at, 3),
    }


_CACHE: dict[tuple[str, str, int], dict[str, Any]] = {}


def search_related_papers(
    paper: dict[str, Any],
    query: str | None = None,
    limit: int = 8,
    enable_network: bool | None = None,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    metadata = extract_metadata(paper)
    safe_limit = max(1, min(int(limit or 8), 12))
    search_query = _search_query(metadata, query)
    if not metadata_is_searchable(metadata) or not search_query:
        return {
            **unavailable_response(metadata.paper_id, search_query, WEAK_METADATA_MESSAGE),
            "duration_seconds": round(time.perf_counter() - started_at, 3),
        }
    network_enabled = (
        settings.related_papers_enable_network or settings.scholarly_search_enable_network
        if enable_network is None
        else enable_network
    )
    if not network_enabled:
        return {
            **unavailable_response(metadata.paper_id, search_query, NETWORK_DISABLED_MESSAGE),
            "duration_seconds": round(time.perf_counter() - started_at, 3),
        }

    cache_key = (metadata.paper_id, search_query.casefold(), safe_limit)
    cached = _CACHE.get(cache_key)
    if cached:
        return {**cached, "cached": True}

    errors: list[str] = []
    source_url = f"https://www.semanticscholar.org/search?q={quote_plus(search_query)}"
    with httpx.Client() as client:
        try:
            semantic_papers, semantic_id = _semantic_search(client, search_query, safe_limit + 3)
            if semantic_id:
                recommended = _semantic_recommendations(client, semantic_id, safe_limit + 3)
                semantic_papers = recommended or semantic_papers
            papers = _dedupe_and_explain(semantic_papers, metadata, safe_limit)
            if papers:
                response = _ok_response("semantic_scholar", papers, search_query, source_url, started_at)
                _CACHE[cache_key] = response
                return response
        except (httpx.HTTPError, ValueError, ElementTree.ParseError) as exc:
            errors.append(f"Semantic Scholar: {type(exc).__name__}")

        try:
            arxiv_papers = _dedupe_and_explain(_arxiv_search(client, search_query, safe_limit + 3), metadata, safe_limit)
            if arxiv_papers:
                response = _ok_response("arxiv", arxiv_papers, search_query, "https://arxiv.org/search/?query=" + quote_plus(search_query), started_at)
                _CACHE[cache_key] = response
                return response
        except (httpx.HTTPError, ValueError, ElementTree.ParseError) as exc:
            errors.append(f"arXiv: {type(exc).__name__}")

        try:
            crossref_papers = _dedupe_and_explain(_crossref_search(client, search_query, safe_limit + 3), metadata, safe_limit)
            if crossref_papers:
                response = _ok_response("crossref", crossref_papers, search_query, "https://search.crossref.org/?q=" + quote_plus(search_query), started_at)
                _CACHE[cache_key] = response
                return response
        except (httpx.HTTPError, ValueError) as exc:
            errors.append(f"Crossref: {type(exc).__name__}")

    message = UNAVAILABLE_MESSAGE
    if errors:
        message = f"{UNAVAILABLE_MESSAGE} 最近一次错误：{'; '.join(errors[:3])}。"
    return {
        **unavailable_response(metadata.paper_id, search_query, message),
        "duration_seconds": round(time.perf_counter() - started_at, 3),
    }


def _ok_response(source: str, papers: list[dict[str, Any]], query: str, source_url: str, started_at: float) -> dict[str, Any]:
    return {
        "ok": True,
        "source": source,
        "papers": papers,
        "message": "以下结果来自外部公开学术元数据源；未找到的字段会留空，系统不会补造论文。",
        "query": query,
        "source_url": source_url,
        "duration_seconds": round(time.perf_counter() - started_at, 3),
        "cached": False,
    }
