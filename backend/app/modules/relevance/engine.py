"""Deterministic relevance rules v1 (no AI).

Three-valued logic: unknown inventory or context is never turned into a
negative decision. See the M1 specification section 5.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FactorState = Literal["MATCH", "NO_MATCH", "UNKNOWN", "NOT_APPLICABLE"]
Outcome = Literal["MATCH", "NO_MATCH", "UNKNOWN"]
RULE_VERSION = "relevance-v1"
RULE_VERSION_V2 = "relevance-v2"


@dataclass(frozen=True)
class FactorResult:
    factor: str
    state: FactorState
    evidence_field: str
    evidence_value: str
    explanation: str


@dataclass(frozen=True)
class RelevanceInput:
    """Exact inputs: report revision facts and declared organization profile."""

    platforms: tuple[str, ...]
    applicability: Literal["partial", "exhaustive"]
    sectors: tuple[str, ...]
    geography: tuple[str, ...]
    org_platforms: tuple[str, ...]
    org_sector: str | None
    org_geo: tuple[str, ...]
    # v2 only: missing approved context is evidence, never a negative decision.
    context_complete: bool = True
    inventory_approved: bool = False
    rule_version: str = RULE_VERSION


@dataclass(frozen=True)
class RelevanceResult:
    outcome: Outcome
    factors: tuple[FactorResult, ...]
    rationale: str
    rule_version: str = RULE_VERSION


def _normalized(values: tuple[str, ...]) -> set[str]:
    return {value.strip().lower() for value in values if value and value.strip()}


def _platform_factor(data: RelevanceInput) -> FactorResult:
    report = _normalized(data.platforms)
    org = _normalized(data.org_platforms)
    if not report or not org:
        missing = "report" if not report else "organization"
        return FactorResult(
            "platform",
            "UNKNOWN",
            "platforms",
            ",".join(sorted(org)),
            f"The {missing} platform inventory is unknown; applicability cannot be decided.",
        )
    common = report & org
    if common:
        joined = ", ".join(sorted(common))
        return FactorResult(
            "platform",
            "MATCH",
            "platforms",
            joined,
            f"Declared organization platform intersects the affected platforms: {joined}.",
        )
    if data.applicability == "exhaustive":
        return FactorResult(
            "platform",
            "NO_MATCH",
            "platforms",
            ",".join(sorted(org)),
            "The advisory is exhaustive and none of the affected platforms is declared.",
        )
    return FactorResult(
        "platform",
        "UNKNOWN",
        "platforms",
        ",".join(sorted(org)),
        "Platforms are disjoint, but the advisory is partial; other versions may be affected.",
    )


def _sector_factor(data: RelevanceInput) -> FactorResult:
    report = _normalized(data.sectors)
    org = (data.org_sector or "").strip().lower()
    if not report or not org:
        return FactorResult(
            "sector",
            "UNKNOWN",
            "sector",
            org or "-",
            "Sector information is missing on one side; it is neutral and never decisive.",
        )
    if org in report:
        return FactorResult(
            "sector",
            "MATCH",
            "sector",
            org,
            "The organization sector is named by the report.",
        )
    return FactorResult(
        "sector",
        "NOT_APPLICABLE",
        "sector",
        org,
        "The report names other sectors; this factor is neutral on its own.",
    )


def _geography_factor(data: RelevanceInput) -> FactorResult:
    report = _normalized(data.geography)
    org = _normalized(data.org_geo)
    if not report or not org:
        return FactorResult(
            "geography",
            "UNKNOWN",
            "geo",
            ",".join(sorted(org)),
            "Geography is missing on one side; it is neutral and never decisive.",
        )
    common = report & org
    if common:
        return FactorResult(
            "geography",
            "MATCH",
            "geo",
            ",".join(sorted(common)),
            "The organization geography is named.",
        )
    return FactorResult(
        "geography",
        "NOT_APPLICABLE",
        "geo",
        ",".join(sorted(org)),
        "The report names other geographies; this factor is neutral on its own.",
    )


def _inventory_factor(*, approved: bool = False) -> FactorResult:
    if approved:
        return FactorResult(
            "siem_inventory",
            "UNKNOWN",
            "siem",
            "approved inventory revision",
            "The inventory revision is approved, but reports carry no SIEM/source "
            "requirement; the factor stays neutral.",
        )
    return FactorResult(
        "siem_inventory",
        "UNKNOWN",
        "siem",
        "-",
        "Reports carry no SIEM/source requirement in M1; the declared inventory is not verified.",
    )


def _incomplete_context_factors(
    factors: tuple[FactorResult, ...],
) -> tuple[FactorResult, ...]:
    """An unavailable approved revision can never become NO_MATCH."""
    return tuple(
        FactorResult(
            factor.factor,
            "UNKNOWN",
            factor.evidence_field,
            factor.evidence_value,
            "Approved customer context is incomplete; this factor stays unknown.",
        )
        for factor in factors
    )


def evaluate(data: RelevanceInput) -> RelevanceResult:
    """Evaluate the deterministic matrix; never a naive score."""
    factors = (
        _platform_factor(data),
        _sector_factor(data),
        _geography_factor(data),
        _inventory_factor(approved=data.inventory_approved),
    )
    platform = factors[0]

    if not data.context_complete:
        return RelevanceResult(
            outcome="UNKNOWN",
            factors=_incomplete_context_factors(factors),
            rationale=(
                "Approved profile, PIR and inventory revisions are required; "
                "missing context stays UNKNOWN rather than NO_MATCH."
            ),
            rule_version=data.rule_version,
        )

    if platform.state == "NO_MATCH" and data.applicability == "exhaustive":
        outcome: Outcome = "NO_MATCH"
        rationale = "Exhaustive advisory with no declared platform in common."
    elif platform.state == "MATCH":
        outcome = "MATCH"
        rationale = "Declared platform overlaps the affected platforms."
    else:
        outcome = "UNKNOWN"
        rationale = (
            "Platform applicability is not established; sector agreement alone is not proof."
        )

    return RelevanceResult(
        outcome=outcome,
        factors=factors,
        rationale=rationale,
        rule_version=data.rule_version,
    )
