"""Deterministic mock field-suggestion adapter (M7, no live model call).

It refuses an excerpt that still carries a clear secret marker, which makes a
missing redaction step a test failure instead of a silent leak. The proposal is
stable for the same excerpt and format.
"""

from __future__ import annotations

import re

from app.integrations.field_suggestion_port.port import (
    MAX_EXCERPT,
    FieldSuggestionError,
)
from app.modules.customers.field_onboarding import (
    FieldSuggestionSetIn,
    SuggestedField,
)

_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|"
    r"authorization|cookie|credential|private[_-]?key)\b"
    r"\s*[=:]\s*(?!\"?\*{3})[\"']?([^\s\"',}]+)"
)
_KEY = re.compile(r"\b([A-Za-z_][A-Za-z0-9_.-]{0,119})=")
MAX_FIELDS = 40
MAX_EXAMPLES = 3


def _plain_examples(excerpt: str, name: str) -> list[str]:
    values: list[str] = []
    pattern = re.compile(
        re.escape(name) + r"=(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|\S+)"
    )
    for match in pattern.finditer(excerpt):
        value = match.group(1).strip("\"'")
        if value and value not in values:
            values.append(value[:200])
        if len(values) >= MAX_EXAMPLES:
            break
    return values


class MockFieldSuggestionPort:
    """Synthetic-only implementation; records calls so a spy can assert them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def propose(
        self, redacted_excerpt: str, detected_format: str
    ) -> FieldSuggestionSetIn:
        if len(redacted_excerpt) > MAX_EXCERPT:
            raise FieldSuggestionError("the excerpt exceeds the bounded length")
        if _SECRET.search(redacted_excerpt):
            raise FieldSuggestionError(
                "an unredacted secret reached the field-suggestion port"
            )
        self.calls.append((redacted_excerpt, detected_format))
        names: list[str] = []
        for match in _KEY.finditer(redacted_excerpt):
            name = match.group(1)
            if name not in names:
                names.append(name)
            if len(names) >= MAX_FIELDS:
                break
        if not names:
            names = ["message"]
        fields = [
            SuggestedField(
                name=name,
                type="text",
                examples=_plain_examples(redacted_excerpt, name),
                aliases=[],
                pii=False,
            )
            for name in sorted(names)
        ]
        return FieldSuggestionSetIn(
            sourceCategory="unrecognised",
            product=f"synthetic-{detected_format[:40] or 'unknown'}",
            fields=fields,
        )


__all__ = ["MockFieldSuggestionPort"]
