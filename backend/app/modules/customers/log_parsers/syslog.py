"""Deterministic syslog parser (RFC 5424 and RFC 3164).

A FortiGate line is a syslog envelope whose message body is `key=value`; the
body is delegated to the key/value parser and merged with the envelope fields.
Nothing here performs DNS, network or clock work: timestamps stay strings.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.modules.customers.log_parsers.key_value import parse_pairs

MAX_RECORDS = 5000
MAX_VALUE = 4096

_RFC5424 = re.compile(
    r"^<(?P<pri>\d{1,3})>(?P<version>\d{1,2}) "
    r"(?P<ts>\S+) (?P<host>\S+) (?P<app>\S+) (?P<procid>\S+) "
    r"(?P<msgid>\S+) (?P<sd>-|\[[^\]]*\]) ?(?P<msg>.*)$"
)
_RFC3164 = re.compile(
    r"^<(?P<pri>\d{1,3})>"
    r"(?P<ts>[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}) "
    r"(?P<host>\S+) (?P<app>[^:\[]+)(?:\[(?P<procid>\d+)\])?: ?(?P<msg>.*)$"
)


def looks_like_syslog(text: str) -> bool:
    for line in text.splitlines():
        if line.strip():
            return bool(_RFC5424.match(line.strip()) or _RFC3164.match(line.strip()))
    return False


def _envelope(match: re.Match[str]) -> dict[str, object]:
    group = match.groupdict()
    record: dict[str, object] = {
        "pri": group.get("pri", ""),
        "timestamp": (group.get("ts") or "")[:MAX_VALUE],
        "host": (group.get("host") or "")[:MAX_VALUE],
        "app": (group.get("app") or "")[:MAX_VALUE],
    }
    if group.get("procid"):
        record["procid"] = group["procid"]
    if group.get("msgid"):
        record["msgid"] = group["msgid"]
    message = (group.get("msg") or "").strip()
    record["message"] = message[:MAX_VALUE]
    # Firewall bodies are key=value even when wrapped in syslog.
    if len(parse_pairs(message)) >= 2:
        record.update(parse_pairs(message))
    return record


def parse_syslog(text: str) -> Sequence[dict[str, object]]:
    records: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _RFC5424.match(stripped) or _RFC3164.match(stripped)
        if match is not None:
            if current is not None:
                records.append(current)
            if len(records) >= MAX_RECORDS:
                raise ValueError(f"syslog document exceeds {MAX_RECORDS} records")
            current = _envelope(match)
            continue
        if current is None:
            raise ValueError("line is not RFC 5424 or RFC 3164 syslog")
        # A firewall event wraps over several physical lines; continuation
        # lines carry more key=value pairs and are merged into the event.
        message = f"{current.get('message', '')} {stripped}".strip()[:MAX_VALUE]
        current["message"] = message
        pairs = parse_pairs(stripped)
        if len(pairs) >= 2:
            current.update(pairs)
    if current is not None:
        records.append(current)
    if not records:
        raise ValueError("syslog document has no records")
    return records
