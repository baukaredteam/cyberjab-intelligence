"""M15-05a positive control and the five closure codes.

Pure tests only: no database, no sockets, no live provider calls. The pair
checker and the closure classifier are deterministic functions over closed
contracts, so every path runs under ``socket_guard()``. The invariants the
ticket fixes are: ``hunt = selector AND discriminator`` while ``control =
selector`` on the *same* source and window, an empty hunt without a positive
control is ``negative_unverified`` and never ``closed_negative``, coverage is
tallied only over ``closed_findings``/``closed_negative``, and the mapping from
a closure code to a legacy verdict is a frozen, exhaustive dictionary.
"""

from __future__ import annotations

import inspect
import re

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.modules.hunting.aql_static_check import ClosedField, ClosedFieldSchema
from app.modules.multiagent import closures as closures_module
from app.modules.multiagent import hunt_control as hunt_control_module
from app.modules.multiagent.closures import (
    CLOSURE_CODES,
    COVERAGE_CLOSURES,
    ClosureInput,
    ClosureVerdict,
    classify,
    counts_toward_coverage,
    coverage_count,
    decide_closure,
    legacy_verdict,
)
from app.modules.multiagent.hunt_control import (
    CONTROL_NOT_SELECTOR,
    HuntControlPair,
    build_hunt_control_pair,
    check_hunt_control_pair,
)
from tests.m8_llm_spy import socket_guard

APPROVED = (
    "logsourceid",
    "CommandLine",
    "Image",
    "ParentImage",
    "Username",
    "destinationip",
)
WINDOW = "LAST 24 HOURS"
OTHER_WINDOW = "LAST 1 HOURS"
SOURCE = "qradar-dc-01"
SELECTOR = "Image = 'svchost'"
DISCRIMINATOR = "ParentImage = 'powershell.exe' AND CommandLine LIKE '% -enc %'"


def _schema(names: tuple[str, ...] = APPROVED) -> ClosedFieldSchema:
    return ClosedFieldSchema(
        fields=tuple(ClosedField(name=name, type="keyword") for name in names)
    )


def _pair(**over: object) -> HuntControlPair:
    values: dict[str, object] = {
        "source_id": SOURCE,
        "window": WINDOW,
        "selector": SELECTOR,
        "discriminator": DISCRIMINATOR,
    }
    values.update(over)
    return build_hunt_control_pair(**values)  # type: ignore[arg-type]


def _raw_pair(
    hunt: str, control: str, *, source: str = SOURCE, window: str = WINDOW
) -> HuntControlPair:
    return HuntControlPair(
        huntAql=hunt, controlAql=control, sourceId=source, window=window
    )


# --------------------------------------------------------------------------- #
# AC(1): control = selector of the same source/window; hunt = selector AND disc.
# --------------------------------------------------------------------------- #
def test_builder_emits_hunt_as_selector_and_discriminator() -> None:
    pair = _pair()
    assert SELECTOR in pair.controlAql
    assert DISCRIMINATOR not in pair.controlAql
    assert SELECTOR in pair.huntAql
    assert DISCRIMINATOR in pair.huntAql
    assert pair.huntAql != pair.controlAql
    assert pair.sourceId == SOURCE
    assert pair.window == WINDOW


def test_checker_passes_a_valid_pair_and_reports_its_parts() -> None:
    result = check_hunt_control_pair(_pair(), _schema())
    assert result.status == "PASS"
    assert result.errors == ()
    assert result.sourceId == SOURCE
    assert result.window == WINDOW
    assert set(result.discriminatorFields) == {"ParentImage", "CommandLine"}


def test_checker_requires_the_control_to_be_the_selector_of_the_hunt() -> None:
    hunt = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') AND (ParentImage = 'x') {WINDOW} LIMIT 100"
    )
    control = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Username = 'root') {WINDOW} LIMIT 100"
    )
    result = check_hunt_control_pair(_raw_pair(hunt, control), _schema())
    assert result.status == "FAIL"
    assert CONTROL_NOT_SELECTOR in result.errors


def test_checker_rejects_a_control_that_drops_or_adds_more_than_the_discriminator() -> None:
    hunt = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') {WINDOW} LIMIT 100"
    )
    control = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') AND (Username = 'root') {WINDOW} LIMIT 100"
    )
    result = check_hunt_control_pair(_raw_pair(hunt, control), _schema())
    assert result.status == "FAIL"
    assert CONTROL_NOT_SELECTOR in result.errors


def test_checker_fails_a_field_outside_the_inventory() -> None:
    pair = _pair(selector="UnknownField = 'x'")
    result = check_hunt_control_pair(pair, _schema())
    assert result.status == "FAIL"
    assert any("UnknownField" in error for error in result.errors)


def test_pair_rejects_a_different_window() -> None:
    hunt = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') {WINDOW} LIMIT 100"
    )
    control = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') {OTHER_WINDOW} LIMIT 100"
    )
    with pytest.raises(PydanticValidationError):
        _raw_pair(hunt, control)


def test_pair_rejects_a_different_source() -> None:
    hunt = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') {WINDOW} LIMIT 100"
    )
    control = (
        f"SELECT * FROM events WHERE logsourceid = 'qradar-dc-99' "
        f"AND (Image = 'svchost') {WINDOW} LIMIT 100"
    )
    with pytest.raises(PydanticValidationError):
        _raw_pair(hunt, control)


