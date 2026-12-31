"""Pure mapping of a real lean Threadlinqs v9 threat row into the feed shape.

The normalized row is exactly the M8-B contract ``{external_id, published_at,
payload, tlp?}``; an already-normalized row passes through unchanged. Unknown or
malformed rows fail closed with ``FeedAdapterUnavailableError`` so the caller can
skip one element without dropping the whole page. No I/O, no secrets, no cache.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from app.integrations.threadlinqs_feed_port.port import FeedAdapterUnavailableError

MAX_EXTERNAL_ID = 300
_NORMALIZED_REQUIRED = frozenset({"external_id", "published_at", "payload"})
_NORMALIZED_KEYS = _NORMALIZED_REQUIRED | {"tlp"}


def normalize_v9_timestamp(value: object) -> str:
    """Parse an ISO-8601 timestamp and return a canonical UTC ``Z`` string."""
    if not isinstance(value, str) or not value.strip():
        raise FeedAdapterUnavailableError("the v9 row has no ISO-8601 created_at")
    text = value.strip()
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise FeedAdapterUnavailableError("the v9 row created_at is not ISO-8601") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def payload_digest(payload: Mapping[str, object]) -> str:
    """Stable sha256 over a JSON-serializable payload; key order never matters."""
    try:
        canonical = json.dumps(
            dict(payload),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise FeedAdapterUnavailableError("the v9 payload is not JSON-serializable") from exc
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_external_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FeedAdapterUnavailableError("the v9 row has no usable threat id")
    cleaned = value.strip()
    if len(cleaned) > MAX_EXTERNAL_ID:
        raise FeedAdapterUnavailableError("the v9 threat id exceeds the column limit")
    return cleaned


def _normalize_tlp(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise FeedAdapterUnavailableError("the v9 row has an invalid tlp value")
    return value.strip().upper()


def is_normalized_row(row: object) -> bool:
    """Whether ``row`` uses the frozen M8-B normalized key set."""
    if not isinstance(row, Mapping):
        return False
    keys = set(row)
    if not _NORMALIZED_REQUIRED.issubset(keys) or not keys.issubset(_NORMALIZED_KEYS):
        return False
    return isinstance(row.get("payload"), Mapping)


def map_v9_threat_row(row: object) -> Mapping[str, Any]:
    """Map a real v9 ``threats[]`` row (or pass a normalized row) fail-closed."""
    if not isinstance(row, Mapping):
        raise FeedAdapterUnavailableError("the v9 threat row is not an object")
    if is_normalized_row(row):
        _require_external_id(row.get("external_id"))
        normalize_v9_timestamp(row.get("published_at"))
        _normalize_tlp(row.get("tlp"))
        return row
    external_id = _require_external_id(row.get("id"))
    published_at = normalize_v9_timestamp(row.get("created_at"))
    tlp = _normalize_tlp(row.get("tlp"))
    payload = {key: value for key, value in row.items() if key not in ("id", "created_at")}
    payload_digest(payload)  # refuse non-JSON values before the row enters the page
    normalized: dict[str, Any] = {
        "external_id": external_id,
        "published_at": published_at,
        "payload": payload,
    }
    if tlp is not None:
        normalized["tlp"] = tlp
    return normalized


__all__ = [
    "MAX_EXTERNAL_ID",
    "is_normalized_row",
    "map_v9_threat_row",
    "normalize_v9_timestamp",
    "payload_digest",
]
