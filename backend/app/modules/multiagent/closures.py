"""M15-05a closures: five closed codes and their deterministic legacy verdicts.

A closure is the code-computed conclusion of one hunt, never a model answer.
The five codes are a closed list; the first two are the only ones that count as
*covered* telemetry, so a pipeline that tallies coverage must read only those:

* ``closed_findings`` -- the hunt returned rows; a positive result.
* ``closed_negative`` -- the hunt was empty while its positive control returned
  rows; a controlled, verified negative.
* ``blocked_telemetry`` -- the required telemetry was not available.
* ``negative_unverified`` -- the hunt was empty and there was no positive
  control (or the control was empty too); an *unverified* negative.
* ``unfeasible`` -- the hunt could not be run at all.

``negative_unverified`` exists precisely so an empty hunt without a control can
never masquerade as ``closed_negative``. The mapping onto the frozen legacy
``HuntVerdict`` (``SUPPORTED``/``REFUTED``/``INCONCLUSIVE``) is a fixed
dictionary; this module imports the frozen contract and changes nothing in it.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.harness.contracts import HuntVerdict

ClosureCode = Literal[
    "closed_findings",
    "closed_negative",
    "blocked_telemetry",
    "negative_unverified",
    "unfeasible",
]

CLOSURE_CODES: Final[tuple[ClosureCode, ...]] = (
    "closed_findings",
    "closed_negative",
    "blocked_telemetry",
    "negative_unverified",
    "unfeasible",
)

# Only a verified finding or a controlled negative says the telemetry was
# actually covered; the other three codes are observations about the hunt, not
# about the customer's visibility.
COVERAGE_CLOSURES: Final[frozenset[ClosureCode]] = frozenset(
    {"closed_findings", "closed_negative"}
)

_CLOSURE_TO_LEGACY_VERDICT: Final[dict[ClosureCode, HuntVerdict]] = {
    "closed_findings": "SUPPORTED",
    "closed_negative": "REFUTED",
    "blocked_telemetry": "INCONCLUSIVE",
    "negative_unverified": "INCONCLUSIVE",
    "unfeasible": "INCONCLUSIVE",
}


def legacy_verdict(code: ClosureCode) -> HuntVerdict:
    """The frozen legacy verdict for one closure code."""
    return _CLOSURE_TO_LEGACY_VERDICT[code]


def counts_toward_coverage(code: ClosureCode) -> bool:
    """True only for the two codes that mean the telemetry was covered."""
    return code in COVERAGE_CLOSURES


def coverage_count(codes: Iterable[ClosureCode]) -> int:
    """Count the codes that count toward coverage; the rest are ignored."""
    return sum(1 for code in codes if counts_toward_coverage(code))


class ClosureInput(BaseModel):
    """The code-observed outcome of one controlled hunt."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    huntFindings: int = Field(ge=0)
    controlPresent: bool = False
    controlFindings: int = Field(default=0, ge=0)
    telemetryBlocked: bool = False
    feasible: bool = True


class ClosureVerdict(BaseModel):
    """One closure code bound to its legacy verdict and its coverage weight."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: ClosureCode
    legacyVerdict: HuntVerdict
    countsTowardCoverage: bool


def decide_closure(result: ClosureInput) -> ClosureCode:
    """The deterministic closure of one hunt.

    ``unfeasible`` wins when the hunt could not run; a finding is a finding;
    otherwise a missing or empty control keeps the negative unverified, so
    ``closed_negative`` is reachable only with a non-empty control.
    """
    if not result.feasible:
        return "unfeasible"
    if result.huntFindings > 0:
        return "closed_findings"
    if result.telemetryBlocked:
        return "blocked_telemetry"
    if result.controlPresent and result.controlFindings > 0:
        return "closed_negative"
    return "negative_unverified"


def classify(result: ClosureInput) -> ClosureVerdict:
    """Decide the closure and bind it to its legacy verdict and coverage weight."""
    code = decide_closure(result)
    return ClosureVerdict(
        code=code,
        legacyVerdict=legacy_verdict(code),
        countsTowardCoverage=counts_toward_coverage(code),
    )


__all__ = [
    "CLOSURE_CODES",
    "COVERAGE_CLOSURES",
    "ClosureCode",
    "ClosureInput",
    "ClosureVerdict",
    "classify",
    "counts_toward_coverage",
    "coverage_count",
    "decide_closure",
    "legacy_verdict",
]
