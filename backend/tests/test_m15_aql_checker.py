"""M15-04a extended static-only AQL checker.

Table-driven grammar tests for one read-only ``SELECT ... FROM events`` with a
field list, ``LAST`` / ``START``-``STOP`` window, ``GROUP BY``, ``ORDER BY``, a
bounded ``LIMIT``, ``QIDNAME`` / ``LOGSOURCETYPENAME`` / ``COUNT`` and
double-quoted custom properties. Every field reference is checked against the
closed approved-inventory schema.

Nothing here runs the query, opens a connection or touches the frozen base
``static_check_aql`` path.
"""

from __future__ import annotations

import pytest

from app.modules.hunting.aql_static_check import (
    AqlExtendedCheckResult,
    ClosedField,
    ClosedFieldSchema,
    static_check_aql,
    static_check_aql_extended,
)
from tests.m8_llm_spy import socket_guard

APPROVED = (
    "CommandLine",
    "Image",
    "ParentImage",
    "Username",
    "EventID",
    "sourceip",
    "destinationip",
)


def _schema(names: tuple[str, ...] = APPROVED) -> ClosedFieldSchema:
    return ClosedFieldSchema(
        fields=tuple(ClosedField(name=name, type="keyword") for name in names)
    )


# --------------------------------------------------------------------------- #
# AC(1): the allowed grammar passes and reports its parts.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("query", "fields", "limit", "window"),
    [
        (
            "SELECT * FROM events WHERE CommandLine LIKE '%powershell%' "
            "LAST 24 HOURS LIMIT 100",
            ("CommandLine",),
            100,
            "LAST 24 HOURS",
        ),
        (
            "SELECT CommandLine, Image FROM events WHERE Image = 'svchost' "
            "LAST 1 HOURS LIMIT 50",
            ("CommandLine", "Image"),
            50,
            "LAST 1 HOURS",
        ),
        (
            "SELECT COUNT(*) AS total FROM events WHERE Username = 'root' "
            "GROUP BY Image ORDER BY total DESC LAST 7 DAYS LIMIT 10",
            ("Username", "Image"),
            10,
            "LAST 7 DAYS",
        ),
        (
            "SELECT QIDNAME(qid) AS 'Event Name', "
            "LOGSOURCETYPENAME(devicetype) AS src FROM events "
            "LAST 1 DAYS LIMIT 5",
            (),
            5,
            "LAST 1 DAYS",
        ),
        (
            'SELECT "CommandLine" FROM events WHERE "Image" = \'x\' '
            "LAST 1 HOURS LIMIT 1",
            ("CommandLine", "Image"),
            1,
            "LAST 1 HOURS",
        ),
        (
            "SELECT * FROM events WHERE CommandLine = 'x' "
            "START '2026-01-01 00:00' STOP '2026-01-02 00:00' LIMIT 10",
            ("CommandLine",),
            10,
            "START '2026-01-01 00:00' STOP '2026-01-02 00:00'",
        ),
        (
            "SELECT * FROM events WHERE Image = 'x' LIMIT 10 LAST 1 HOURS",
            ("Image",),
            10,
            "LAST 1 HOURS",
        ),
        (
            "SELECT sourceip, COUNT(*) AS c FROM events GROUP BY sourceip "
            "ORDER BY c DESC LAST 1 HOURS LIMIT 100",
            ("sourceip",),
            100,
            "LAST 1 HOURS",
        ),
        (
            "SELECT * FROM events WHERE (Image = 'a' OR Image = 'b') "
            "AND Username IN ('root', 'admin') LAST 12 HOURS LIMIT 20",
            ("Image", "Username"),
            20,
            "LAST 12 HOURS",
        ),
    ],
)
def test_allowed_grammar_passes(
    query: str, fields: tuple[str, ...], limit: int, window: str
) -> None:
    result = static_check_aql_extended(query, _schema())
    assert isinstance(result, AqlExtendedCheckResult)
    assert result.status == "PASS", result.errors
    assert result.fields == fields
    assert result.unknownFields == ()
    assert result.errors == ()
    assert result.limit == limit
    assert result.window == window


