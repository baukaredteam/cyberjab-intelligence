"""M15-06a read-only QRadar result CSV import and closure mapping.

Pure tests only: no database, no sockets, no live provider calls. The importer
reads a bounded, explicitly-schema'd CSV in memory and the closure mapping is a
closed dictionary over the five M15-05a codes. The invariants the ticket fixes
are: (1) only read-only CSV with an explicit column schema and encoding and
bounded file/row/row-count sizes; (2) an unknown column or an unknown closure
code is fail-closed and loads *no* row; (3) tenant scope and the mapping to the
legacy verdicts are deterministic; (4) the modules open no socket and use no
``subprocess``/``eval``/``exec``.
"""

from __future__ import annotations

import hashlib
import inspect
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.modules.multiagent import closure_mapping as closure_mapping_module
from app.modules.multiagent import qradar_csv_import as qradar_module
from app.modules.multiagent.closure_mapping import (
    QRADAR_CLOSURE_CODES,
    ClosureMappingOut,
    UnknownClosureCode,
    is_known_closure_token,
    map_closure,
    map_closure_code,
    map_to_legacy_verdict,
    reachable_closure_codes,
)
from app.modules.multiagent.closures import CLOSURE_CODES
from app.modules.multiagent.qradar_csv_import import (
    DEFAULT_ENCODING,
    QRADAR_RESULT_COLUMNS,
    QradarCsvConfig,
    QradarImportResult,
    QradarResultRow,
    parse_qradar_csv,
    read_qradar_csv,
)
from tests.m8_llm_spy import socket_guard

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "multiagent"
VALID = FIXTURES / "qradar_results_valid.csv"
OTHER_TENANT = FIXTURES / "qradar_results_other_tenant.csv"
UNKNOWN_CLOSURE = FIXTURES / "qradar_results_unknown_closure.csv"
UNKNOWN_COLUMN = FIXTURES / "qradar_results_unknown_column.csv"

TENANT = uuid.UUID("11111111-1111-4111-8111-111111111111")

HEADER = ",".join(QRADAR_RESULT_COLUMNS)


def _row(
    *,
    offense: str = "5001",
    qid: str = "1",
    source: str = "ls-dc-01",
    customer: str = str(TENANT),
    closure: str = "FINDINGS",
    findings: str = "1",
    control: str = "0",
    start: str = "2026-12-30T00:00:00+00:00",
    end: str = "2026-12-31T00:00:00+00:00",
) -> str:
    return ",".join(
        [offense, qid, source, customer, closure, findings, control, start, end]
    )


