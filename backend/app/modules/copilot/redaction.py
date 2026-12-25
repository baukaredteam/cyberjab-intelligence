"""Content screening for Copilot: length, secret rejection, PII masking.

Reuses the existing pure helpers: ``contains_secret_material`` from hunting
review, ``redact_text``/``assert_safe_content`` from customers. Screening is
idempotent: screening already-masked text returns the same text.
"""

from __future__ import annotations

import re

from app.core.parsing import BoundedParseError
from app.modules.copilot.errors import (
    CopilotMessageTooLong,
    CopilotSecretRejected,
    CopilotUnsafeContent,
)
from app.modules.customers.field_onboarding import redact_text as _mask_text
from app.modules.customers.importing import assert_safe_content as _assert_import_safe
from app.modules.hunting.review_service import contains_secret_material

MAX_CONTENT = {"user": 4000, "assistant": 8000, "suggestion": 2000}

_EXTRA_SECRET_PATTERNS = (
    re.compile(r"vault://", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{4,}"),
    re.compile(
        r"(?i)\b(?:пароль|пароля|токен|секрет|ключ(?:[ _-]?доступа)?)\s*[:=]\s*\S+"
    ),
)


def contains_secret(text: str) -> bool:
    if contains_secret_material(text):
        return True
    # The onboarding redactor masks password/token key-value pairs; any change
    # means the raw text carries a secret pair and must be refused.
    if _mask_text(text) != text:
        return True
    return any(pattern.search(text) for pattern in _EXTRA_SECRET_PATTERNS)


def redact_text(
    text: str,
    *,
    mask_ips: bool = True,
    mask_usernames: bool = True,
    mask_domains: bool = True,
    mask_uuids: bool = True,
    mask_event_names: bool = True,
) -> str:
    return _mask_text(
        text,
        mask_ips=mask_ips,
        mask_usernames=mask_usernames,
        mask_domains=mask_domains,
        mask_uuids=mask_uuids,
        mask_event_names=mask_event_names,
    )


def assert_safe_content(text: str) -> None:
    try:
        _assert_import_safe({"content": text})
    except BoundedParseError as exc:
        raise CopilotUnsafeContent() from exc


def screen_content(text: str, *, kind: str) -> str:
    """Validate length, refuse secrets, mask PII and refuse unsafe content."""
    if kind not in MAX_CONTENT:
        raise ValueError(f"unknown content kind: {kind}")
    if len(text) > MAX_CONTENT[kind]:
        raise CopilotMessageTooLong()
    if contains_secret(text):
        raise CopilotSecretRejected()
    masked = redact_text(text)
    assert_safe_content(masked)
    return masked


__all__ = [
    "MAX_CONTENT",
    "assert_safe_content",
    "contains_secret",
    "redact_text",
    "screen_content",
]
