from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable


COMMON_HEADINGS = {
    "abstract",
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
    "references",
    "appendix",
}


@dataclass(slots=True)
class AlignmentReport:
    wer: float
    accuracy_score: float
    missing_words: list[str]
    extra_words: list[str]
    substitutions: list[dict[str, str]]


_WORD_RE = re.compile(r"[A-Za-z0-9']+")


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
    return text.strip()


def split_text_blocks(text: str) -> list[str]:
    if not text:
        return []
    blocks = re.split(r"\n\s*\n+", text)
    cleaned = [normalize_block(block) for block in blocks]
    return [block for block in cleaned if block]


def looks_like_heading(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if len(stripped) > 120:
        return False
    lower = stripped.lower().strip(":")
    if lower in COMMON_HEADINGS:
        return True
    if re.match(r"^(\d+|[ivxIVX]+)(\.\d+)*[.)]?\s+[A-Z]", stripped):
        return True
    words = stripped.split()
    if 1 <= len(words) <= 12 and stripped == stripped.upper() and any(ch.isalpha() for ch in stripped):
        return True
    alpha_chars = [ch for ch in stripped if ch.isalpha()]
    if alpha_chars:
        uppercase_ratio = sum(1 for ch in alpha_chars if ch.isupper()) / len(alpha_chars)
        if uppercase_ratio > 0.8 and len(words) <= 12:
            return True
    if stripped.istitle() and len(words) <= 10 and not stripped.endswith("."):
        return True
    return False


def derive_title(blocks: Iterable[str], fallback: str) -> str:
    for block in blocks:
        text = normalize_block(block)
        if not text:
            continue
        if len(text) <= 180 and len(text.split()) >= 3 and not looks_like_heading(text):
            return text
    return fallback or "Untitled Paper"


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
