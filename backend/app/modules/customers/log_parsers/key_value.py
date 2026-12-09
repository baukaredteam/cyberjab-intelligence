"""Deterministic `key=value` parser (FortiGate traffic logs and friends).

The parser is a pure function over text: it opens no socket, imports no HTTP
client and never guesses. Quoted values keep their spaces and escapes; a line
without at least two pairs is not a key/value document. Multi-line events are
merged into one record until a blank line, because firewall logs wrap a single
event over several physical lines.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

MAX_LINES = 500
MAX_VALUE = 4096

_PAIR = re.compile(
    r"""(?P<key>[A-Za-z_][A-Za-z0-9_.-]*)=
        (?P<value>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\S+)""",
    re.VERBOSE,
)
_MIN_PAIRS = 2
_FIRST_PAIR = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*=")


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        body = value[1:-1]
        return re.sub(r"\\(.)", r"\1", body)[:MAX_VALUE]
    return value[:MAX_VALUE]


def parse_pairs(line: str) -> dict[str, str]:
    """Extract ordered `key=value` pairs from one physical line."""
    pairs: dict[str, str] = {}
    for match in _PAIR.finditer(line):
        key = match.group("key")
        if key not in pairs:
            pairs[key] = _unquote(match.group("value"))
    return pairs


def pair_count(text: str) -> int:
    """Number of distinct keys in the first non-empty line."""
    for line in text.splitlines():
        if line.strip():
            return len(parse_pairs(line))
    return 0


def looks_like_key_value(text: str) -> bool:
    """A key/value document starts with a pair; prose that mentions one is not."""
    for line in text.splitlines():
        if line.strip():
            return bool(_FIRST_PAIR.match(line.strip())) and pair_count(text) >= _MIN_PAIRS
    return False


def parse_key_value(text: str) -> Sequence[dict[str, object]]:
    """One merged record per blank-line-separated event, bounded by line count."""
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise ValueError(f"key=value document exceeds {MAX_LINES} lines")
    events: list[dict[str, object]] = []
    current: dict[str, object] = {}
    for line in lines:
        if not line.strip():
            if current:
                events.append(current)
                current = {}
            continue
        pairs = parse_pairs(line)
        if not pairs:
            continue
        current.update(pairs)
    if current:
        events.append(current)
    if not events:
        raise ValueError("key=value document has no pairs")
    return events
