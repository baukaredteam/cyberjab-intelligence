"""Retention purge CLI for Copilot sessions (180 days).

Dry-run by default: counts expired candidates with a read-only query and
deletes nothing. Pass --apply to run the owner-only definer function
``copilot.purge_expired`` in batches until no expired session remains.

Run as ``cyberjab_migrator`` through ``DATABASE_URL_MIGRATOR``. Scheduling is
external (cron/ops): the product has no built-in scheduler (H-01 O-01).

Example:
    DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab \\
        uv run --directory backend python scripts/purge_copilot.py
    ... python scripts/purge_copilot.py --apply --limit 100
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn
from urllib.parse import (
    parse_qsl,
    quote,
    quote_plus,
    unquote,
    urlencode,
    urlsplit,
    urlunsplit,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402

from app.modules.copilot.retention import MESSAGE_RETENTION_DAYS  # noqa: E402

DEFAULT_LIMIT = 100
MIN_LIMIT = 1
MAX_LIMIT = 1000
_SENSITIVE_QUERY_PARTS = ("pass", "secret", "token", "key")
_SENSITIVE_KEY_PATTERN = r"[A-Za-z0-9_.\-]*(?:pass|secret|token|key)[A-Za-z0-9_.\-]*"
_USERINFO_IN_TEXT = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)(?P<userinfo>[^\s/?#\"'<>]+)@"
)
_SENSITIVE_PAIR_IN_TEXT = re.compile(
    "(?P<key>" + _SENSITIVE_KEY_PATTERN + r")(?P<sep>=|%3D)"
    r"(?P<value>[^&#\s\"'<>()\[\]{}]+)",
    re.IGNORECASE,
)

# Dry-run and apply share the same predicate: last_message_at < before.
DRY_RUN_COUNT_SQL = text(
    """
    SELECT
      (SELECT count(*) FROM copilot.sessions s
        WHERE s.last_message_at < :before) AS sessions,
      (SELECT count(*) FROM copilot.messages m
        JOIN copilot.sessions s
          ON s.customer_id = m.customer_id AND s.id = m.session_id
        WHERE s.last_message_at < :before) AS messages,
      (SELECT count(*) FROM copilot.suggestions g
        JOIN copilot.sessions s
          ON s.customer_id = g.customer_id AND s.id = g.session_id
        WHERE s.last_message_at < :before) AS suggestions
    """
)
PURGE_BATCH_SQL = text(
    "SELECT * FROM copilot.purge_expired("
    "CAST(:before AS timestamptz), CAST(:limit AS integer))"
)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(1, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="purge_copilot.py",
        description=(
            "Purge Copilot sessions past the 180-day retention window. "
            "Dry-run by default (counts candidates only); pass --apply to delete "
            "in batches through copilot.purge_expired."
        ),
    )
    parser.add_argument(
        "--before",
        metavar="ISO8601",
        default=None,
        help=(
            "Retention cutoff with timezone (ISO-8601). Default: now - 180 days "
            "in UTC. A naive timestamp is interpreted as UTC with a warning."
        ),
    )
    parser.add_argument(
        "--limit",
        metavar="N",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"Sessions per batch, {MIN_LIMIT}..{MAX_LIMIT} (default {DEFAULT_LIMIT}).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Delete expired sessions in batches; without it the run is a dry-run.",
    )
    parser.add_argument(
        "--json-report",
        metavar="PATH",
        default=None,
        help="Write counters, timestamps and parameters as JSON (no message content).",
    )
    return parser


def validate_limit(value: int) -> int:
    if value < MIN_LIMIT or value > MAX_LIMIT:
        raise ValueError(
            f"--limit must be between {MIN_LIMIT} and {MAX_LIMIT}, got {value}"
        )
    return value


def parse_before(raw: str | None, *, now: datetime) -> tuple[datetime, str | None]:
    """Return the UTC cutoff and an optional warning for a naive timestamp."""
    reference = now.astimezone(UTC)
    if raw is None:
        return reference - timedelta(days=MESSAGE_RETENTION_DAYS), None
    candidate = raw.strip()
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(
            f"--before is not a valid ISO-8601 timestamp: {candidate[:64]!r}"
        ) from exc
    warning: str | None = None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=UTC)
        warning = "warning: --before has no timezone; interpreting it as UTC"
    return parsed.astimezone(UTC), warning


def mask_dsn(url: str) -> str:
    """Hide the password and sensitive query values; never echo the raw DSN."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "***"
    if not parts.scheme:
        return "***"
    netloc = parts.netloc
    userinfo, separator, hostinfo = netloc.rpartition("@")
    if separator:
        user, colon, _password = userinfo.partition(":")
        hidden = f"{user}:***" if colon else user
        netloc = f"{hidden}@{hostinfo}"
    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        if any(
            any(token in key.lower() for token in _SENSITIVE_QUERY_PARTS)
            for key, _value in pairs
        ):
            query = urlencode(
                [
                    (
                        key,
                        "***"
                        if any(
                            token in key.lower() for token in _SENSITIVE_QUERY_PARTS
                        )
                        else value,
                    )
                    for key, value in pairs
                ]
            )
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(token in lowered for token in _SENSITIVE_QUERY_PARTS)


def _known_secrets(raw_url: str) -> set[str]:
    secrets: set[str] = set()
    try:
        parts = urlsplit(raw_url)
    except ValueError:
        return secrets
    if parts.password:
        encoded_password = parts.password
        decoded_password = unquote(encoded_password)
        secrets.update(
            {encoded_password, decoded_password, quote(decoded_password, safe="")}
        )
    if parts.query:
        for pair in parts.query.split("&"):
            key, separator, raw_value = pair.partition("=")
            if not separator or not raw_value:
                continue
            if not (_is_sensitive_key(key) or _is_sensitive_key(unquote(key))):
                continue
            decoded_value = unquote(raw_value)
            secrets.update(
                {
                    raw_value,
                    decoded_value,
                    quote(decoded_value, safe=""),
                    quote_plus(decoded_value, safe=""),
                }
            )
    return {candidate for candidate in secrets if len(candidate) >= 3}


