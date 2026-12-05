"""Deterministic relevance matrix R1/R2 x A/B and three-valued edge cases."""

from __future__ import annotations

import pytest

from app.modules.relevance.engine import RelevanceInput, evaluate
from app.modules.relevance.prepared_card import prepare_card

ORG_A = {"org_platforms": ("windows",), "org_sector": "aviation", "org_geo": ("Kazakhstan",)}
ORG_B = {"org_platforms": ("macos",), "org_sector": "finance", "org_geo": ("Singapore",)}
R1 = {
    "platforms": ("windows",),
    "applicability": "partial",
    "sectors": (),
    "geography": (),
}
R2 = {
    "platforms": ("macos",),
    "applicability": "exhaustive",
    "sectors": (),
    "geography": (),
}


def _input(report: dict[str, object], org: dict[str, object]) -> RelevanceInput:
    return RelevanceInput(**report, **org)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("report", "org", "expected"),
    [
        (R1, ORG_A, "MATCH"),
        (R1, ORG_B, "UNKNOWN"),
        (R2, ORG_A, "NO_MATCH"),
        (R2, ORG_B, "MATCH"),
    ],
)
def test_matrix(report: dict[str, object], org: dict[str, object], expected: str) -> None:
    assert evaluate(_input(report, org)).outcome == expected


def test_unknown_inventory_is_never_no_match() -> None:
    org = {**ORG_A, "org_platforms": ()}
    result = evaluate(_input(R2, org))
    assert result.outcome == "UNKNOWN"
    assert result.factors[0].state == "UNKNOWN"


def test_unknown_sector_is_unknown_not_not_applicable() -> None:
    org = {**ORG_A, "org_sector": None}
    result = evaluate(_input({**R1, "sectors": ("finance",)}, org))
    sector = next(f for f in result.factors if f.factor == "sector")
    assert sector.state == "UNKNOWN"


def test_sector_alone_never_produces_match() -> None:
    report = {**R1, "platforms": ("linux",), "sectors": ("aviation",)}
    assert evaluate(_input(report, ORG_A)).outcome == "UNKNOWN"


def test_partial_disjoint_is_unknown() -> None:
    report = {**R1, "platforms": ("macos",)}
    assert evaluate(_input(report, ORG_A)).outcome == "UNKNOWN"


def test_prepared_card_routes_and_limitations() -> None:
    card = prepare_card(
        organization="Northwind Aviation",
        report_title="Endpoint hardening policy review",
        result=evaluate(_input(R1, ORG_A)),
    )
    assert card["recommended_route"] == "START_ANALYSIS"
    assert card["template_version"] == "analysis-brief-v1"
    assert any("not verified" in item for item in card["limitations"])
    assert card["relevance_summary"][0]["evidence_field"] == "platforms"