# --------------------------------------------------------------------------- #
# M16-01 AC(1): the three canonical L1 queries pass on their exact text.
#
# The L1 text is verbatim from ``docs/M16-tickets.md`` §M16-01 ("Канонические
# AQL — версия L1"). The field-sample query carries the source-type placeholder
# ``'…'`` in the spec; a concrete value is checked alongside it.
# --------------------------------------------------------------------------- #
L1_SCHEMA = ("devicetype", "logsourceid", "qid")

L1_SOURCES = (
    "SELECT LOGSOURCETYPENAME(devicetype), LOGSOURCENAME(logsourceid), COUNT(*) "
    "FROM events GROUP BY devicetype, logsourceid LAST 24 HOURS"
)
L1_EVENT_CATALOG = (
    "SELECT LOGSOURCETYPENAME(devicetype), QIDNAME(qid), qid, COUNT(*) "
    "FROM events GROUP BY devicetype, qid LAST 24 HOURS"
)
L1_FIELD_SAMPLE = (
    "SELECT *, UTF8(payload) AS raw FROM events "
    "WHERE LOGSOURCETYPENAME(devicetype)='…' LAST 1 HOURS LIMIT 100"
)
L1_FIELD_SAMPLE_REAL = (
    "SELECT *, UTF8(payload) AS raw FROM events "
    "WHERE LOGSOURCETYPENAME(devicetype)='Windows Security' LAST 1 HOURS LIMIT 100"
)


@pytest.mark.parametrize(
    ("query", "limit", "window"),
    [
        (L1_SOURCES, None, "LAST 24 HOURS"),
        (L1_EVENT_CATALOG, None, "LAST 24 HOURS"),
        (L1_FIELD_SAMPLE, 100, "LAST 1 HOURS"),
        (L1_FIELD_SAMPLE_REAL, 100, "LAST 1 HOURS"),
    ],
)
def test_m16_l1_canonical_queries_pass(
    query: str, limit: int | None, window: str
) -> None:
    result = static_check_aql_extended(query, _schema(L1_SCHEMA))
    assert result.status == "PASS", result.errors
    assert result.unknownFields == ()
    assert result.errors == ()
    assert result.limit == limit
    assert result.window == window


# --------------------------------------------------------------------------- #
# AC(2): a window is mandatory; a bounded LIMIT is mandatory unless aggregate.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM events WHERE Image = 'x' LIMIT 10",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS",
        "SELECT * FROM events WHERE Image = 'x'",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 0",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT -5",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 100000",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1.5",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT '10'",
        "SELECT * FROM events WHERE Image = 'x' LAST 0 HOURS LIMIT 10",
    ],
)
def test_missing_window_or_unbounded_limit_fails(query: str) -> None:
    result = static_check_aql_extended(query, _schema())
    assert result.status == "FAIL"
    assert result.errors


def test_limit_is_optional_only_for_aggregate_queries() -> None:
    aggregate = static_check_aql_extended(
        "SELECT Image, COUNT(*) FROM events GROUP BY Image LAST 1 HOURS", _schema()
    )
    assert aggregate.status == "PASS", aggregate.errors
    assert aggregate.limit is None

    group_without_count = static_check_aql_extended(
        "SELECT Image FROM events GROUP BY Image LAST 1 HOURS", _schema()
    )
    assert group_without_count.status == "FAIL"
    assert any("LIMIT" in error for error in group_without_count.errors)

    plain_without_limit = static_check_aql_extended(
        "SELECT Image FROM events LAST 1 HOURS", _schema()
    )
    assert plain_without_limit.status == "FAIL"
    assert any("LIMIT" in error for error in plain_without_limit.errors)


