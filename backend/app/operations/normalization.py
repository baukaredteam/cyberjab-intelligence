"""Project a fetched document onto the seven operator-owned report fields.

The adapter may return any bounded YAML mapping; this module is the allowlist.
`claims`, `needs` and provider metadata never reach the digest, the revision or
the operator DTO. `source_key` is the operator namespace, not the fixture's own
key, so fixture-imported reports and operator-intaken reports stay separate
logical sources (M3-01 design note §3).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.parsing import BoundedParseError, load_bounded_yaml
from app.integrations.intelligence_port.port import RawDocument
from app.modules.customers.importing import canonical_digest

MAX_SOURCE_KEY = 300
MAX_TITLE = 300
MAX_ARRAY_ITEM = 100
SOURCE_KEY_PREFIX = "mock-intake:"


class NormalizationError(ValueError):
    """The fetched bytes are not a valid, bounded intelligence report."""


class NormalizedReport(BaseModel):
    """Exactly the fields the commit helper writes; everything else is dropped."""

    model_config = ConfigDict(extra="forbid")

    source_key: str = Field(min_length=1, max_length=MAX_SOURCE_KEY)
    title: str = Field(min_length=1, max_length=MAX_TITLE)
    summary: str = Field(min_length=1)
    affected_platforms: list[str]
    applicability: Literal["partial", "exhaustive"]
    sectors: list[str]
    geography: list[str]

    @field_validator("affected_platforms", "sectors", "geography")
    @classmethod
    def _bounded_items(cls, items: list[str]) -> list[str]:
        for item in items:
            if not item or len(item) > MAX_ARRAY_ITEM:
                raise ValueError(
                    f"array items must be 1..{MAX_ARRAY_ITEM} characters"
                )
        return items


def operator_source_key(document_key: str) -> str:
    """Namespace the operator intake away from the fixture import source keys."""
    key = f"{SOURCE_KEY_PREFIX}{document_key}"
    if len(key) > MAX_SOURCE_KEY:
        raise NormalizationError("source_key exceeds the 300-character column")
    return key


def _required_text(data: dict[str, Any], name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        raise NormalizationError(f"{name} must be a non-empty string")
    return value


def _text_list(data: dict[str, Any], name: str) -> list[str]:
    value = data.get(name)
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise NormalizationError(f"{name} must be a list of strings")
    return list(value)


def normalize(raw: RawDocument, *, document_key: str) -> NormalizedReport:
    """Parse bounded YAML and keep only the seven allowlisted fields."""
    try:
        data = load_bounded_yaml(raw.content)
    except BoundedParseError as exc:
        raise NormalizationError(str(exc)) from exc

    payload = {
        "source_key": operator_source_key(document_key),
        "title": _required_text(data, "title"),
        "summary": _required_text(data, "summary"),
        "affected_platforms": _text_list(data, "affected_platforms"),
        "applicability": _required_text(data, "applicability"),
        "sectors": _text_list(data, "sectors"),
        "geography": _text_list(data, "geography"),
    }
    try:
        return NormalizedReport.model_validate(payload)
    except ValidationError as exc:
        raise NormalizationError("report fields did not validate") from exc


def dedupe_key(normalized: NormalizedReport) -> str:
    """SHA256 of the canonical seven-field projection (64 hex characters)."""
    return canonical_digest(normalized.model_dump(mode="json"), allow_nan=False)


def normalized_payload(normalized: NormalizedReport) -> dict[str, Any]:
    """The outbox payload: the same projection that produced the digest."""
    return normalized.model_dump(mode="json")