def _csv(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


def test_valid_fixture_parses_into_typed_rows() -> None:
    result = read_qradar_csv(VALID, tenant_id=TENANT)
    assert result.status == "PASS"
    assert result.reasonCodes == ()
    assert result.customerId == TENANT
    assert result.rowCount == 5
    assert len(result.rows) == 5
    assert all(isinstance(row, QradarResultRow) for row in result.rows)
    first = result.rows[0]
    assert first.offenseId == "1001"
    assert first.qid == 1234
    assert first.logSourceId == "ls-dc-01"
    assert first.customerId == TENANT
    assert first.closureCode == "closed_findings"
    assert first.legacyVerdict == "SUPPORTED"
    assert first.findingCount == 3
    assert first.windowStart == datetime.fromisoformat("2026-12-30T00:00:00+00:00")


def test_schema_and_encoding_are_explicit_and_closed() -> None:
    assert QRADAR_RESULT_COLUMNS == (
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
    assert DEFAULT_ENCODING == "utf-8"
    config = QradarCsvConfig()
    assert config.columns == QRADAR_RESULT_COLUMNS
    assert config.encoding == DEFAULT_ENCODING
    assert config.max_file_bytes > 0
    assert config.max_row_bytes > 0
    assert config.max_rows > 0


def test_unknown_encoding_is_refused_before_parsing() -> None:
    with pytest.raises(ValueError):
        parse_qradar_csv(
            _csv(_row()),
            tenant_id=TENANT,
            config=QradarCsvConfig(encoding="rot13"),
        )


def test_file_over_the_byte_limit_is_fail_closed() -> None:
    result = parse_qradar_csv(
        _csv(_row()),
        tenant_id=TENANT,
        config=QradarCsvConfig(max_file_bytes=10),
    )
    assert result.status == "FAIL"
    assert "FILE_TOO_LARGE" in result.reasonCodes
    assert result.rows == ()
    assert result.rowCount == 0


def test_row_over_the_byte_limit_is_fail_closed() -> None:
    result = parse_qradar_csv(
        _csv(_row(offense="9" * 500)),
        tenant_id=TENANT,
        config=QradarCsvConfig(max_row_bytes=64),
    )
    assert result.status == "FAIL"
    assert "ROW_TOO_LONG" in result.reasonCodes
    assert result.rows == ()


def test_quoted_field_beyond_csv_limit_is_fail_closed_not_an_exception() -> None:
    # A single quoted field larger than csv.field_size_limit() (128 KiB) makes
    # the csv reader raise _csv.Error *before* the row-length check can run; the
    # importer must still refuse the whole file cleanly, never leak an exception.
    huge = '"' + ("A" * 200_000) + '"'
    text = _csv(_row(offense=huge))
    result = parse_qradar_csv(text, tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "ROW_TOO_LONG" in result.reasonCodes
    assert result.rows == ()
    assert result.rowCount == 0


def test_too_many_rows_is_fail_closed() -> None:
    result = parse_qradar_csv(
        _csv(_row(offense="1"), _row(offense="2"), _row(offense="3")),
        tenant_id=TENANT,
        config=QradarCsvConfig(max_rows=2),
    )
    assert result.status == "FAIL"
    assert "TOO_MANY_ROWS" in result.reasonCodes
    assert result.rows == ()


def test_undecodable_bytes_are_fail_closed() -> None:
    result = parse_qradar_csv(b"\xff\xfe\x00\x01", tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "BAD_ENCODING" in result.reasonCodes
    assert result.rows == ()


def test_empty_input_is_fail_closed() -> None:
    result = parse_qradar_csv("   \n", tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "EMPTY_FILE" in result.reasonCodes


def test_read_only_leaves_the_file_byte_identical() -> None:
    before = hashlib.sha256(VALID.read_bytes()).hexdigest()
    read_qradar_csv(VALID, tenant_id=TENANT)
    after = hashlib.sha256(VALID.read_bytes()).hexdigest()
    assert before == after


def test_unknown_column_is_fail_closed_with_no_rows() -> None:
    result = read_qradar_csv(UNKNOWN_COLUMN, tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "UNKNOWN_COLUMN" in result.reasonCodes
    assert result.rows == ()
    assert result.rowCount == 0


def test_missing_column_is_fail_closed() -> None:
    text = "offense_id,qid,log_source_id\n1,2,3\n"
    result = parse_qradar_csv(text, tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "MISSING_COLUMN" in result.reasonCodes
    assert result.rows == ()


def test_duplicate_column_is_fail_closed() -> None:
    text = HEADER.replace("qid", "offense_id", 1) + "\n"
    result = parse_qradar_csv(text, tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "DUPLICATE_COLUMN" in result.reasonCodes


def test_unknown_closure_code_is_fail_closed_with_no_partial_load() -> None:
    result = read_qradar_csv(UNKNOWN_CLOSURE, tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "UNKNOWN_CLOSURE_CODE" in result.reasonCodes
    # The first row is valid, yet a single bad closure refuses the whole file.
    assert result.rows == ()
    assert result.rowCount == 0


def test_malformed_row_is_fail_closed_with_no_rows() -> None:
    result = parse_qradar_csv(
        _csv(_row(findings="not-a-number")), tenant_id=TENANT
    )
    assert result.status == "FAIL"
    assert "BAD_ROW" in result.reasonCodes
    assert result.rows == ()


def test_wrong_arity_row_is_fail_closed() -> None:
    result = parse_qradar_csv(
        HEADER + "\n5001,1,ls-dc-01\n", tenant_id=TENANT
    )
    assert result.status == "FAIL"
    assert "ROW_ARITY_MISMATCH" in result.reasonCodes
    assert result.rows == ()


def test_reversed_window_is_a_bad_row() -> None:
    result = parse_qradar_csv(
        _csv(
            _row(
                start="2026-12-31T00:00:00+00:00",
                end="2026-12-30T00:00:00+00:00",
            )
        ),
        tenant_id=TENANT,
    )
    assert result.status == "FAIL"
    assert "BAD_ROW" in result.reasonCodes


def test_row_for_another_tenant_is_refused() -> None:
    result = read_qradar_csv(OTHER_TENANT, tenant_id=TENANT)
    assert result.status == "FAIL"
    assert "TENANT_MISMATCH" in result.reasonCodes
    assert result.rows == ()


def test_non_uuid_customer_column_is_fail_closed() -> None:
    result = parse_qradar_csv(
        _csv(_row(customer="not-a-uuid")), tenant_id=TENANT
    )
    assert result.status == "FAIL"
    assert "TENANT_MISMATCH" in result.reasonCodes
    assert result.rows == ()


def test_parsing_is_deterministic_across_runs() -> None:
    first = read_qradar_csv(VALID, tenant_id=TENANT)
    second = read_qradar_csv(VALID, tenant_id=TENANT)
    assert first == second
    assert first.contentDigest == second.contentDigest


def test_closure_mapping_is_exhaustive_over_the_five_codes() -> None:
    assert reachable_closure_codes() == frozenset(CLOSURE_CODES)
    assert len(CLOSURE_CODES) == 5


def test_closure_mapping_matches_m15_05a_legacy_verdicts() -> None:
    assert map_closure_code("FINDINGS") == "closed_findings"
    assert map_to_legacy_verdict("FINDINGS") == "SUPPORTED"
    assert map_closure_code("false_positive") == "closed_negative"
    assert map_to_legacy_verdict("FALSE_POSITIVE") == "REFUTED"
    assert map_closure_code("NO_TELEMETRY") == "blocked_telemetry"
    assert map_to_legacy_verdict("NO_TELEMETRY") == "INCONCLUSIVE"
    assert map_closure_code("NO_FINDINGS") == "negative_unverified"
    assert map_closure_code("NOT_RUN") == "unfeasible"


def test_unknown_closure_token_raises_and_is_never_guessed() -> None:
    assert is_known_closure_token("FINDINGS") is True
    assert is_known_closure_token("WEIRD_STATUS") is False
    with pytest.raises(UnknownClosureCode):
        map_closure_code("WEIRD_STATUS")
    with pytest.raises(UnknownClosureCode):
        map_to_legacy_verdict("WEIRD_STATUS")


def test_map_closure_binds_code_and_verdict_deterministically() -> None:
    out = map_closure("non_issue")
    assert out == ClosureMappingOut(
        rawCode="NON_ISSUE",
        closureCode="closed_negative",
        legacyVerdict="REFUTED",
    )
    assert map_closure("non_issue") == out


def test_mapping_table_only_points_at_canonical_codes() -> None:
    assert set(QRADAR_CLOSURE_CODES.values()) <= set(CLOSURE_CODES)


def test_parsing_opens_no_socket() -> None:
    with socket_guard():
        result = read_qradar_csv(VALID, tenant_id=TENANT)
    assert result.status == "PASS"


def test_modules_have_no_execution_or_network_primitives() -> None:
    for module in (qradar_module, closure_mapping_module):
        source = inspect.getsource(module)
        for forbidden in ("subprocess", "eval(", "exec(", "socket"):
            assert forbidden not in source


def test_importer_never_opens_a_file_for_writing() -> None:
    source = inspect.getsource(qradar_module)
    for forbidden in ("'w'", '"w"', "'a'", '"a"', "write_text", "write_bytes"):
        assert forbidden not in source


def test_result_is_an_immutable_contract() -> None:
    result = read_qradar_csv(VALID, tenant_id=TENANT)
    assert isinstance(result, QradarImportResult)
    with pytest.raises(PydanticValidationError):
        result.status = "FAIL"  # type: ignore[misc]
