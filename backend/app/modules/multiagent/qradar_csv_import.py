"""M15-06a: read-only import of a QRadar hunt-result CSV, fail-closed.

A QRadar hunt result is exported as a CSV; this module turns that export into
typed :class:`QradarResultRow` values for one tenant, and nothing else. The
import is *read-only* (bytes in, contracts out), *bounded* (a byte cap on the
file and each row, a cap on the row count) and *explicit* (a closed column
schema and a declared, allowlisted encoding). It imports the M15-05a closure
codes and the M15-06a closure mapping as-is.

The importer is *all-or-nothing*: an unknown or missing or duplicated column,
an unknown closure token, a row that does not belong to the calling tenant, a
malformed field or a size breach refuses the **whole** file -- the result is
``FAIL`` with closed ``reasonCodes`` and **no** row, so a single bad line can
never leak a partially-trusted result. The tenant is the caller's (from the job
context), never taken from the file: a row whose ``customer_id`` disagrees is
refused as ``TENANT_MISMATCH``. The module is pure: it parses strings, hashes
canonical JSON and opens no connection.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from app.modules.harness.contracts import HuntVerdict, digest_body
from app.modules.multiagent.closure_mapping import (
    UnknownClosureCode,
    map_closure,
)
from app.modules.multiagent.closures import ClosureCode

# The closed column schema, in order. A header must match it exactly: an extra
# column is refused as unknown, a missing one as missing.
QRADAR_RESULT_COLUMNS: Final[tuple[str, ...]] = (
    "offense_id",
    "qid",
    "log_source_id",
    "customer_id",
    "closure_code",
    "finding_count",
    "control_finding_count",
    "window_start",
    "window_end",
)

DEFAULT_ENCODING: Final[str] = "utf-8"
# Only encodings that decode a QRadar export without a codec lookup surprise.
ALLOWED_ENCODINGS: Final[frozenset[str]] = frozenset({"utf-8", "utf-8-sig", "ascii"})

MAX_FILE_BYTES: Final[int] = 5_000_000
MAX_ROW_BYTES: Final[int] = 16_384
MAX_ROWS: Final[int] = 100_000
MAX_COLUMNS: Final[int] = 32
MAX_FIELD_CHARS: Final[int] = 200

FILE_TOO_LARGE: Final[str] = "FILE_TOO_LARGE"
ROW_TOO_LONG: Final[str] = "ROW_TOO_LONG"
TOO_MANY_ROWS: Final[str] = "TOO_MANY_ROWS"
BAD_ENCODING: Final[str] = "BAD_ENCODING"
EMPTY_FILE: Final[str] = "EMPTY_FILE"
UNKNOWN_COLUMN: Final[str] = "UNKNOWN_COLUMN"
MISSING_COLUMN: Final[str] = "MISSING_COLUMN"
DUPLICATE_COLUMN: Final[str] = "DUPLICATE_COLUMN"
ROW_ARITY_MISMATCH: Final[str] = "ROW_ARITY_MISMATCH"
UNKNOWN_CLOSURE_CODE: Final[str] = "UNKNOWN_CLOSURE_CODE"
TENANT_MISMATCH: Final[str] = "TENANT_MISMATCH"
BAD_ROW: Final[str] = "BAD_ROW"

ImportStatus = Literal["PASS", "FAIL"]


@dataclass(frozen=True)
class QradarCsvConfig:
    columns: tuple[str, ...] = QRADAR_RESULT_COLUMNS
    encoding: str = DEFAULT_ENCODING
    max_file_bytes: int = MAX_FILE_BYTES
    max_row_bytes: int = MAX_ROW_BYTES
    max_rows: int = MAX_ROWS
    max_columns: int = MAX_COLUMNS


class QradarResultRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    offenseId: str
    qid: int
    logSourceId: str
    customerId: uuid.UUID
    closureCode: ClosureCode
    legacyVerdict: HuntVerdict
    findingCount: int
    controlFindingCount: int
    windowStart: datetime
    windowEnd: datetime


class QradarImportResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: ImportStatus
    reasonCodes: tuple[str, ...] = ()
    customerId: uuid.UUID | None = None
    rows: tuple[QradarResultRow, ...] = ()
    rowCount: int = 0
    contentDigest: str = ""


def _fail(*codes: str) -> QradarImportResult:
    return QradarImportResult(
        status="FAIL", reasonCodes=tuple(dict.fromkeys(codes)), rows=(), rowCount=0
    )


def _validate_config(config: QradarCsvConfig) -> None:
    if config.encoding not in ALLOWED_ENCODINGS:
        raise ValueError(f"unsupported encoding: {config.encoding!r}")
    if not config.columns:
        raise ValueError("columns must not be empty")
    if len(set(config.columns)) != len(config.columns):
        raise ValueError("columns must be unique")
    for name in ("max_file_bytes", "max_row_bytes", "max_rows", "max_columns"):
        if getattr(config, name) < 1:
            raise ValueError(f"{name} must be positive")


def _check_header(header: list[str], config: QradarCsvConfig) -> str:
    if len(header) != len(set(header)):
        return DUPLICATE_COLUMN
    if len(header) > config.max_columns:
        return UNKNOWN_COLUMN
    expected = set(config.columns)
    present = set(header)
    if present - expected:
        return UNKNOWN_COLUMN
    if expected - present:
        return MISSING_COLUMN
    return ""


def _encoded_row_len(cells: list[str], encoding: str) -> int:
    # Field bytes plus one separator per gap approximates the on-disk row width.
    return sum(len(cell.encode(encoding)) for cell in cells) + len(cells)


def _positive_int(raw: str) -> int:
    value = int(raw.strip())
    if value < 0:
        raise ValueError("negative count")
    return value


def _parse_row(
    cells: dict[str, str], tenant_id: uuid.UUID
) -> tuple[QradarResultRow | None, str]:
    try:
        offense_id = cells["offense_id"].strip()
        source_id = cells["log_source_id"].strip()
        if not offense_id or len(offense_id) > MAX_FIELD_CHARS:
            return None, BAD_ROW
        if not source_id or len(source_id) > MAX_FIELD_CHARS:
            return None, BAD_ROW
        qid = _positive_int(cells["qid"])
        finding_count = _positive_int(cells["finding_count"])
        control_count = _positive_int(cells["control_finding_count"])
    except (ValueError, KeyError):
        return None, BAD_ROW

    try:
        customer = uuid.UUID(cells["customer_id"].strip())
    except (ValueError, AttributeError):
        return None, TENANT_MISMATCH
    if customer != tenant_id:
        return None, TENANT_MISMATCH

    try:
        mapping = map_closure(cells["closure_code"])
    except UnknownClosureCode:
        return None, UNKNOWN_CLOSURE_CODE

    try:
        start = datetime.fromisoformat(cells["window_start"].strip())
        end = datetime.fromisoformat(cells["window_end"].strip())
    except (ValueError, TypeError):
        return None, BAD_ROW
    if end < start:
        return None, BAD_ROW

    return (
        QradarResultRow(
            offenseId=offense_id,
            qid=qid,
            logSourceId=source_id,
            customerId=customer,
            closureCode=mapping.closureCode,
            legacyVerdict=mapping.legacyVerdict,
            findingCount=finding_count,
            controlFindingCount=control_count,
            windowStart=start,
            windowEnd=end,
        ),
        "",
    )


def _digest(tenant_id: uuid.UUID, rows: list[QradarResultRow]) -> str:
    return digest_body(
        {
            "customerId": str(tenant_id),
            "rows": [row.model_dump(mode="json") for row in rows],
        }
    )


def parse_qradar_csv(
    data: bytes | str,
    *,
    tenant_id: uuid.UUID,
    config: QradarCsvConfig | None = None,
) -> QradarImportResult:
    """Parse one QRadar result export for ``tenant_id``, fail-closed and read-only."""
    cfg = config or QradarCsvConfig()
    _validate_config(cfg)

    if isinstance(data, bytes):
        if len(data) > cfg.max_file_bytes:
            return _fail(FILE_TOO_LARGE)
        try:
            text = data.decode(cfg.encoding)
        except (UnicodeDecodeError, LookupError):
            return _fail(BAD_ENCODING)
    else:
        try:
            size = len(data.encode(cfg.encoding))
        except (UnicodeEncodeError, LookupError):
            return _fail(BAD_ENCODING)
        if size > cfg.max_file_bytes:
            return _fail(FILE_TOO_LARGE)
        text = data

    if not text.strip():
        return _fail(EMPTY_FILE)

    reader = csv.reader(io.StringIO(text))
    # ``csv`` raises ``_csv.Error`` once a single field exceeds its global
    # ``field_size_limit()`` (128 KiB), before the row-length check below can
    # run; treat that size breach as a row-length breach, not an exception.
    try:
        header = next(reader)
    except StopIteration:
        return _fail(EMPTY_FILE)
    except csv.Error:
        return _fail(ROW_TOO_LONG)

    header_error = _check_header(header, cfg)
    if header_error:
        return _fail(header_error)

    rows: list[QradarResultRow] = []
    try:
        for raw_row in reader:
            if not raw_row or (len(raw_row) == 1 and not raw_row[0].strip()):
                continue
            if len(raw_row) != len(header):
                return _fail(ROW_ARITY_MISMATCH)
            if _encoded_row_len(raw_row, cfg.encoding) > cfg.max_row_bytes:
                return _fail(ROW_TOO_LONG)
            if len(rows) >= cfg.max_rows:
                return _fail(TOO_MANY_ROWS)
            parsed, reason = _parse_row(
                dict(zip(header, raw_row, strict=True)), tenant_id
            )
            if parsed is None:
                return _fail(reason)
            rows.append(parsed)
    except csv.Error:
        return _fail(ROW_TOO_LONG)

    return QradarImportResult(
        status="PASS",
        reasonCodes=(),
        customerId=tenant_id,
        rows=tuple(rows),
        rowCount=len(rows),
        contentDigest=_digest(tenant_id, rows),
    )


def read_qradar_csv(
    path: str | Path,
    *,
    tenant_id: uuid.UUID,
    config: QradarCsvConfig | None = None,
) -> QradarImportResult:
    """Read and parse a QRadar export from ``path``; the file is never modified."""
    cfg = config or QradarCsvConfig()
    _validate_config(cfg)
    source = Path(path)
    if source.stat().st_size > cfg.max_file_bytes:
        return _fail(FILE_TOO_LARGE)
    return parse_qradar_csv(
        source.read_bytes(), tenant_id=tenant_id, config=cfg
    )


__all__ = [
    "ALLOWED_ENCODINGS",
    "BAD_ENCODING",
    "BAD_ROW",
    "DEFAULT_ENCODING",
    "DUPLICATE_COLUMN",
    "EMPTY_FILE",
    "FILE_TOO_LARGE",
    "MAX_COLUMNS",
    "MAX_FILE_BYTES",
    "MAX_ROWS",
    "MAX_ROW_BYTES",
    "MISSING_COLUMN",
    "QRADAR_RESULT_COLUMNS",
    "ROW_ARITY_MISMATCH",
    "ROW_TOO_LONG",
    "TENANT_MISMATCH",
    "TOO_MANY_ROWS",
    "UNKNOWN_CLOSURE_CODE",
    "UNKNOWN_COLUMN",
    "ImportStatus",
    "QradarCsvConfig",
    "QradarImportResult",
    "QradarResultRow",
    "parse_qradar_csv",
    "read_qradar_csv",
]
