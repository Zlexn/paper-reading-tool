from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable


COMMON_HEADINGS = {
    "abstract",
    "keywords",
    "index terms",
    "introduction",
    "background",
    "related work",
    "method",
    "methods",
    "methodology",
    "experiment",
    "experiments",
    "results",
    "discussion",
    "conclusion",
    "conclusions",
    "acknowledgements",
    "acknowledgments",
    "references",
    "appendix",
}

HEADING_PREFIXES = (
    "abstract",
    "keywords",
    "index terms",
    "introduction",
    "related work",
    "method",
    "methods",
    "methodology",
    "approach",
    "overview",
    "experiments",
    "experimental setup",
    "results",
    "discussion",
    "conclusion",
    "conclusions",
    "limitations",
    "references",
    "appendix",
)


@dataclass(slots=True)
class AlignmentReport:
    wer: float
    accuracy_score: float
    missing_words: list[str]
    extra_words: list[str]
    substitutions: list[dict[str, str]]


_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_UUID_STEM_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.IGNORECASE)
_UUID_PREFIX_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\s+", re.IGNORECASE)
_PAGE_NOISE_RE = re.compile(
    r"(?:^|\s)(?:MM\s[’']?\d{2}|NeurIPS\s+\d{4}|arXiv:\S+|Proceedings of|Conference on|Published as a conference paper|"
    r"IEEE TRANSACTIONS|JOURNAL OF|ACM ISBN|INTERSPEECH\s+\d{4}|October\s+\d{1,2}|Melbourne|VIC|Australia|"
    r"\d{1,2}-\d{1,2}\s+\w+\s+\d{4})(?:\s|$)",
    re.IGNORECASE,
)

MAX_WORDS_PER_BLOCK = 180
MIN_WORDS_PER_BLOCK = 35


def normalize_block(block: str) -> str:
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    normalized: list[str] = []
    for line in lines:
        if normalized and normalized[-1].endswith("-"):
            normalized[-1] = normalized[-1][:-1] + line
        else:
            normalized.append(line)
    text = " ".join(normalized)
    text = re.sub(r"\s+", " ", text)
    text = _UUID_PREFIX_RE.sub("", text)
    return text.strip()


def _should_skip_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if len(stripped) <= 4 and stripped.isdigit():
        return True
    if len(stripped.split()) >= 6 and _PAGE_NOISE_RE.search(stripped):
        return True
    return False


def _clean_lines(text: str) -> list[str]:
    lines = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if _should_skip_line(stripped):
            continue
        lines.append(stripped)
    return lines


def _looks_like_title_candidate(text: str) -> bool:
    stripped = normalize_block(text)
    if not stripped:
        return False
    if len(stripped) > 220:
        return False
    words = stripped.split()
    if len(words) < 4 or len(words) > 24:
        return False
    if stripped.endswith("."):
        return False
    if _PAGE_NOISE_RE.search(stripped):
        return False
    if "@" in stripped or "{" in stripped or "}" in stripped:
        return False
    lower = stripped.lower().strip(":")
    if lower in COMMON_HEADINGS:
        return False
    words = stripped.split()
    alpha_chars = [ch for ch in stripped if ch.isalpha()]
    alpha_words = [word for word in words if any(ch.isalpha() for ch in word)]
    if not alpha_chars or not alpha_words:
        return False
    titleish_words = 0
    for word in alpha_words:
        letters = [ch for ch in word if ch.isalpha()]
        if not letters:
            continue
        if all(ch.isupper() for ch in letters) or letters[0].isupper():
            titleish_words += 1
    uppercase_ratio = sum(1 for ch in alpha_chars if ch.isupper()) / len(alpha_chars)
    titleish_ratio = titleish_words / len(alpha_words)
    return stripped.istitle() or uppercase_ratio >= 0.45 or titleish_ratio >= 0.7


