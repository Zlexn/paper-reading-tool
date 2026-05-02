from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

from app.utils.text import derive_title, looks_like_caption, looks_like_section_heading, split_text_blocks


@dataclass(slots=True)
class ParsedParagraph:
    paragraph_index: int
    page_number: int
    section_title: str
    text: str


@dataclass(slots=True)
class ParsedPaper:
    title: str
    authors: str
    paragraphs: list[ParsedParagraph]


DEFAULT_SECTION = "Front Matter"


def parse_pdf(pdf_path: Path, display_name: str | None = None) -> ParsedPaper:
    reader = PdfReader(str(pdf_path))
    metadata = reader.metadata or {}
    paragraphs: list[ParsedParagraph] = []
    title = getattr(metadata, "title", "") or ""
    authors = getattr(metadata, "author", "") or ""
    current_section = DEFAULT_SECTION
    first_page_blocks: list[str] = []

    for page_index, page in enumerate(reader.pages, start=1):
        raw_text = page.extract_text() or ""
        blocks = split_text_blocks(raw_text)
        if page_index == 1:
            first_page_blocks = blocks[:]
        for block in blocks:
            if looks_like_section_heading(block):
                current_section = block.strip().strip(":")
                continue
            if looks_like_caption(block):
                continue
            if len(block.split()) < 4:
                continue
            paragraphs.append(
                ParsedParagraph(
                    paragraph_index=len(paragraphs),
                    page_number=page_index,
                    section_title=current_section,
                    text=block,
                )
            )

    if not title:
        fallback = display_name or pdf_path.stem.replace("_", " ")
        title = derive_title(first_page_blocks, fallback=fallback)
    return ParsedPaper(title=title, authors=authors, paragraphs=paragraphs)
