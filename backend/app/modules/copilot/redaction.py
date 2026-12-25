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

_EXTRA_SECRET_PATTERNS = (
    re.compile(r"vault://", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{4,}", re.IGNORECASE),
)
_WHITESPACE = re.compile(r"\s+")
_SEPARATOR = re.compile(r"[:=]")
_VALUE_SKIP = frozenset(" \t\r\n\u00a0\f\v")
_KEY_TRAIL_SKIP = _VALUE_SKIP
_LITERALS = frozenset({"null", "none", "true", "false"})
_LITERAL_VALUE = (
    r'(?:"[ \t]*"|\'[ \t]*\'|«[ \t]*»|“[ \t]*”|„[ \t]*“|null\b|none\b|true\b|false\b)'
)
_LITERAL_PAIR = re.compile(
    r"(?i)(?P<key>[A-Za-z_][A-Za-z0-9_-]{0,79})(?P<q>[\"']?\s*[:=]\s*)"
    + _LITERAL_VALUE
)
_IDENT_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.\t "
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
)
_WRAPPER_OPENERS = {
    '"': '"',
    "'": "'",
    "”": "“",
    "»": "«",
    "“": "„",
    "]": "[",
    "’": "‘",
    "›": "‹",
}
_VALUE_QUOTE_PAIRS = {
    '"': '"',
    "'": "'",
    "“": "”",
    "«": "»",
    "„": "“",
    "‘": "’",
    "[": "]",
}
_STRONG_SUFFIXES = (
    "credentials",
    "credential",
    "authorization",
    "password",
    "passwd",
    "secret",
    "token",
    "bearer",
    "cookie",
    "auth",
    "pwd",
)
_NON_SENSITIVE_SUFFIXES = (
    "algorithm",
    "enabled",
    "expiration",
    "required",
    "rotation",
    "strength",
    "expires",
    "pattern",
    "policy",
    "budget",
    "length",
    "expiry",
    "header",
    "format",
    "scheme",
    "fields",
    "field",
    "count",
    "limits",
    "limit",
    "hints",
    "rules",
    "regex",
    "names",
    "lists",
    "rules",
    "hint",
    "name",
    "list",
    "type",
    "mode",
    "timeout",
    "size",
    "less",
    "rule",
    "ttl",
    "age",
    "max",
    "min",
)
_KEY_PREFIXES = (
    "encryption",
    "account",
    "storage",
    "webhook",
    "service",
    "signing",
    "session",
    "private",
    "master",
    "public",
    "client",
    "secret",
    "access",
    "oauth",
    "hmac",
    "jwt",
    "ssh",
    "gpg",
    "api",
)
_SENSITIVE_CONTAINS = frozenset(
    {"password", "passwd", "pwd", "secret", "credential", "credentials"}
)
_RU_SENSITIVE = re.compile(
    r"^(?:парол(?:ь|я|ю|ем|и)?|токен(?:а|у|ом|ы|ов)?|секрет(?:а|у|ом|ы|ов)?|"
    r"ключ(?:а|у|ем|и)?)$"
)
_BEARER_CANDIDATE = re.compile(
    r"\bbearer\b(?:\s*[:=]\s*|\s+)"
    r"(«[^»\r\n]{1,10000}»|“[^”\r\n]{1,10000}”|\"[^\"\r\n]{1,10000}\"|"
    r"'[^'\r\n]{1,10000}'|[^\s,;}\]\"']+)",
    re.IGNORECASE,
)


def _identifier_words(raw: str) -> list[str]:
    words: list[str] = []
    for chunk in re.split(r"[^A-Za-z0-9А-Яа-яЁё]+", raw):
        if not chunk:
            continue
        if re.search(r"[А-Яа-яЁё]", chunk):
            words.append(chunk.casefold())
            continue
        spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", chunk)
        spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
        words.extend(part.casefold() for part in spaced.split())
    return words