def looks_like_caption(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return bool(re.match(r"^(figure|table)\s+\d+[:.]", stripped, re.IGNORECASE))


def _looks_like_person_name_line(text: str) -> bool:
    stripped = normalize_block(text)
    if not stripped or any(token in stripped for token in ("@", "{", "}", ":", ".", ",")):
        return False
    words = stripped.split()
    if len(words) < 2 or len(words) > 10:
        return False
    for word in words:
        letters = [ch for ch in word if ch.isalpha()]
        if not letters:
            return False
        if not letters[0].isupper():
            return False
    return True


def _looks_like_affiliation_line(text: str) -> bool:
    stripped = normalize_block(text).lower()
    if not stripped:
        return False
    if any(token in stripped for token in ("@", "{", "}", ".edu", "inc", "university", "institute", "school", "department", "lab")):
        return True
    return False


def _consume_split_uppercase_word(tokens: list[str], start_index: int) -> tuple[str | None, int]:
    if not re.fullmatch(r"[A-Z]", tokens[start_index]):
        return None, start_index

    pieces: list[str] = []
    index = start_index
    while index < len(tokens) and re.fullmatch(r"[A-Z]", tokens[index]):
        pieces.append(tokens[index])
        index += 1

    if index >= len(tokens):
        return None, start_index

    tail = tokens[index]
    tail_letters = "".join(ch for ch in tail if ch.isalpha())
    if not tail_letters.isupper() or len(tail_letters) < 2 or any(ch.isdigit() for ch in tail):
        return None, start_index

    pieces.append(tail)
    return "".join(pieces), index + 1


def normalize_heading_text(text: str) -> str:
    stripped = normalize_block(text)
    if not stripped:
        return ""
    stripped = re.sub(r":(?=[A-Za-z])", ": ", stripped)
    tokens = stripped.split()
    repaired: list[str] = []
    index = 0
    while index < len(tokens):
        merged, next_index = _consume_split_uppercase_word(tokens, index)
        if merged is not None:
            repaired.append(merged)
            index = next_index
            continue
        repaired.append(tokens[index])
        index += 1
    text = " ".join(repaired)
    text = re.sub(r"\s+([:;,.])", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _looks_like_data_heavy_line(text: str) -> bool:
    tokens = text.split()
    if not tokens:
        return False
    digit_tokens = sum(1 for token in tokens if any(ch.isdigit() for ch in token))
    short_upper_tokens = sum(
        1
        for token in tokens
        if token.isupper() and 1 <= len(token) <= 4 and any(ch.isalpha() for ch in token)
    )
    if digit_tokens >= 2 and digit_tokens >= max(2, len(tokens) // 3):
        return True
    if short_upper_tokens >= 3 and digit_tokens >= 1:
        return True
    if len(tokens) <= 2 and all(token.isupper() for token in tokens if any(ch.isalpha() for ch in token)):
        return True
    return False


def _combine_title_lines(lines: list[str]) -> tuple[str, int]:
    if not lines:
        return "", 0
    filtered_lines = [line for line in lines if not _UUID_STEM_RE.match(normalize_block(line))]
    if not filtered_lines:
        return "", 0
    best = ""
    consumed = 0
    limit = min(4, len(filtered_lines))
    for count in range(1, limit + 1):
        candidate = normalize_block(" ".join(filtered_lines[:count]))
        if _looks_like_title_candidate(candidate):
            best = candidate
            consumed = count
            if count + 1 < len(filtered_lines):
                next_line = filtered_lines[count]
                after_next = filtered_lines[count + 1]
                if _looks_like_person_name_line(next_line) and _looks_like_affiliation_line(after_next):
                    break
            continue
        if count == 1 and filtered_lines[0].endswith(("-", ":")):
            continue
        if count <= 2:
            continue
        break
    return best, consumed


def _split_oversized_block(block: str) -> list[str]:
    text = normalize_block(block)
    if not text:
        return []
    words = text.split()
    if len(words) <= MAX_WORDS_PER_BLOCK:
        return [text]

    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", text)
    if len(sentences) == 1:
        sentences = re.split(r"(?<=;)\s+(?=[A-Z0-9(])", text)
    if len(sentences) == 1:
        midpoint = len(words) // 2
        return [
            normalize_block(" ".join(words[:midpoint])),
            normalize_block(" ".join(words[midpoint:])),
        ]

    chunks: list[str] = []
    current: list[str] = []
    current_words = 0
    for sentence in sentences:
        sentence = normalize_block(sentence)
        if not sentence:
            continue
        sentence_words = len(sentence.split())
        if current and current_words + sentence_words > MAX_WORDS_PER_BLOCK and current_words >= MIN_WORDS_PER_BLOCK:
            chunks.append(normalize_block(" ".join(current)))
            current = [sentence]
            current_words = sentence_words
            continue
        current.append(sentence)
        current_words += sentence_words
    if current:
        chunks.append(normalize_block(" ".join(current)))

    if len(chunks) <= 1:
        midpoint = len(words) // 2
        return [
            normalize_block(" ".join(words[:midpoint])),
            normalize_block(" ".join(words[midpoint:])),
        ]
    return [chunk for chunk in chunks if chunk]


def split_text_blocks(text: str) -> list[str]:
    if not text:
        return []
    lines = _clean_lines(text)
    if not lines:
        return []

    blocks: list[str] = []
    current_lines: list[str] = []
    for line in lines:
        if looks_like_heading(line) or looks_like_caption(line):
            if current_lines:
                blocks.append(normalize_block(" ".join(current_lines)))
                current_lines = []
            blocks.append(normalize_block(line))
            continue
        current_lines.append(line)
        if line.endswith((".", "?", "!")) and len(" ".join(current_lines).split()) >= MIN_WORDS_PER_BLOCK:
            blocks.append(normalize_block(" ".join(current_lines)))
            current_lines = []
    if current_lines:
        blocks.append(normalize_block(" ".join(current_lines)))

    expanded: list[str] = []
    for block in blocks:
        expanded.extend(_split_oversized_block(block))
    return [block for block in expanded if block]


def looks_like_heading(text: str) -> bool:
    stripped = normalize_heading_text(text)
    if not stripped:
        return False
    if len(stripped) > 120:
        return False
    if looks_like_caption(stripped):
        return False
    if _PAGE_NOISE_RE.search(stripped):
        return False
    if "@" in stripped or "{" in stripped or "}" in stripped:
        return False
    if "=" in stripped:
        return False
    if re.match(r"^(19|20)\d{2}[.)]?\s", stripped):
        return False
    if _looks_like_data_heavy_line(stripped):
        return False
    lower = stripped.lower().strip(":")
    if lower in COMMON_HEADINGS:
        return True
    if any(lower.startswith(prefix + " ") or lower == prefix for prefix in HEADING_PREFIXES):
        return True
    numbered = re.match(r"^(\d+|[ivxIVX]+)(\.\d+)*[.)]?\s+(.*)$", stripped)
    if numbered:
        remainder = numbered.group(3).strip()
        remainder_words = remainder.split()
        if not remainder or len(remainder_words) > 14:
            return False
        if "," in remainder:
            return False
        if ":" in remainder:
            left, _, right = remainder.partition(":")
            if len(right.split()) > 3:
                return False
            if right and right.strip() and right.strip()[0].islower():
                return False
        if re.search(r"\b(we|our|this|these|those|they|the)\b", remainder.lower()) and len(remainder_words) > 8:
            return False
        if sum(1 for word in remainder_words if any(ch.isdigit() for ch in word)) >= 2:
            return False
        return True
    words = stripped.split()
    if 1 <= len(words) <= 12 and stripped == stripped.upper() and any(ch.isalpha() for ch in stripped):
        if len(words) > 4 and lower not in COMMON_HEADINGS and not any(lower.startswith(prefix + " ") or lower == prefix for prefix in HEADING_PREFIXES):
            return False
        return True
    alpha_chars = [ch for ch in stripped if ch.isalpha()]
    if alpha_chars:
        uppercase_ratio = sum(1 for ch in alpha_chars if ch.isupper()) / len(alpha_chars)
        if uppercase_ratio > 0.8 and len(words) <= 12:
            return True
    if stripped.istitle() and len(words) <= 8 and not stripped.endswith(".") and "," not in stripped:
        return True
    return False


def looks_like_section_heading(text: str) -> bool:
    stripped = normalize_heading_text(text)
    if not looks_like_heading(stripped):
        return False
    if looks_like_caption(stripped):
        return False
    if _PAGE_NOISE_RE.search(stripped):
        return False
    if _looks_like_data_heavy_line(stripped):
        return False
    if "@" in stripped or "{" in stripped or "}" in stripped:
        return False
    if "=" in stripped:
        return False
    if stripped.endswith("."):
        return False
    words = stripped.split()
    lower = stripped.lower().strip(":")
    if lower in COMMON_HEADINGS or any(lower.startswith(prefix + " ") or lower == prefix for prefix in HEADING_PREFIXES):
        return True
    if re.match(r"^(\d+|[ivxIVX]+)(\.\d+)*[.)]?\s+[A-Z]", stripped):
        return len(words) <= 12
    if stripped == stripped.upper() and len(words) <= 8:
        return True
    return False


def derive_title(blocks: Iterable[str], fallback: str) -> str:
    normalized_blocks = [
        normalize_heading_text(block)
        for block in blocks
        if normalize_heading_text(block) and not _UUID_STEM_RE.match(normalize_heading_text(block))
    ]
    title, consumed = _combine_title_lines(normalized_blocks[:4])
    if title:
        return title

    for block in normalized_blocks[consumed:]:
        if _looks_like_title_candidate(block):
            return block
    clean_fallback = normalize_block(fallback.replace("_", " ")) if fallback else ""
    if clean_fallback and not _UUID_STEM_RE.match(clean_fallback):
        return clean_fallback
    return "Untitled Paper"


def tokenize_words(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def build_match_query(question: str) -> str:
    tokens = tokenize_words(question)
    if not tokens:
        return '"paper"'
    unique_tokens: list[str] = []
    for token in tokens:
        if token not in unique_tokens:
            unique_tokens.append(token)
    return " OR ".join(f'"{token}"*' for token in unique_tokens[:12])


def align_tokens(reference_text: str, hypothesis_text: str) -> AlignmentReport:
    reference = tokenize_words(reference_text)
    hypothesis = tokenize_words(hypothesis_text)
    rows = len(reference) + 1
    cols = len(hypothesis) + 1

    dp = [[0] * cols for _ in range(rows)]
    backtrace: list[list[str | None]] = [[None] * cols for _ in range(rows)]

    for i in range(1, rows):
        dp[i][0] = i
        backtrace[i][0] = "delete"
    for j in range(1, cols):
        dp[0][j] = j
        backtrace[0][j] = "insert"

    for i in range(1, rows):
        for j in range(1, cols):
            if reference[i - 1] == hypothesis[j - 1]:
                dp[i][j] = dp[i - 1][j - 1]
                backtrace[i][j] = "match"
                continue
            candidates = [
                (dp[i - 1][j] + 1, "delete"),
                (dp[i][j - 1] + 1, "insert"),
                (dp[i - 1][j - 1] + 1, "replace"),
            ]
            dp[i][j], backtrace[i][j] = min(candidates, key=lambda item: item[0])

    missing_words: list[str] = []
    extra_words: list[str] = []
    substitutions: list[dict[str, str]] = []
    i = len(reference)
    j = len(hypothesis)

    while i > 0 or j > 0:
        action = backtrace[i][j]
        if action == "match":
            i -= 1
            j -= 1
        elif action == "replace":
            substitutions.append({"expected": reference[i - 1], "heard": hypothesis[j - 1]})
            i -= 1
            j -= 1
        elif action == "delete":
            missing_words.append(reference[i - 1])
            i -= 1
        elif action == "insert":
            extra_words.append(hypothesis[j - 1])
            j -= 1
        else:
            break

    substitutions.reverse()
    missing_words.reverse()
    extra_words.reverse()
    edits = len(missing_words) + len(extra_words) + len(substitutions)
    denominator = max(1, len(reference))
    wer = edits / denominator
    accuracy_score = max(0.0, 100.0 * (1.0 - wer))
    return AlignmentReport(
        wer=round(wer, 3),
        accuracy_score=round(accuracy_score, 1),
        missing_words=missing_words,
        extra_words=extra_words,
        substitutions=substitutions,
    )
