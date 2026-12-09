"""Deterministic, socket-free log parsers for customer log onboarding.

Factory detection covers JSON/NDJSON, syslog (RFC 5424/3164), CEF/LEEF and
`key=value` (FortiGate). An unrecognised document is reported as `unknown`
without guessing; the caller may then consult the field-suggestion port only
after redaction. Pure functions: no clock, no filesystem, no network.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeAlias

from app.modules.customers.log_parsers.cef_leef import (
    looks_like_cef,
    looks_like_leef,
    parse_cef,
    parse_leef,
)
from app.modules.customers.log_parsers.json_ndjson import (
    is_ndjson,
    looks_like_json,
    parse_json_ndjson,
)
from app.modules.customers.log_parsers.key_value import (
    looks_like_key_value,
    parse_key_value,
)
from app.modules.customers.log_parsers.syslog import looks_like_syslog, parse_syslog

LogFormat: TypeAlias = str

KNOWN_FORMATS = frozenset({"json", "ndjson", "syslog", "cef", "leef", "key_value"})
MAX_RECORDS = 5000


class LogParseError(ValueError):
    """A bounded, deterministic parse refusal with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ParsedLog:
    """The detected format plus scalar records; field order follows input."""

    format: LogFormat
    records: tuple[dict[str, object], ...]

    def field_names(self) -> tuple[str, ...]:
        seen: dict[str, None] = {}
        for record in self.records:
            for name in record:
                seen.setdefault(name, None)
        return tuple(seen)


def detect_format(text: str) -> LogFormat:
    if looks_like_cef(text):
        return "cef"
    if looks_like_leef(text):
        return "leef"
    if looks_like_syslog(text):
        return "syslog"
    if looks_like_json(text):
        return "ndjson" if is_ndjson(text) else "json"
    if looks_like_key_value(text):
        return "key_value"
    return "unknown"


def parse_log(text: str) -> ParsedLog:
    if not text.strip():
        raise LogParseError("EMPTY_DOCUMENT", "the uploaded document is empty")
    format_name = detect_format(text)
    try:
        if format_name == "json":
            records = parse_json_ndjson(text, ndjson=False)
        elif format_name == "ndjson":
            records = parse_json_ndjson(text, ndjson=True)
        elif format_name == "syslog":
            records = parse_syslog(text)
        elif format_name == "cef":
            records = parse_cef(text)
        elif format_name == "leef":
            records = parse_leef(text)
        elif format_name == "key_value":
            records = parse_key_value(text)
        else:
            return ParsedLog(format="unknown", records=())
    except ValueError as exc:
        raise LogParseError("PARSE_FAILED", str(exc)) from exc
    if len(records) > MAX_RECORDS:
        raise LogParseError(
            "RECORD_LIMIT", f"the document exceeds {MAX_RECORDS} records"
        )
    return ParsedLog(format=format_name, records=tuple(records))


__all__ = [
    "KNOWN_FORMATS",
    "MAX_RECORDS",
    "LogFormat",
    "LogParseError",
    "ParsedLog",
    "detect_format",
    "parse_log",
]
