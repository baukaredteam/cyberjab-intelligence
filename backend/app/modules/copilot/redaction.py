# ruff: noqa: RUF001 - Russian secret keywords are intentional.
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

_JOIN = r"(?:\s|[_-])+"
_SECRET_KEY = (
    r"secret" + _JOIN + r"key|private" + _JOIN + r"key|access" + _JOIN + r"key|"
    r"api" + _JOIN + r"key|apikey|"
    r"auth" + _JOIN + r"token|access" + _JOIN + r"token|refresh" + _JOIN + r"token|"
    r"client" + _JOIN + r"secret|session" + _JOIN + r"(?:key|token)|"
    r"password|passwd|pwd|secret(?:а)?|token|authorization|bearer|cookie|credentials?|"
    r"парол(?:ь|я|ю)|токен(?:а)?|секрет(?:а)?|ключ(?:а)?(?:" + _JOIN + r"доступа)?"
)
_SECRET_VALUE = (
    r"(?:\"[^\"]{1,10000}\"|'[^']{1,10000}'|«[^»]{1,10000}»|“[^”]{1,10000}”|"
    r"[^\s,;}\]\"']{1,512})"
)
_SECRET_KEY_QUOTED = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё0-9])"
    r"(?P<q>[\"'])(?:" + _SECRET_KEY + r")(?P=q)\s*[:=]\s*" + _SECRET_VALUE,
    re.IGNORECASE,
)
_SECRET_KEY_BARE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё0-9])"
    r"(?:" + _SECRET_KEY + r")\s*[:=]\s*" + _SECRET_VALUE,
    re.IGNORECASE,
)
_BEARER_CANDIDATE = re.compile(
    r"\bbearer\b[ \t\u00a0]*(?:[:=][ \t\u00a0]*)?"
    r"(«[^»\r\n]{1,10000}»|“[^”\r\n]{1,10000}”|\"[^\"\r\n]{1,10000}\"|"
    r"'[^'\r\n]{1,10000}'|[^\s,;}\]\"']+)",
    re.IGNORECASE,
)

_EXTRA_SECRET_PATTERNS = (
    re.compile(r"vault://", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{4,}", re.IGNORECASE),
    _SECRET_KEY_QUOTED,
    _SECRET_KEY_BARE,
)
_WHITESPACE = re.compile(r"\s+")
_TOKEN_SYMBOLS = frozenset("_-./+=~")


def _looks_like_bearer_token(value: str) -> bool:
    if value[0] in "«“\"'":
        return bool(value[1:-1].strip())
    if len(value) < 4:
        return False
    if any(ch.isdigit() for ch in value):
        return True
    if any(ch in _TOKEN_SYMBOLS for ch in value):
        return True
    if len(value) >= 20:
        return True
    return any(ch.isupper() for ch in value[1:]) and any(ch.islower() for ch in value)


def _has_bearer_token(text: str) -> bool:
    return any(
        _looks_like_bearer_token(match.group(1))
        for match in _BEARER_CANDIDATE.finditer(text)
    )


def contains_secret(text: str) -> bool:
    if contains_secret_material(text):
        return True
    # The onboarding redactor masks password/token key-value pairs; any change
    # means the raw text carries a secret pair and must be refused.
    if _mask_text(text) != text:
        return True
    if any(pattern.search(text) for pattern in _EXTRA_SECRET_PATTERNS):
        return True
    return _has_bearer_token(text)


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
    candidates = (_WHITESPACE.sub(" ", text), _WHITESPACE.sub("", text))
    try:
        for candidate in candidates:
            _assert_import_safe({"content": candidate})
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