def _is_sensitive_identifier(raw: str) -> bool:
    if not raw or len(raw) > 120:
        return False
    words = _identifier_words(raw)
    if not words:
        return False
    if any(_RU_SENSITIVE.fullmatch(word) for word in words):
        return True
    compact = "".join(words)
    if any(compact.endswith(suffix) for suffix in _NON_SENSITIVE_SUFFIXES):
        return False
    if any(compact.endswith(suffix) for suffix in _STRONG_SUFFIXES):
        return True
    if compact.endswith("key"):
        stem = compact[:-3]
        if any(stem.endswith(prefix) for prefix in _KEY_PREFIXES):
            return True
    return any(word in _SENSITIVE_CONTAINS for word in words)


def _key_before(text: str, sep_index: int) -> str | None:
    end = sep_index
    while end > 0 and text[end - 1] in _KEY_TRAIL_SKIP:
        end -= 1
    if end <= 0:
        return None
    opener = _WRAPPER_OPENERS.get(text[end - 1])
    if opener is not None:
        start = text.rfind(opener, max(0, end - 130), end - 1)
        if start == -1:
            return None
        inner = text[start + 1 : end - 1].strip()
        return inner or None
    start = end
    limit = max(0, end - 100)
    while start > limit and text[start - 1] in _IDENT_CHARS:
        start -= 1
    candidate = text[start:end].strip()
    return candidate or None


def _value_looks_secret(text: str, index: int) -> bool:
    n = len(text)
    i = index
    while i < n and text[i] in _VALUE_SKIP:
        i += 1
    if i >= n:
        return False
    closing = _VALUE_QUOTE_PAIRS.get(text[i])
    if closing is not None:
        end = text.find(closing, i + 1)
        inner = text[i + 1 :] if end == -1 else text[i + 1 : end]
        stripped = inner.strip()
        return bool(stripped) and stripped.casefold() not in _LITERALS
    j = i
    while j < n and text[j] not in " \t\r\n\u00a0\f\v,;}])\"'":
        j += 1
    token = text[i:j]
    return bool(token) and token.casefold() not in _LITERALS


def _has_sensitive_pair(text: str) -> bool:
    for separator in _SEPARATOR.finditer(text):
        key = _key_before(text, separator.start())
        if key is None or not _is_sensitive_identifier(key):
            continue
        if _value_looks_secret(text, separator.end()):
            return True
    return False


def _without_literal_values(text: str) -> str:
    lowered = text.casefold()
    if not (
        any(word in lowered for word in ("null", "none", "true", "false"))
        or any(ch in text for ch in "\"'«“„")
    ):
        return text
    return _LITERAL_PAIR.sub(lambda match: match.group("key") + match.group("q"), text)


def _looks_like_bearer_token(value: str) -> bool:
    if value[0] in "«“\"'":
        inner = value[1:-1].strip()
        return any(ch.isalnum() for ch in inner)
    if len(value) < 4:
        return False
    if any(ch.isdigit() for ch in value):
        return True
    if any(ch in "_-./+=~" for ch in value):
        return True
    if len(value) >= 20:
        return True
    return (
        len(value) >= 12
        and any(ch.isupper() for ch in value[1:])
        and any(ch.islower() for ch in value)
    )


def _has_bearer_token(text: str) -> bool:
    return any(
        _looks_like_bearer_token(match.group(1))
        for match in _BEARER_CANDIDATE.finditer(text)
    )


def _variants(text: str) -> tuple[str, ...]:
    unescaped = text.replace('\\"', '"').replace("\\'", "'")
    return (text,) if unescaped == text else (text, unescaped)


def contains_secret(text: str) -> bool:
    for variant in _variants(text):
        if _has_sensitive_pair(variant):
            return True
        if any(pattern.search(variant) for pattern in _EXTRA_SECRET_PATTERNS):
            return True
        if _has_bearer_token(variant):
            return True
        cleared = _without_literal_values(variant)
        if contains_secret_material(cleared):
            return True
        if _mask_text(cleared) != cleared:
            return True
    return False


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
