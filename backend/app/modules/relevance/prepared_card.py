"""Prepared analysis card from deterministic templates (analysis-brief-v1)."""

from __future__ import annotations

from typing import Any

from app.modules.relevance.engine import RelevanceResult

TEMPLATE_VERSION = "analysis-brief-v1"

_ROUTE = {"MATCH": "START_ANALYSIS", "UNKNOWN": "NEEDS_CONTEXT", "NO_MATCH": "ARCHIVE"}


def prepare_card(
    *, organization: str, report_title: str, result: RelevanceResult
) -> dict[str, Any]:
    """Build the card; templates are code, versioned and unit-tested."""
    platform = next(f for f in result.factors if f.factor == "platform")
    open_factors = [f for f in result.factors if f.state == "UNKNOWN"]
    return {
        "template_version": TEMPLATE_VERSION,
        "rule_version": result.rule_version,
        "outcome": result.outcome,
        "relevance_summary": [
            {
                "factor": factor.factor,
                "state": factor.state,
                "evidence_field": factor.evidence_field,
                "evidence_value": factor.evidence_value,
                "explanation": factor.explanation,
            }
            for factor in result.factors
        ],
        "hypothesis_brief": {
            "statement": (
                f"{organization} may be affected by '{report_title}' because "
                f"{platform.explanation.lower()}"
                if result.outcome == "MATCH"
                else f"{organization} relevance to '{report_title}' is not established."
            ),
            "rationale": result.rationale,
            "alternatives": [
                "The declared inventory is incomplete or outdated.",
                "The advisory applies only to specific product versions.",
            ],
        },
        "evidence_pointers": [
            {
                "source": "report revision",
                "field": "affected_platforms/applicability",
                "value": platform.evidence_value,
            },
            {
                "source": "organization profile revision",
                "field": platform.evidence_field,
                "value": platform.evidence_value,
            },
        ],
        "limitations": [
            "Declared inventory is not verified.",
            "Report applicability is not a statement of compromise.",
            *[
                f"Unknown factor: {factor.factor} ({factor.explanation})"
                for factor in open_factors
            ],
        ],
        "recommended_route": _ROUTE[result.outcome],
    }
