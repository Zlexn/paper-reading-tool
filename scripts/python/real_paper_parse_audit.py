from __future__ import annotations

import json
from pathlib import Path

from app.services.pdf_parser import DEFAULT_SECTION, parse_pdf


UUID_CHARS = set("0123456789abcdef-")
KNOWN_GOOD_SECTION_PATTERNS = (
    "abstract",
    "introduction",
    "background",
    "related work",
    "method",
    "methods",
    "experiment",
    "results",
    "discussion",
    "conclusion",
    "references",
    "appendix",
)


def looks_uuidish(value: str) -> bool:
    stripped = value.strip().lower()
    return len(stripped) >= 32 and set(stripped) <= UUID_CHARS and "-" in stripped


def title_looks_weak(title: str, filename: str) -> bool:
    lowered = title.lower().strip()
    if lowered == filename.lower().strip():
        return True
    if lowered.endswith(".pdf"):
        return True
    if lowered.startswith(("1-5 september", "17-21 august", "20-24 august", "2 nanyang technological university")):
        return True
    return False


def looks_reasonable_section(title: str) -> bool:
    lowered = title.lower()
    if any(pattern in lowered for pattern in KNOWN_GOOD_SECTION_PATTERNS):
        return True
    if lowered.startswith(("1 ", "1.", "i.", "ii.", "iii.", "iv.", "v.")) and any(
        pattern in lowered for pattern in ("introduction", "background", "related work", "method", "experiment", "results")
    ):
        return True
    if len(title.split()) >= 3 and sum(ch.isalpha() for ch in title) >= 6 and sum(ch.isdigit() for ch in title) <= 4:
        return True
    return False


def analyze_pdf(pdf_path: Path) -> dict:
    parsed = parse_pdf(pdf_path, display_name=pdf_path.name)
    paragraphs = parsed.paragraphs
    word_counts = [len(item.text.split()) for item in paragraphs]
    section_titles = [item.section_title for item in paragraphs]
    unique_sections = sorted(set(section_titles))

    section_noise = [
        title
        for title in unique_sections
        if title != DEFAULT_SECTION
        and (
            (not looks_reasonable_section(title) and len(title.split()) <= 2)
            or any(ch == "=" for ch in title)
            or sum(ch.isdigit() for ch in title) >= max(4, len(title) // 3)
            or (title.isupper() and not looks_reasonable_section(title))
        )
    ]

    findings: list[str] = []
    if not paragraphs:
        findings.append("no_paragraphs")
    if parsed.title == "Untitled Paper" or looks_uuidish(parsed.title) or title_looks_weak(parsed.title, pdf_path.name):
        findings.append("title_fallback_failed")
    if section_titles and all(title == DEFAULT_SECTION for title in section_titles):
        findings.append("all_front_matter")
    if word_counts and max(word_counts) > 190:
        findings.append("oversized_block")
    if len(section_noise) >= max(6, len(unique_sections) // 2):
        findings.append("section_noise")
    if len(unique_sections) <= 2 and len(paragraphs) >= 20:
        findings.append("low_section_diversity")

    return {
        "file": pdf_path.name,
        "title": parsed.title,
        "paragraph_count": len(paragraphs),
        "word_stats": {
            "min": min(word_counts) if word_counts else 0,
            "max": max(word_counts) if word_counts else 0,
            "avg": round(sum(word_counts) / len(word_counts), 1) if word_counts else 0.0,
        },
        "front_matter_ratio": round(
            sum(1 for title in section_titles if title == DEFAULT_SECTION) / max(1, len(section_titles)),
            3,
        ),
        "unique_section_count": len(unique_sections),
        "unique_sections_preview": unique_sections[:12],
        "reasonable_section_count": sum(1 for title in unique_sections if looks_reasonable_section(title)),
        "section_noise_samples": section_noise[:8],
        "findings": findings,
    }


def summarize(reports: list[dict]) -> dict:
    finding_counts: dict[str, int] = {}
    for report in reports:
        for finding in report["findings"]:
            finding_counts[finding] = finding_counts.get(finding, 0) + 1
    return {
        "paper_count": len(reports),
        "papers_with_findings": sum(1 for report in reports if report["findings"]),
        "finding_counts": finding_counts,
        "worst_max_block_files": [
            {
                "file": report["file"],
                "max_words": report["word_stats"]["max"],
            }
            for report in sorted(reports, key=lambda item: item["word_stats"]["max"], reverse=True)[:5]
        ],
    }


def main() -> None:
    paper_dir = Path("paper")
    if not paper_dir.exists():
        raise RuntimeError("Expected local paper directory at ./paper")

    pdfs = sorted(paper_dir.glob("*.pdf"))
    if not pdfs:
        raise RuntimeError("Expected at least one PDF in ./paper")

    reports = [analyze_pdf(path) for path in pdfs]
    payload = {
        "paper_dir": str(paper_dir.resolve()),
        "summary": summarize(reports),
        "reports": reports,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