def test_system_functions_in_where_and_group_by_are_closed() -> None:
    where_ok = static_check_aql_extended(
        "SELECT * FROM events WHERE LOGSOURCETYPENAME(devicetype) = 'Windows Security' "
        "LAST 1 HOURS LIMIT 10",
        _schema(),
    )
    assert where_ok.status == "PASS", where_ok.errors

    group_ok = static_check_aql_extended(
        "SELECT LOGSOURCETYPENAME(devicetype), COUNT(*) FROM events "
        "GROUP BY LOGSOURCETYPENAME(devicetype) LAST 1 HOURS",
        _schema(),
    )
    assert group_ok.status == "PASS", group_ok.errors

    for query in (
        "SELECT * FROM events WHERE lower(Image) = 'x' LAST 1 HOURS LIMIT 1",
        "SELECT * FROM events WHERE LOGSOURCETYPENAME(logsourceid) = 'x' "
        "LAST 1 HOURS LIMIT 1",
        "SELECT * FROM events WHERE UTF8(devicetype) = 'x' LAST 1 HOURS LIMIT 1",
    ):
        result = static_check_aql_extended(query, _schema())
        assert result.status == "FAIL", query
        assert result.errors


def test_logsourcetypename_requires_devicetype_not_logsourceid() -> None:
    wrong = static_check_aql_extended(
        "SELECT LOGSOURCETYPENAME(logsourceid) AS src FROM events "
        "LAST 1 DAYS LIMIT 5",
        _schema(),
    )
    assert wrong.status == "FAIL"
    assert any("devicetype" in error for error in wrong.errors)

    right = static_check_aql_extended(
        "SELECT LOGSOURCETYPENAME(devicetype) AS src FROM events "
        "LAST 1 DAYS LIMIT 5",
        _schema(),
    )
    assert right.status == "PASS", right.errors


def test_utf8_and_logsourcename_require_their_system_fields() -> None:
    assert (
        static_check_aql_extended(
            "SELECT UTF8(payload) FROM events LAST 1 HOURS LIMIT 5", _schema()
        ).status
        == "PASS"
    )
    assert (
        static_check_aql_extended(
            "SELECT LOGSOURCENAME(logsourceid) FROM events LAST 1 HOURS LIMIT 5",
            _schema(),
        ).status
        == "PASS"
    )
    for query in (
        "SELECT UTF8(devicetype) FROM events LAST 1 HOURS LIMIT 5",
        "SELECT UTF8(Image) FROM events LAST 1 HOURS LIMIT 5",
        "SELECT LOGSOURCENAME(devicetype) FROM events LAST 1 HOURS LIMIT 5",
        "SELECT LOGSOURCENAME(qid) FROM events LAST 1 HOURS LIMIT 5",
    ):
        result = static_check_aql_extended(query, _schema())
        assert result.status == "FAIL", query


# --------------------------------------------------------------------------- #
# AC(3): any field outside the approved inventory fails, in every clause.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "query",
    [
        "SELECT Mystery FROM events LAST 1 HOURS LIMIT 10",
        "SELECT * FROM events WHERE Mystery = 'x' LAST 1 HOURS LIMIT 10",
        "SELECT Image FROM events GROUP BY Mystery LAST 1 HOURS LIMIT 10",
        "SELECT Image FROM events ORDER BY Mystery ASC LAST 1 HOURS LIMIT 10",
        "SELECT COUNT(Mystery) FROM events LAST 1 HOURS LIMIT 10",
        'SELECT "Policy Name" FROM events LAST 1 HOURS LIMIT 10',
    ],
)
def test_field_outside_inventory_fails(query: str) -> None:
    result = static_check_aql_extended(query, _schema())
    assert result.status == "FAIL"
    assert "Mystery" in result.unknownFields or "Policy Name" in result.unknownFields