def test_pair_rejects_a_declared_window_that_the_queries_do_not_use() -> None:
    hunt = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') {WINDOW} LIMIT 100"
    )
    control = (
        f"SELECT * FROM events WHERE logsourceid = '{SOURCE}' "
        f"AND (Image = 'svchost') {WINDOW} LIMIT 100"
    )
    with pytest.raises(PydanticValidationError):
        _raw_pair(hunt, control, window=OTHER_WINDOW)


def test_pair_rejects_a_source_id_with_a_quote() -> None:
    with pytest.raises(PydanticValidationError):
        _raw_pair(
            "SELECT * FROM events WHERE logsourceid = 'x' LAST 24 HOURS LIMIT 1",
            "SELECT * FROM events WHERE logsourceid = 'x' LAST 24 HOURS LIMIT 1",
            source="x' OR 1 = 1 --",
        )


def test_builder_requires_a_selector_and_a_discriminator() -> None:
    with pytest.raises(ValueError):
        _pair(selector="   ")
    with pytest.raises(ValueError):
        _pair(discriminator="")


def test_pair_checker_opens_no_socket() -> None:
    with socket_guard():
        result = check_hunt_control_pair(_pair(), _schema())
    assert result.status == "PASS"


# --------------------------------------------------------------------------- #
# AC(2): an empty hunt without a positive control is negative_unverified.
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "result",
    [
        ClosureInput(huntFindings=0),
        ClosureInput(huntFindings=0, controlPresent=False),
        ClosureInput(huntFindings=0, controlPresent=True, controlFindings=0),
    ],
)
def test_empty_hunt_without_a_positive_control_is_negative_unverified(
    result: ClosureInput,
) -> None:
    code = decide_closure(result)
    assert code == "negative_unverified"
    assert code != "closed_negative"


def test_empty_hunt_with_a_positive_control_is_a_closed_negative() -> None:
    code = decide_closure(
        ClosureInput(huntFindings=0, controlPresent=True, controlFindings=12)
    )
    assert code == "closed_negative"


def test_findings_close_as_findings() -> None:
    assert decide_closure(ClosureInput(huntFindings=3)) == "closed_findings"


def test_blocked_telemetry_and_unfeasible_close_their_own_codes() -> None:
    assert (
        decide_closure(ClosureInput(huntFindings=0, telemetryBlocked=True))
        == "blocked_telemetry"
    )
    assert decide_closure(ClosureInput(huntFindings=0, feasible=False)) == "unfeasible"


# --------------------------------------------------------------------------- #
# AC(3): coverage is tallied only over closed_findings/closed_negative.
# --------------------------------------------------------------------------- #
def test_coverage_counts_only_findings_and_negative() -> None:
    assert counts_toward_coverage("closed_findings") is True
    assert counts_toward_coverage("closed_negative") is True
    for code in ("blocked_telemetry", "negative_unverified", "unfeasible"):
        assert counts_toward_coverage(code) is False  # type: ignore[arg-type]


def test_coverage_set_is_exactly_the_two_verdict_bearing_codes() -> None:
    assert frozenset({"closed_findings", "closed_negative"}) == COVERAGE_CLOSURES


def test_coverage_count_over_a_mixed_list_ignores_unverified_closures() -> None:
    codes = (
        "closed_findings",
        "closed_negative",
        "negative_unverified",
        "blocked_telemetry",
        "unfeasible",
        "closed_negative",
    )
    assert coverage_count(codes) == 3  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# AC(4): the mapping onto the legacy verdicts is deterministic and exhaustive.
# --------------------------------------------------------------------------- #
def test_closure_mapping_to_legacy_verdicts_is_frozen() -> None:
    assert {code: legacy_verdict(code) for code in CLOSURE_CODES} == {
        "closed_findings": "SUPPORTED",
        "closed_negative": "REFUTED",
        "blocked_telemetry": "INCONCLUSIVE",
        "negative_unverified": "INCONCLUSIVE",
        "unfeasible": "INCONCLUSIVE",
    }


def test_classify_binds_the_code_to_its_legacy_verdict() -> None:
    verdict = classify(
        ClosureInput(huntFindings=0, controlPresent=True, controlFindings=4)
    )
    assert verdict == ClosureVerdict(
        code="closed_negative",
        legacyVerdict="REFUTED",
        countsTowardCoverage=True,
    )


def test_decide_closure_is_closed_and_deterministic() -> None:
    sample = ClosureInput(huntFindings=1, controlPresent=True, controlFindings=2)
    assert decide_closure(sample) == decide_closure(sample)
    assert decide_closure(sample) in CLOSURE_CODES


def test_closure_code_is_a_closed_list_of_five() -> None:
    assert len(CLOSURE_CODES) == 5
    assert len(set(CLOSURE_CODES)) == 5
    assert set(CLOSURE_CODES) == {
        "closed_findings",
        "closed_negative",
        "blocked_telemetry",
        "negative_unverified",
        "unfeasible",
    }


# --------------------------------------------------------------------------- #
# Purity: the two new modules never execute or reach the network.
# --------------------------------------------------------------------------- #
def test_modules_have_no_execution_or_network_primitives() -> None:
    for module in (hunt_control_module, closures_module):
        source = inspect.getsource(module)
        for forbidden in ("subprocess", "eval(", "exec(", "socket"):
            assert forbidden not in source


def test_modules_never_reference_other_stores() -> None:
    for module in (hunt_control_module, closures_module):
        source = inspect.getsource(module)
        for forbidden in ("memory.entries", "memory.facts", "analysis.hypotheses"):
            assert forbidden not in source
        assert not re.search(r"(?<![a-z_])memory\.\w", source)
