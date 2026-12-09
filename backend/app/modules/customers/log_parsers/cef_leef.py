"""Deterministic CEF and LEEF parser (common SIEM export encodings)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.modules.customers.log_parsers.key_value import parse_pairs

MAX_RECORDS = 5000
MAX_VALUE = 4096

_LEEF_HEADER = re.compile(
    r"^LEEF:(?P<version>[\d.]+)\|(?P<vendor>[^|]*)\|(?P<product>[^|]*)\|"
    r"(?P<product_version>[^|]*)\|(?P<event_id>[^|]*)\|(?P<payload>.*)$"
)


def looks_like_cef(text: str) -> bool:
    return any("CEF:" in line for line in text.splitlines() if line.strip())


def looks_like_leef(text: str) -> bool:
    return any(line.strip().startswith("LEEF:") for line in text.splitlines())


def _bounded(value: str) -> str:
    return value.strip()[:MAX_VALUE]


def parse_cef(text: str) -> Sequence[dict[str, object]]:
    records: list[dict[str, object]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if len(records) >= MAX_RECORDS:
            raise ValueError(f"CEF document exceeds {MAX_RECORDS} records")
        index = stripped.find("CEF:")
        if index < 0:
            raise ValueError("line has no CEF header")
        parts = stripped[index:].split("|", 7)
        if len(parts) != 8 or not parts[0].startswith("CEF:"):
            raise ValueError("CEF record must carry seven header fields")
        record: dict[str, object] = {
            "cef_version": _bounded(parts[0].split(":", 1)[1]),
            "vendor": _bounded(parts[1]),
            "product": _bounded(parts[2]),
            "device_version": _bounded(parts[3]),
            "signature_id": _bounded(parts[4]),
            "name": _bounded(parts[5]),
            "severity": _bounded(parts[6]),
        }
        record.update(parse_pairs(parts[7]))
        records.append(record)
    if not records:
        raise ValueError("CEF document has no records")
    return records


def parse_leef(text: str) -> Sequence[dict[str, object]]:
    records: list[dict[str, object]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if len(records) >= MAX_RECORDS:
            raise ValueError(f"LEEF document exceeds {MAX_RECORDS} records")
        match = _LEEF_HEADER.match(stripped)
        if match is None:
            raise ValueError("line has no LEEF header")
        payload = match.group("payload")
        delimiter = "\t"
        # LEEF 2.0 names its delimiter as the first payload character.
        if payload and payload[0] in "\t^|" and payload[0] != " ":
            delimiter = payload[0]
            payload = payload[1:]
        if delimiter != "\t":
            payload = payload.replace(delimiter, " ")
        record: dict[str, object] = {
            "leef_version": _bounded(match.group("version")),
            "vendor": _bounded(match.group("vendor")),
            "product": _bounded(match.group("product")),
            "device_version": _bounded(match.group("product_version")),
            "event_id": _bounded(match.group("event_id")),
        }
        record.update(parse_pairs(payload))
        if len(record) <= 5:
            raise ValueError("LEEF record has no extension fields")
        records.append(record)
    if not records:
        raise ValueError("LEEF document has no records")
    return records
