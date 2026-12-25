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
_STRONG_SUFFIXES = frozenset(
    {
        "authorization",
        "passphrase",
        "password",
        "passwd",
        "secret",
        "token",
        "credential",
        "bearer",
        "cookie",
        "auth",
        "pwd",
        "pw",
    }
)
_GLUED_STRONG_SUFFIXES = (
    "passphrase",
    "password",
    "passwd",
    "credential",
    "secret",
    "token",
    "pwd",
)
_PASS_PREFIXES = frozenset(
    {
        "db",
        "user",
        "admin",
        "root",
        "service",
        "my",
        "oauth",
        "client",
        "app",
        "master",
        "signin",
        "login",
        "smtp",
        "ftp",
        "ssh",
        "wifi",
        "proxy",
        "ldap",
        "mail",
        "account",
        "access",
        "secret",
    }
)
_NON_SENSITIVE_SUFFIXES = frozenset(
    {
        "algorithm",
        "enabled",
        "expiration",
        "required",
        "rotation",
        "strength",
        "expires",
        "expiresat",
        "changedat",
        "updatedat",
        "createdat",
        "pattern",
        "policy",
        "budget",
        "length",
        "expiry",
        "header",
        "headers",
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
        "at",
    }
)
_KEY_PREFIXES = frozenset(
    {
        "encryption",
        "decryption",
        "account",
        "storage",
        "webhook",
        "service",
        "signing",
        "session",
        "private",
        "master",
        "client",
        "secret",
        "access",
        "oauth",
        "hmac",
        "auth",
        "app",
        "jwt",
        "ssh",
        "gpg",
        "api",
    }
)
_COUNT_PREFIXES = frozenset({"max", "min", "total", "count", "num", "number"})
_CONTAINS_FOLLOWERS = frozenset(
    {"hash", "value", "values", "digest", "text", "data", "id", "ids", "raw", "plain", "content"}
)
_SENSITIVE_CONTAINS = frozenset({"password", "passwd", "pwd", "secret", "credential"})
_GLUED_WORDS: dict[str, tuple[str, ...]] = {
    "apikey": ("api", "key"),
    "accesskey": ("access", "key"),
    "secretkey": ("secret", "key"),
    "privatekey": ("private", "key"),
    "signingkey": ("signing", "key"),
    "encryptionkey": ("encryption", "key"),
    "decryptionkey": ("decryption", "key"),
    "sessionkey": ("session", "key"),
    "authkey": ("auth", "key"),
    "appkey": ("app", "key"),
    "clientsecret": ("client", "secret"),
    "accesstoken": ("access", "token"),
    "refreshtoken": ("refresh", "token"),
    "authtoken": ("auth", "token"),
    "idtoken": ("id", "token"),
    "bearertoken": ("bearer", "token"),
    "webhooksecret": ("webhook", "secret"),
}
_WORD_VOCAB = (
    _STRONG_SUFFIXES
    | _NON_SENSITIVE_SUFFIXES
    | _KEY_PREFIXES
    | _COUNT_PREFIXES
    | _CONTAINS_FOLLOWERS
    | frozenset(_GLUED_WORDS)
    | frozenset({"key"})
)
_RU_SENSITIVE = re.compile(
    r"^(?:парол(?:ь|я|ю|ем|и|ей)?|токен(?:а|у|ом|ы|ов)?|секрет(?:а|у|ом|ы|ов)?|"
    r"ключ(?:а|у|ем|и|ей)?)$"
)
_RU_SECRET_VALUES = frozenset(
    {"секрет", "секрета", "пароль", "пароля", "токен", "токена", "ключ", "ключа"}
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
        if chunk.casefold() in {"oauth", "oauth2"}:
            words.append("oauth")
            continue
        spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", chunk)
        spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
        words.extend(part.casefold() for part in spaced.split())
    return words


def _normalize_word(word: str) -> str:
    base = word.casefold().rstrip("0123456789")
    if not base:
        return ""
    if base in _WORD_VOCAB:
        return base
    candidates: list[str] = []
    if len(base) > 3 and base.endswith("ies"):
        candidates.append(base[:-3] + "y")
    if len(base) > 2 and base.endswith("es"):
        candidates.append(base[:-2])
    if len(base) > 1 and base.endswith("s") and not base.endswith("ss"):
        candidates.append(base[:-1])
    for candidate in candidates:
        if candidate in _WORD_VOCAB:
            return candidate
    return candidates[-1] if candidates else base


def _normalized_words(raw: str) -> list[str]:
    result: list[str] = []
    for word in _identifier_words(raw):
        normalized = _normalize_word(word)
        if not normalized:
            continue
        glued = _GLUED_WORDS.get(normalized)
        if glued is not None:
            result.extend(glued)
        else:
            result.append(normalized)
    return result


def _is_sensitive_words(words: list[str]) -> bool:
    if not words:
        return False
    if any(word in _COUNT_PREFIXES for word in words[:-1]):
        return False
    last = words[-1]
    if last in _NON_SENSITIVE_SUFFIXES:
        return False
    if last in _STRONG_SUFFIXES:
        return True
    if last == "key":
        return any(word in _KEY_PREFIXES for word in words[:-1])
    for index, word in enumerate(words):
        if word not in _SENSITIVE_CONTAINS:
            continue
        followers = words[index + 1 :]
        if all(follower in _CONTAINS_FOLLOWERS for follower in followers):
            return True
    compact = "".join(words)
    if any(
        len(compact) > len(suffix) and compact.endswith(suffix)
        for suffix in _GLUED_STRONG_SUFFIXES
    ):
        return True
    if compact.endswith("pass"):
        return compact[:-4] in _PASS_PREFIXES
    return False


def _key_before(text: str, sep_index: int) -> str | None:
    end = sep_index
    while end > 0 and text[end - 1] in _VALUE_SKIP:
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


def _quoted_or_bare_value(text: str, index: int) -> tuple[bool, str]:
    """Return (is_quoted, raw_value) for the value starting after index."""
    n = len(text)
    i = index
    while i < n and text[i] in _VALUE_SKIP:
        i += 1
    if i >= n:
        return False, ""
    closing = _VALUE_QUOTE_PAIRS.get(text[i])
    if closing is not None:
        end = text.find(closing, i + 1)
        inner = text[i + 1 :] if end == -1 else text[i + 1 : end]
        return True, inner
    j = i
    while j < n and text[j] not in " \t\r\n\u00a0\f\v,;}])\"'":
        j += 1
    return False, text[i:j]


def _value_looks_secret(text: str, index: int) -> bool:
    _quoted, value = _quoted_or_bare_value(text, index)
    stripped = value.strip()
    if not stripped:
        return False
    return stripped.casefold() not in _LITERALS


def _key_has_plural_tokens(raw_key: str) -> bool:
    return any(
        word.casefold().rstrip("0123456789").endswith("tokens")
        for word in _identifier_words(raw_key)
    )


def _value_is_numeric(text: str, index: int) -> bool:
    _quoted, value = _quoted_or_bare_value(text, index)
    stripped = value.strip()
    return (
        re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", stripped) is not None
    )


def _ru_value_looks_secret(text: str, index: int) -> bool:
    quoted, value = _quoted_or_bare_value(text, index)
    stripped = value.strip()
    if not stripped:
        return False
    lowered = stripped.casefold()
    if lowered in _LITERALS:
        return False
    if quoted:
        return True
    if lowered in _RU_SECRET_VALUES:
        return True
    if stripped.isascii() and any(ch.isalnum() for ch in stripped):
        return True
    return any(ch.isdigit() for ch in stripped)


def _has_sensitive_pair(text: str) -> bool:
    for separator in _SEPARATOR.finditer(text):
        key = _key_before(text, separator.start())
        if key is None:
            continue
        words = _normalized_words(key)
        if not words:
            continue
        ru_key = any(_RU_SENSITIVE.fullmatch(word) for word in words)
        if ru_key:
            if _ru_value_looks_secret(text, separator.end()):
                return True
            continue
        if not _is_sensitive_words(words):
            continue
        if _key_has_plural_tokens(key) and _value_is_numeric(text, separator.end()):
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
    unescaped = (
        text.replace('\\"', '"')
        .replace("\\'", "'")
        .replace("\\=", "=")
        .replace("\\:", ":")
    )
    unescaped = re.sub(r"\\(?=\s)", "", unescaped)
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


_IPV4_EMBEDDED = re.compile(
    r"(?<![0-9])(?:25[0-5]|2[0-4][0-9]|[01]?[0-9]?[0-9])"
    r"(?:\.(?:25[0-5]|2[0-4][0-9]|[01]?[0-9]?[0-9])){3}(?![0-9])"
)
_IPV6_EMBEDDED = re.compile(
    r"(?i)(?<![0-9a-f:])(?:"
    r"(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}"
    r"|(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?"
    r"|::(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4}){0,6})?"
    r")(?![0-9a-f:])"
)
_URL_WITH_AUTHORITY = re.compile(
    r"(?i)(?<![A-Za-z0-9+.-])([a-z][a-z0-9+.-]*://)([^/\s?#]+)"
)
_NONSPACE_TOKEN = re.compile(r"\S+")
_TOKEN_PREFIX = frozenset("\"'«»„“([{<")
_TOKEN_SUFFIX = frozenset("\"'»“”„.,;:!?)]}>")
_MASKED_DOMAIN_SUFFIX = re.compile(
    r"(?i)\*\*\*\.(?:[A-Za-z0-9-]+\.)+[A-Za-z][A-Za-z0-9-]{0,24}\b"
)


def _has_ip_literal(value: str) -> bool:
    return bool(_IPV4_EMBEDDED.search(value) or _IPV6_EMBEDDED.search(value))


def _mask_url_authority(match: re.Match[str]) -> str:
    scheme, authority = match.group(1), match.group(2)
    if _has_ip_literal(authority):
        return f"{scheme}***"
    return match.group(0)


def _mask_embedded_token(match: re.Match[str]) -> str:
    raw = match.group(0)
    start = 0
    end = len(raw)
    while start < end and raw[start] in _TOKEN_PREFIX:
        start += 1
    while end > start and raw[end - 1] in _TOKEN_SUFFIX:
        end -= 1
    core = raw[start:end]
    if not _has_ip_literal(core):
        return raw
    return f"{raw[:start]}***{raw[end:]}"


def _mask_embedded_ip_tokens(text: str) -> str:
    text = _URL_WITH_AUTHORITY.sub(_mask_url_authority, text)
    return _NONSPACE_TOKEN.sub(_mask_embedded_token, text)


def redact_text(
    text: str,
    *,
    mask_ips: bool = True,
    mask_usernames: bool = True,
    mask_domains: bool = True,
    mask_uuids: bool = True,
    mask_event_names: bool = True,
) -> str:
    prepared = _mask_embedded_ip_tokens(text) if mask_ips else text
    masked = _mask_text(
        prepared,
        mask_ips=mask_ips,
        mask_usernames=mask_usernames,
        mask_domains=mask_domains,
        mask_uuids=mask_uuids,
        mask_event_names=mask_event_names,
    )
    if mask_ips or mask_domains:
        masked = _MASKED_DOMAIN_SUFFIX.sub("***", masked)
    return masked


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
