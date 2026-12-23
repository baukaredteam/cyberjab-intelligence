"""Quality gates: G0 is real in H-03; G1-G5 are typed skeletons for later stages.

All gates are deterministic code over immutable artifacts pinned by
`artifact_id + digest`. G0 checks the S0 RunContext against the run it is
attached to and maps relevance to PASS / NEEDS_CONTEXT / SKIP.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    BudgetSpec,
    RunContext,
    StageArtifactInvalid,
    TriggerRef,
    digest_body,
)

GATE_OUTCOMES: dict[str, tuple[str, ...]] = {
    "G0": ("PASS", "NEEDS_CONTEXT", "SKIP"),
    "G1": ("PASS", "FAIL", "NEEDS_CONTEXT"),
    "G2": ("PASS", "FAIL"),
    "G3": ("GO", "CONDITIONAL", "NO_GO"),
    "G4": ("PASS", "FAIL"),
    "G5": ("PASS", "INCONCLUSIVE", "ESCALATE"),
    "H1": ("ACCEPT", "REJECT", "REQUEST_CHANGES"),
    "H2": ("ACCEPT", "REJECT", "REQUEST_CHANGES"),
    "H3": ("ACCEPT", "REJECT", "REQUEST_CHANGES"),
}

GATE_ARTIFACT_TYPE: dict[str, str] = {
    "G0": "RUN_CONTEXT",
    "G1": "INTEL_BRIEF",
    "G2": "HYPOTHESIS_PROPOSAL",
    "G3": "HUNT_PLAN",
    "G4": "QUERY_DRAFT",
    "G5": "HUNT_OUTCOME",
    "H1": "HUNT_HYPOTHESIS_CARD_VIEW",
    "H2": "HUNT_OUTCOME",
    "H3": "HUNT_REPORT_DRAFT",
}

_RELEVANCE_TO_GATE: dict[str, tuple[str, str]] = {
    "MATCH": ("PASS", "RELEVANCE_MATCH"),
    "UNKNOWN": ("NEEDS_CONTEXT", "RELEVANCE_UNKNOWN"),
    "NO_MATCH": ("SKIP", "RELEVANCE_NO_MATCH"),
}


class GateNotImplementedError(NotImplementedError):
    """G1-G5 are declared skeletons until their stage tickets land."""


@dataclass(frozen=True)
class GateEvaluation:
    gate: str
    outcome: str
    reason_code: str
    details: dict[str, Any]


def _parse_run_context(artifact: Mapping[str, Any]) -> RunContext:
    body = artifact.get("body")
    if not isinstance(body, Mapping):
        raise StageArtifactInvalid("artifact body must be an object")
    digest = artifact.get("digest")
    if not isinstance(digest, str) or digest != digest_body(body):
        raise StageArtifactInvalid("artifact digest does not match its canonical body")
    try:
        return RunContext.model_validate(body)
    except Exception as exc:  # pydantic.ValidationError, kept as a safe refusal
        raise StageArtifactInvalid("artifact body failed the RunContext contract") from exc


def evaluate_g0(run: Mapping[str, Any], artifact: Mapping[str, Any]) -> GateEvaluation:
    """Scope gate over the S0 RUN_CONTEXT artifact."""
    if artifact.get("artifact_type") != GATE_ARTIFACT_TYPE["G0"]:
        raise StageArtifactInvalid("G0 requires a RUN_CONTEXT artifact")
    if artifact.get("stage") != "S0":
        raise StageArtifactInvalid("G0 requires the S0 stage")
    context = _parse_run_context(artifact)

    if context.customerId != run.get("customer_id"):
        raise StageArtifactInvalid("RunContext customer does not match the run")
    if context.runId != run.get("id"):
        raise StageArtifactInvalid("RunContext run id does not match the run")
    if context.trigger.kind != run.get("trigger_kind"):
        raise StageArtifactInvalid("RunContext trigger kind does not match the run")
    try:
        run_ref = TriggerRef.model_validate(run.get("trigger_ref"))
        run_budget = BudgetSpec.model_validate(run.get("budget"))
    except Exception as exc:
        raise StageArtifactInvalid("run pins are malformed") from exc
    if context.trigger.ref.present() != run_ref.present():
        raise StageArtifactInvalid("RunContext trigger ref does not match the run")
    if context.budget != run_budget:
        raise StageArtifactInvalid("RunContext budget does not match the run")
    if context.stageSetVersion != STAGE_SET_VERSION:
        raise StageArtifactInvalid("RunContext stage set version is not current")
    if artifact.get("report_id") != context.reportId:
        raise StageArtifactInvalid("artifact report pin does not match the body")
    if artifact.get("report_revision_id") != context.reportRevisionId:
        raise StageArtifactInvalid("artifact report revision pin does not match the body")
    if artifact.get("report_digest") != context.reportDigest:
        raise StageArtifactInvalid("artifact report digest pin does not match the body")
    if artifact.get("profile_revision_id") != context.profileRevisionId:
        raise StageArtifactInvalid("artifact profile pin does not match the body")
    if artifact.get("inventory_revision_id") != context.inventoryRevisionId:
        raise StageArtifactInvalid("artifact inventory pin does not match the body")

    outcome, reason_code = _RELEVANCE_TO_GATE[context.relevance.outcome]
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "relevanceOutcome": context.relevance.outcome,
        "ruleVersion": context.relevance.ruleVersion,
    }
    return GateEvaluation(
        gate="G0", outcome=outcome, reason_code=reason_code, details=details
    )


def evaluate_gate(
    gate: str, run: Mapping[str, Any], artifact: Mapping[str, Any]
) -> GateEvaluation:
    """Dispatch a quality gate; only G0 exists in the H-03 core."""
    if gate == "G0":
        return evaluate_g0(run, artifact)
    if gate in GATE_OUTCOMES:
        raise GateNotImplementedError(f"{gate} evaluator lands with its stage ticket")
    raise GateNotImplementedError(f"unknown gate {gate!r}")


__all__ = [
    "GATE_ARTIFACT_TYPE",
    "GATE_OUTCOMES",
    "GateEvaluation",
    "GateNotImplementedError",
    "evaluate_g0",
    "evaluate_gate",
]
