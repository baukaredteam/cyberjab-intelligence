"""Quality gates: deterministic code over immutable artifacts pinned by
`artifact_id + digest`. G0 checks the S0 RunContext against the run and maps
the server-computed relevance outcome to PASS / NEEDS_CONTEXT / SKIP; client
relevance and digest claims are only checked for consistency, never trusted.
G1 verifies every IntelBrief quote against the pinned report text and refuses
integrity defects; G2 enforces the hypothesis rubric, alternatives, benign and
disproof, verified evidence, Admiralty ceiling, dedup and the three-proposal
limit. G3-G5 are typed skeletons; their evaluators are not implemented.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    BudgetSpec,
    HypothesisProposal,
    HypothesisProposalBatch,
    IntelBrief,
    RunContext,
    StageArtifactInvalid,
    TriggerRef,
    digest_body,
)
from app.modules.hunting.contracts import HuntAdmiralty
from app.modules.hunting.evidence_verifier import verify_quote
from app.modules.intel.admiralty import weakest_admiralty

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

_LOCAL_CLAIM_PATTERNS: tuple[str, ...] = (
    "is compromised",
    "has been compromised",
    "confirmed compromise",
    "compromised host confirmed",
    "validated locally",
    "local validation confirms",
    "локально подтвержд",
    "подтверждена компрометация",
)
_CONFIDENCE_RANK: dict[str, int] = {"LOW": 0, "MODERATE": 1, "HIGH": 2}
_RUBRIC_MIN = 10
_RUBRIC_DIMENSION_MIN = 2
_MAX_PROPOSALS = 3


class GateNotImplementedError(NotImplementedError):
    """G3-G5 are typed skeletons; their evaluators are not implemented."""


@dataclass(frozen=True)
class GateEvaluation:
    gate: str
    outcome: str
    reason_code: str
    details: dict[str, Any]


def _parse_body(artifact: Mapping[str, Any]) -> Mapping[str, Any]:
    body = artifact.get("body")
    if not isinstance(body, Mapping):
        raise StageArtifactInvalid("artifact body must be an object")
    digest = artifact.get("digest")
    if not isinstance(digest, str) or digest != digest_body(body):
        raise StageArtifactInvalid("artifact digest does not match its canonical body")
    return body


def parse_run_context(artifact: Mapping[str, Any]) -> RunContext:
    body = _parse_body(artifact)
    try:
        return RunContext.model_validate(body)
    except Exception as exc:
        raise StageArtifactInvalid("artifact body failed the RunContext contract") from exc


def parse_intel_brief(artifact: Mapping[str, Any]) -> IntelBrief:
    body = _parse_body(artifact)
    try:
        return IntelBrief.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid("artifact body failed the IntelBrief contract") from exc


def parse_hypothesis_batch(artifact: Mapping[str, Any]) -> HypothesisProposalBatch:
    body = _parse_body(artifact)
    try:
        return HypothesisProposalBatch.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid(
            "artifact body failed the HypothesisProposal contract"
        ) from exc


def _check_artifact_binding(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    artifact_type: str,
    stage: str,
) -> None:
    if artifact.get("artifact_type") != artifact_type:
        raise StageArtifactInvalid(f"gate requires a {artifact_type} artifact")
    if artifact.get("stage") != stage:
        raise StageArtifactInvalid(f"gate requires the {stage} stage")
    if artifact.get("customer_id") != run.get("customer_id"):
        raise StageArtifactInvalid("artifact customer does not match the run")
    if artifact.get("run_id") != run.get("id"):
        raise StageArtifactInvalid("artifact run id does not match the run")


def evaluate_g0(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    authoritative_outcome: str,
    authoritative_rule_version: str,
    authoritative_factors: tuple[str, ...],
) -> GateEvaluation:
    """Scope gate over the S0 RUN_CONTEXT artifact and server relevance."""
    if artifact.get("artifact_type") != GATE_ARTIFACT_TYPE["G0"]:
        raise StageArtifactInvalid("G0 requires a RUN_CONTEXT artifact")
    if artifact.get("stage") != "S0":
        raise StageArtifactInvalid("G0 requires the S0 stage")
    context = parse_run_context(artifact)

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

    if authoritative_outcome not in _RELEVANCE_TO_GATE:
        raise StageArtifactInvalid("authoritative relevance outcome is malformed")
    factor_codes = tuple(sorted(set(authoritative_factors)))
    if (
        context.relevance.outcome != authoritative_outcome
        or context.relevance.ruleVersion != authoritative_rule_version
        or context.relevance.factors != factor_codes
    ):
        raise StageArtifactInvalid(
            "RunContext relevance does not match the server evaluation"
        )
    outcome, reason_code = _RELEVANCE_TO_GATE[authoritative_outcome]
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "relevanceOutcome": authoritative_outcome,
        "ruleVersion": authoritative_rule_version,
        "factors": list(factor_codes),
    }
    return GateEvaluation(
        gate="G0", outcome=outcome, reason_code=reason_code, details=details
    )


def _integrity_defect(texts: Sequence[str]) -> bool:
    folded = " ".join(texts).casefold()
    return any(pattern in folded for pattern in _LOCAL_CLAIM_PATTERNS)


def _weakest_confidence_rank(admiralty: HuntAdmiralty) -> int:
    if (
        admiralty.sourceReliability is None
        or admiralty.informationCredibility is None
    ):
        return _CONFIDENCE_RANK["LOW"]
    weakest = weakest_admiralty(
        admiralty.sourceReliability, admiralty.informationCredibility
    )
    return _CONFIDENCE_RANK[weakest.confidence]


def _confidence_within_ceiling(
    confidence: str, ceiling: HuntAdmiralty | None
) -> bool:
    if ceiling is None:
        return True
    return _CONFIDENCE_RANK[confidence] <= _weakest_confidence_rank(ceiling)


def evaluate_g1(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    report_text: str,
    report_revision_id: uuid.UUID,
    report_digest: str,
    accepted_admiralty: HuntAdmiralty | None = None,
) -> GateEvaluation:
    """G1 Intel quality: verbatim quotes, provenance, alternatives, integrity."""
    _check_artifact_binding(
        run, artifact, artifact_type=GATE_ARTIFACT_TYPE["G1"], stage="S1"
    )
    brief = parse_intel_brief(artifact)
    if brief.customerId != run.get("customer_id") or brief.runId != run.get("id"):
        raise StageArtifactInvalid("IntelBrief tenant/run does not match the run")

    failures: list[str] = []
    quote_count = 0
    for source in brief.sources:
        if (
            source.reportRevisionId != report_revision_id
            or source.reportDigest != report_digest
        ):
            failures.append("UNCLEAR_PROVENANCE")
    if not brief.sources or not brief.judgments:
        failures.append("UNCLEAR_PROVENANCE")
    for judgment in brief.judgments:
        if not judgment.quotes:
            failures.append("UNCLEAR_PROVENANCE")
        for quote in judgment.quotes:
            quote_count += 1
            if not verify_quote(report_text, quote):
                failures.append("QUOTE_NOT_SUBSTRING")
        if not judgment.alternatives:
            failures.append("MISSING_ALTERNATIVE")
        if not judgment.whatWouldChangeIt.strip():
            failures.append("UNCLEAR_PROVENANCE")
    for technique in brief.techniques:
        if not technique.quotes:
            failures.append("UNCLEAR_PROVENANCE")
        for quote in technique.quotes:
            quote_count += 1
            if not verify_quote(report_text, quote):
                failures.append("QUOTE_NOT_SUBSTRING")
    for ioc in brief.iocs:
        if (
            not ioc.seedOnly
            or not ioc.value.strip()
            or not ioc.type.strip()
            or ioc.label not in ("CONFIRMED", "REPORTED", "INFERRED")
        ):
            failures.append("UNMARKED_IOC")
    texts: list[str] = [brief.intelQuestion, *brief.behaviors, *brief.observables, *brief.gaps]
    for judgment in brief.judgments:
        texts.append(judgment.text)
        texts.extend(judgment.alternatives)
        texts.append(judgment.whatWouldChangeIt)
    if _integrity_defect(texts):
        failures.append("INTEGRITY_DEFECT")
    if not _confidence_within_ceiling(
        brief.admiraltyProposal.confidence, accepted_admiralty
    ):
        failures.append("ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST")

    codes = tuple(dict.fromkeys(failures))
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "judgments": len(brief.judgments),
        "techniques": len(brief.techniques),
        "quotesVerified": quote_count,
        "failures": list(codes),
    }
    if codes:
        return GateEvaluation(
            gate="G1", outcome="FAIL", reason_code=codes[0], details=details
        )
    return GateEvaluation(
        gate="G1", outcome="PASS", reason_code="INTEL_QUALITY_OK", details=details
    )


def _admiralty_within_weakest(admiralty: HuntAdmiralty) -> bool:
    return _confidence_within_ceiling(admiralty.confidence, admiralty)


def _timestamp(value: object) -> str:
    return "".join(ch for ch in str(value) if ch.isalnum()).lower()


def _log_source_matches(report_platforms: Sequence[str], log_source: str) -> bool:
    wanted = _timestamp(log_source)
    if not wanted:
        return False
    for platform in report_platforms:
        normalized = _timestamp(platform)
        if normalized and (normalized == wanted or normalized in wanted):
            return True
    return False


def _proposal_failures(
    proposal: HypothesisProposal,
    *,
    report_text: str,
    report_revision_id: uuid.UUID,
    report_digest: str,
    report_platforms: Sequence[str],
    report_id: uuid.UUID | None = None,
    allowed_techniques: Sequence[str] | None = None,
) -> list[str]:
    failures: list[str] = []
    if (
        (report_id is not None and proposal.reportId != report_id)
        or proposal.reportRevisionId != report_revision_id
        or proposal.reportDigest != report_digest
    ):
        failures.append("REPORT_PIN_MISMATCH")
    if allowed_techniques is not None and proposal.techniqueId not in set(
        allowed_techniques
    ):
        failures.append("TECHNIQUE_NOT_IN_BRIEF")
    if not proposal.evidence:
        failures.append("UNVERIFIED_EVIDENCE")
    for evidence in proposal.evidence:
        if (
            evidence.verified is not True
            or evidence.reportRevisionId != report_revision_id
            or evidence.reportDigest != report_digest
            or not verify_quote(report_text, evidence.quote)
        ):
            failures.append("UNVERIFIED_EVIDENCE")
    dimensions = proposal.rubric.dimensions
    values = (
        dimensions.Specificity,
        dimensions.Testability,
        dimensions.Falsifiability,
        dimensions.Relevance,
        dimensions.PyramidLevel,
    )
    if any(value < _RUBRIC_DIMENSION_MIN for value in values):
        failures.append("RUBRIC_DIMENSION_ONE")
    if proposal.rubric.score < _RUBRIC_MIN:
        failures.append("RUBRIC_BELOW_THRESHOLD")
    if not [alt for alt in proposal.alternatives if alt.strip()]:
        failures.append("MISSING_ALTERNATIVE")
    if (
        not proposal.expectedBenign.strip()
        or not proposal.disproofCriterion.strip()
        or not proposal.expectedMalicious.strip()
    ):
        failures.append("MISSING_DISPROOF")
    if not _admiralty_within_weakest(proposal.admiraltyProposal):
        failures.append("ADMIRALTY_CONFIDENCE_EXCEEDS_WEAKEST")
    if report_platforms and not _log_source_matches(
        report_platforms, proposal.logSourceType
    ):
        failures.append("INVALID_LOG_SOURCE")
    return failures


def evaluate_g2(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    report_text: str,
    report_revision_id: uuid.UUID,
    report_digest: str,
    report_id: uuid.UUID | None = None,
    allowed_techniques: Sequence[str] | None = None,
    report_platforms: Sequence[str] = (),
    existing_keys: Sequence[tuple[str, str, str, str]] = (),
) -> GateEvaluation:
    """G2 Hypothesis quality over the S2 batch artifact."""
    _check_artifact_binding(
        run, artifact, artifact_type=GATE_ARTIFACT_TYPE["G2"], stage="S2"
    )
    batch = parse_hypothesis_batch(artifact)
    if batch.customerId != run.get("customer_id") or batch.runId != run.get("id"):
        raise StageArtifactInvalid("HypothesisProposal batch tenant/run mismatch")

    failures: list[str] = []
    if len(batch.proposals) > _MAX_PROPOSALS:
        failures.append("TOO_MANY_HYPOTHESES")
    if not batch.proposals:
        failures.append("EMPTY_HYPOTHESES")

    seen: set[tuple[str, str, str, str]] = {
        (str(key[0]), str(key[1]), str(key[2]), str(key[3])) for key in existing_keys
    }
    duplicates = 0
    for proposal in batch.proposals:
        for failure in _proposal_failures(
            proposal,
            report_text=report_text,
            report_revision_id=report_revision_id,
            report_digest=report_digest,
            report_platforms=report_platforms,
            report_id=report_id,
            allowed_techniques=allowed_techniques,
        ):
            failures.append(failure)
        key = (
            str(proposal.customerId),
            str(proposal.reportId),
            proposal.techniqueId,
            proposal.contentDigest,
        )
        if key in seen:
            duplicates += 1
            failures.append("DUPLICATE_HYPOTHESIS")
        seen.add(key)

    codes = tuple(dict.fromkeys(failures))
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "proposalCount": len(batch.proposals),
        "duplicates": duplicates,
        "failures": list(codes),
    }
    if codes:
        return GateEvaluation(
            gate="G2", outcome="FAIL", reason_code=codes[0], details=details
        )
    return GateEvaluation(
        gate="G2", outcome="PASS", reason_code="HYPOTHESIS_QUALITY_OK", details=details
    )


def evaluate_gate(
    gate: str,
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    authoritative_outcome: str | None = None,
    authoritative_rule_version: str | None = None,
    authoritative_factors: tuple[str, ...] | None = None,
    report_text: str | None = None,
    report_revision_id: uuid.UUID | None = None,
    report_digest: str | None = None,
    report_platforms: Sequence[str] = (),
    existing_keys: Sequence[tuple[str, str, str, str]] = (),
    report_id: uuid.UUID | None = None,
    allowed_techniques: Sequence[str] | None = None,
    accepted_admiralty: HuntAdmiralty | None = None,
) -> GateEvaluation:
    """Dispatch a quality gate; G0-G2 are implemented."""
    if gate == "G0":
        if (
            authoritative_outcome is None
            or authoritative_rule_version is None
            or authoritative_factors is None
        ):
            raise StageArtifactInvalid("G0 requires a server relevance evaluation")
        return evaluate_g0(
            run,
            artifact,
            authoritative_outcome=authoritative_outcome,
            authoritative_rule_version=authoritative_rule_version,
            authoritative_factors=authoritative_factors,
        )
    if gate in ("G1", "G2"):
        if report_text is None or report_revision_id is None or report_digest is None:
            raise StageArtifactInvalid(f"{gate} requires the pinned report text")
        if gate == "G1":
            return evaluate_g1(
                run,
                artifact,
                report_text=report_text,
                report_revision_id=report_revision_id,
                report_digest=report_digest,
                accepted_admiralty=accepted_admiralty,
            )
        return evaluate_g2(
            run,
            artifact,
            report_text=report_text,
            report_revision_id=report_revision_id,
            report_digest=report_digest,
            report_id=report_id,
            allowed_techniques=allowed_techniques,
            report_platforms=report_platforms,
            existing_keys=existing_keys,
        )
    if gate in GATE_OUTCOMES:
        raise GateNotImplementedError(f"{gate} evaluator lands with its stage ticket")
    raise GateNotImplementedError(f"unknown gate {gate!r}")


__all__ = [
    "GATE_ARTIFACT_TYPE",
    "GATE_OUTCOMES",
    "GateEvaluation",
    "GateNotImplementedError",
    "evaluate_g0",
    "evaluate_g1",
    "evaluate_g2",
    "evaluate_gate",
    "parse_hypothesis_batch",
    "parse_intel_brief",
    "parse_run_context",
]
