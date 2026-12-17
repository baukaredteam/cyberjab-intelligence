"""Deterministic hunt relevance gate (M10-03).

Pure policy layer over the M1 relevance engine. For one customer and report it
returns a gate decision without any model or network call:

* MATCH -> GENERATE
* UNKNOWN -> NEEDS_CONTEXT
* NO_MATCH -> SKIP (the service wrapper records the audit event)

Declared ``technologies`` are mapped onto the engine's platform inventory
(A-5); sector and geography stay neutral and the engine matrix is unchanged.
When the approved customer context is incomplete, ``evaluate()`` is never
called: the gate returns UNKNOWN with no factors.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.relevance import engine as relevance_engine
from app.modules.relevance.engine import (
    RULE_VERSION,
    FactorResult,
    RelevanceInput,
    RelevanceResult,
)

GateOutcome = Literal["MATCH", "UNKNOWN", "NO_MATCH"]
GateDecision = Literal["GENERATE", "NEEDS_CONTEXT", "SKIP"]
GateFactorState = Literal["MATCH", "NO_MATCH", "UNKNOWN", "NOT_APPLICABLE"]

_DECISION_BY_OUTCOME: dict[GateOutcome, GateDecision] = {
    "MATCH": "GENERATE",
    "UNKNOWN": "NEEDS_CONTEXT",
    "NO_MATCH": "SKIP",
}


class GateFactor(BaseModel):
    """One deterministic factor in the gate output."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    factor: str
    state: GateFactorState
    evidence_field: str
    evidence_value: str
    explanation: str


class RelevanceGateOut(BaseModel):
    """The frozen relevance-gate contract (M10-03)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    outcome: GateOutcome
    factors: list[GateFactor] = Field(default_factory=list)
    ruleVersion: str = RULE_VERSION
    decision: GateDecision


def decision_for(outcome: GateOutcome) -> GateDecision:
    """The single deterministic outcome -> decision mapping."""
    return _DECISION_BY_OUTCOME[outcome]


def profile_platforms(content: Mapping[str, Any]) -> tuple[str, ...]:
    """Organization platforms plus declared technologies/vendors (A-5)."""
    values: list[str] = []
    for field in ("platforms", "technologies"):
        raw = content.get(field)
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            continue
        for item in raw:
            if isinstance(item, str):
                value = item.strip()
                if value:
                    values.append(value)
    return tuple(values)


def _factor_out(factor: FactorResult) -> GateFactor:
    return GateFactor(
        factor=factor.factor,
        state=factor.state,
        evidence_field=factor.evidence_field,
        evidence_value=factor.evidence_value,
        explanation=factor.explanation,
    )


def gate_evaluate(
    customer_id: uuid.UUID, data: RelevanceInput
) -> tuple[RelevanceGateOut, RelevanceResult | None]:
    """Gate one input; the engine result is returned only when it was evaluated."""
    if not data.context_complete:
        out = RelevanceGateOut(
            customerId=customer_id,
            outcome="UNKNOWN",
            factors=[],
            ruleVersion=data.rule_version,
            decision=_DECISION_BY_OUTCOME["UNKNOWN"],
        )
        return out, None
    result = relevance_engine.evaluate(data)
    outcome = result.outcome
    out = RelevanceGateOut(
        customerId=customer_id,
        outcome=outcome,
        factors=[_factor_out(factor) for factor in result.factors],
        ruleVersion=result.rule_version,
        decision=_DECISION_BY_OUTCOME[outcome],
    )
    return out, result


def gate_relevance(customer_id: uuid.UUID, data: RelevanceInput) -> RelevanceGateOut:
    """Pure deterministic gate; never calls the engine for incomplete context."""
    out, _ = gate_evaluate(customer_id, data)
    return out


__all__ = [
    "GateDecision",
    "GateFactor",
    "GateFactorState",
    "GateOutcome",
    "RelevanceGateOut",
    "decision_for",
    "gate_evaluate",
    "gate_relevance",
    "profile_platforms",
]
