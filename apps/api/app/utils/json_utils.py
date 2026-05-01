from __future__ import annotations

import json
import re
from typing import Any


def extract_json_payload(text: str) -> Any:
    text = text.strip()
    if not text:
        raise ValueError("Empty text")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    patterns = [r"(\{.*\})", r"(\[.*\])"]
    for pattern in patterns:
        match = re.search(pattern, text, re.DOTALL)
        if not match:
            continue
        candidate = match.group(1)
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError("No JSON payload found")