def test_unknown_field_is_reported_but_known_fields_are_kept() -> None:
    result = static_check_aql_extended(
        "SELECT Image FROM events WHERE Image = 'x' AND Mystery = 'y' "
        "LAST 1 HOURS LIMIT 10",
        _schema(),
    )
    assert result.status == "FAIL"
    assert result.unknownFields == ("Mystery",)
    assert "Image" in result.fields


def test_case_sensitive_inventory_membership() -> None:
    result = static_check_aql_extended(
        "SELECT * FROM events WHERE commandline = 'x' LAST 1 HOURS LIMIT 10",
        _schema(),
    )
    assert result.status == "FAIL"
    assert result.unknownFields == ("commandline",)


# --------------------------------------------------------------------------- #
# AC(4): UNION, subqueries, unknown functions, injections, multiple statements.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "query",
    [
        "SELECT * FROM events WHERE Image = 'x' UNION SELECT * FROM events "
        "LAST 1 HOURS LIMIT 1",
        "SELECT * FROM events WHERE Image = (SELECT * FROM events) "
        "LAST 1 HOURS LIMIT 1",
        "SELECT lower(CommandLine) FROM events LAST 1 HOURS LIMIT 1",
        "SELECT QIDNAME(Image) FROM events LAST 1 HOURS LIMIT 1",
        "SELECT LOGSOURCETYPENAME(qid) FROM events LAST 1 HOURS LIMIT 1",
        "SELECT * FROM flows WHERE Image = 'x' LAST 1 HOURS LIMIT 1",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1; DROP TABLE events",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1 -- comment",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1 /* c */",
        "SELECT * FROM events WHERE Image = 'x' OR 1 = 1 LAST 1 HOURS LIMIT 1",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1 LIMIT 2",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1 LAST 1 HOURS",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS DELETE FROM events",
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1\\",
        'SELECT "a\\"b" FROM events LAST 1 HOURS LIMIT 1',
        "SELECT * FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 1 ORDER",
    ],
)
def test_unsafe_constructs_fail(query: str) -> None:
    result = static_check_aql_extended(query, _schema())
    assert result.status == "FAIL"
    assert result.errors


# --------------------------------------------------------------------------- #
# AC(5): depth and token limits are bounded.
# --------------------------------------------------------------------------- #
def test_depth_limit_is_enforced() -> None:
    nested = "(" * 40 + "Image = 'x'" + ")" * 40
    result = static_check_aql_extended(
        f"SELECT * FROM events WHERE {nested} LAST 1 HOURS LIMIT 10", _schema()
    )
    assert result.status == "FAIL"
    assert any("DEPTH" in error for error in result.errors)


def test_token_limit_is_enforced() -> None:
    predicate = " OR ".join(f"Image = 'x{index}'" for index in range(400))
    result = static_check_aql_extended(
        f"SELECT * FROM events WHERE {predicate} LAST 1 HOURS LIMIT 10", _schema()
    )
    assert result.status == "FAIL"
    assert any("TOKEN" in error for error in result.errors)


# --------------------------------------------------------------------------- #
# Static-only guarantee and frozen base path.
# --------------------------------------------------------------------------- #
def test_extended_check_never_opens_a_socket() -> None:
    with socket_guard():
        result = static_check_aql_extended(
            "SELECT Image FROM events WHERE Image = 'x' LAST 1 HOURS LIMIT 10",
            _schema(),
        )
    assert result.status == "PASS"


def test_base_static_check_is_unchanged() -> None:
    """The frozen base path still accepts a bare predicate without window/LIMIT."""
    base = static_check_aql(
        "SELECT * FROM events WHERE CommandLine = 'x'", _schema()
    )
    assert base.status == "PASS"
    assert base.fields == ("CommandLine",)


def test_empty_query_fails() -> None:
    assert static_check_aql_extended("", _schema()).status == "FAIL"
    assert static_check_aql_extended("   ", _schema()).status == "FAIL"