def _mask_userinfo(match: re.Match[str]) -> str:
    scheme = match.group("scheme")
    userinfo = match.group("userinfo")
    if ":" not in userinfo:
        return match.group(0)
    user, _separator, _password = userinfo.partition(":")
    return f"{scheme}{user}:***@"


def _mask_pair(match: re.Match[str]) -> str:
    return f"{match.group('key')}{match.group('sep')}***"


def sanitize_error(text_value: str, raw_url: str) -> str:
    """Redact the raw DSN, URL userinfo passwords and sensitive query values."""
    cleaned = text_value.replace(raw_url, mask_dsn(raw_url))
    for secret in sorted(_known_secrets(raw_url), key=len, reverse=True):
        cleaned = cleaned.replace(secret, "***")
    cleaned = _USERINFO_IN_TEXT.sub(_mask_userinfo, cleaned)
    return _SENSITIVE_PAIR_IN_TEXT.sub(_mask_pair, cleaned)


def _iso_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def count_candidates(engine: Engine, before: datetime) -> dict[str, int]:
    """Read-only candidate count; never calls the purge function."""
    with engine.connect() as connection:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        row = connection.execute(DRY_RUN_COUNT_SQL, {"before": before}).one()
        connection.rollback()
    return {
        "sessions": int(row[0]),
        "messages": int(row[1]),
        "suggestions": int(row[2]),
    }


def apply_purge(
    engine: Engine, before: datetime, limit: int
) -> tuple[dict[str, int], int]:
    """Call the definer function batch by batch; one transaction per batch."""
    totals = {"sessions": 0, "messages": 0, "suggestions": 0}
    batches = 0
    while True:
        with engine.begin() as connection:
            row = connection.execute(
                PURGE_BATCH_SQL, {"before": before, "limit": limit}
            ).one()
        batches += 1
        sessions_deleted, messages_deleted, suggestions_deleted = (
            int(row[0]),
            int(row[1]),
            int(row[2]),
        )
        totals["sessions"] += sessions_deleted
        totals["messages"] += messages_deleted
        totals["suggestions"] += suggestions_deleted
        if sessions_deleted == 0:
            break
    return totals, batches


def _write_report(path: str, report: Mapping[str, object]) -> int:
    try:
        report_path = Path(path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        print(
            f"error: cannot write --json-report: {type(exc).__name__}: "
            f"{exc.strerror or exc}",
            file=sys.stderr,
        )
        return 1
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        return code if isinstance(code, int) else 1

    environment = os.environ if environ is None else environ
    raw_url = environment.get("DATABASE_URL_MIGRATOR", "").strip()
    if not raw_url:
        print(
            "error: DATABASE_URL_MIGRATOR is required (run as cyberjab_migrator)",
            file=sys.stderr,
        )
        return 1
    try:
        limit = validate_limit(args.limit)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    started_clock = time.monotonic()
    started_at = (now if now is not None else datetime.now(UTC)).astimezone(UTC)
    try:
        before, warning = parse_before(args.before, now=started_at)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if warning:
        print(warning, file=sys.stderr)

    mode = "apply" if args.apply else "dry-run"
    print(
        f"mode={mode} before={_iso_utc(before)} limit={limit} "
        f"target={mask_dsn(raw_url)}"
    )

    engine: Engine | None = None
    candidates: dict[str, int] | None = None
    deleted = {"sessions": 0, "messages": 0, "suggestions": 0}
    batches = 0
    try:
        engine = create_engine(raw_url)
        if args.apply:
            deleted, batches = apply_purge(engine, before, limit)
        else:
            candidates = count_candidates(engine, before)
    except Exception as exc:
        detail = sanitize_error(f"{type(exc).__name__}: {exc}", raw_url)
        print(f"error: {detail}", file=sys.stderr)
        return 1
    finally:
        if engine is not None:
            engine.dispose()

    finished_at = datetime.now(UTC)
    duration_ms = max(0, int((time.monotonic() - started_clock) * 1000))
    report: dict[str, object] = {
        "mode": mode,
        "before": _iso_utc(before),
        "limit": limit,
        "batches": batches,
        "sessions_deleted": deleted["sessions"],
        "messages_deleted": deleted["messages"],
        "suggestions_deleted": deleted["suggestions"],
        "started_at": _iso_utc(started_at),
        "finished_at": _iso_utc(finished_at),
        "duration_ms": duration_ms,
    }
    if candidates is not None:
        report["candidates_sessions"] = candidates["sessions"]
        report["candidates_messages"] = candidates["messages"]
        report["candidates_suggestions"] = candidates["suggestions"]
        print(
            f"result: mode={mode} before={_iso_utc(before)} limit={limit} "
            f"candidates_sessions={candidates['sessions']} "
            f"candidates_messages={candidates['messages']} "
            f"candidates_suggestions={candidates['suggestions']} "
            f"sessions_deleted=0 messages_deleted=0 suggestions_deleted=0"
        )
    else:
        print(
            f"result: mode={mode} before={_iso_utc(before)} limit={limit} "
            f"batches={batches} "
            f"sessions_deleted={deleted['sessions']} "
            f"messages_deleted={deleted['messages']} "
            f"suggestions_deleted={deleted['suggestions']}"
        )

    if args.json_report:
        return _write_report(args.json_report, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
