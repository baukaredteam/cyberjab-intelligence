"""Deterministic JSON and NDJSON parser for exported security events."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

MAX_RECORDS = 5000
MAX_VALUE = 2000


def _bounded(value: Any) -> object:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:MAX_VALUE]
    rendered = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return rendered[:MAX_VALUE]


def _flatten(record: dict[str, Any]) -> dict[str, object]:
    """Top-level fields stay scalar; nested objects are bounded JSON text."""
    return {str(key): _bounded(value) for key, value in record.items()}


def looks_like_json(text: str) -> bool:
    stripped = text.lstrip()
    return stripped.startswith("{") or stripped.startswith("[")


def is_ndjson(text: str) -> bool:
    stripped = text.strip()
    return not stripped.startswith("[") and len(
        [line for line in stripped.splitlines() if line.strip()]
    ) > 1


def parse_json_ndjson(text: str, *, ndjson: bool) -> Sequence[dict[str, object]]:
    if ndjson:
        records: list[dict[str, object]] = []
        for line in text.splitlines():
            if not line.strip():
                continue
            if len(records) >= MAX_RECORDS:
                raise ValueError(f"NDJSON document exceeds {MAX_RECORDS} records")
            try:
                parsed = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError("NDJSON line is not valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ValueError("every NDJSON line must be a JSON object")
            records.append(_flatten(parsed))
        if not records:
            raise ValueError("NDJSON document has no records")
        return records

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("document is not valid JSON") from exc
    if isinstance(parsed, dict):
        return [_flatten(parsed)]
    if isinstance(parsed, list):
        if len(parsed) > MAX_RECORDS:
            raise ValueError(f"JSON document exceeds {MAX_RECORDS} records")
        records = []
        for item in parsed:
            if not isinstance(item, dict):
                raise ValueError("every JSON record must be an object")
            records.append(_flatten(item))
        if not records:
            raise ValueError("JSON document has no records")
        return records
    raise ValueError("the JSON root must be an object or an array")
