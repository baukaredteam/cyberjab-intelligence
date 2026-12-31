"""Quality gates: deterministic code over immutable artifacts pinned by
`artifact_id + digest`. G0 checks the S0 RunContext against the run and maps
the server-computed relevance outcome to PASS / NEEDS_CONTEXT / SKIP; client
relevance and digest claims are only checked for consistency, never trusted.
G1 verifies every IntelBrief quote against the pinned report text and refuses
integrity defects; G2 enforces the hypothesis rubric, alternatives, benign and
disproof, verified evidence, Admiralty ceiling, dedup and the three-proposal
limit. G3 checks HuntPlan feasibility against the pinned approved inventory;
G4 statically checks QueryDraft safety against the closed field schema; G5 is
a typed skeleton.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from pydantic import ValidationError as PydanticValidationError

from app.core.errors import ValidationError
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    BudgetSpec,
    HuntCardView,
    HuntCardViewV2,
    HuntOutcome,
    HuntPlan,
    HuntPlanV2,
    HuntReportDraft,
    HypothesisProposal,
    HypothesisProposalBatch,
    HypothesisProposalV2,
    IntelBrief,
    MemoryCandidateBatch,
    QueryDraftBatch,
    RunContext,
    Scope,
    StageArtifactInvalid,
    TriggerRef,
    assert_safe_value,
    digest_body,
)
from app.modules.harness.hypothesis_evaluation import (
    assess_coverage,
    assess_proposal,
    plan_v2_requirements,
)
from app.modules.harness.hypothesis_ledger import LedgerRow
from app.modules.harness.stages.outcome import recompute_outcome_validation
from app.modules.harness.stages.planner import (
    component_available,
    inventory_retention_days,
)
from app.modules.harness.stages.query import query_digest
from app.modules.hunting.aql_static_check import ClosedFieldSchema, static_check_aql
from app.modules.hunting.contracts import HuntAdmiralty
from app.modules.hunting.evidence_verifier import verify_quote
from app.modules.hunting.hypothesis_assessment import (
    ATTACK_CATALOG_VERSION,
    NOVELTY_RULE_VERSION,
    QUALITY_RULE_VERSION,
    SCORE_RULE_VERSION,
    TELEMETRY_CATALOG_VERSION,
)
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
    """Typed gate whose evaluator is not implemented."""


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


def parse_hunt_plan_v2(artifact: Mapping[str, Any]) -> HuntPlanV2:
    """Parse an S3 artifact strictly as a v2 HuntPlan."""
    body = _parse_body(artifact)
    try:
        return HuntPlanV2.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid("artifact body failed the HuntPlanV2 contract") from exc


def _parse_hunt_plan_union(artifact: Mapping[str, Any]) -> HuntPlan | HuntPlanV2:
    """Parse an S3 artifact by body.schemaVersion (v1 -> HuntPlan, v2 -> HuntPlanV2)."""
    body = _parse_body(artifact)
    version = body.get("schemaVersion", 1)
    if isinstance(version, bool) or version not in (1, 2):
        raise StageArtifactInvalid("artifact body has an unsupported HuntPlan schemaVersion")
    if version == 2:
        return parse_hunt_plan_v2(artifact)
    try:
        return HuntPlan.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid("artifact body failed the HuntPlan contract") from exc


def parse_hunt_plan(artifact: Mapping[str, Any]) -> HuntPlan:
    """Typed adapter for frozen v1 callers (human_gates, copilot).

    Runtime value is the union: v2 callers use _parse_hunt_plan_union or
    parse_hunt_plan_v2; widening this annotation would break frozen callers.
    """
    return cast(HuntPlan, _parse_hunt_plan_union(artifact))


def parse_query_draft_batch(artifact: Mapping[str, Any]) -> QueryDraftBatch:
    body = _parse_body(artifact)
    try:
        return QueryDraftBatch.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid(
            "artifact body failed the QueryDraft contract"
        ) from exc


def _card_view_v2_from_body(body: Mapping[str, Any]) -> HuntCardViewV2:
    try:
        return HuntCardViewV2.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid(
            "artifact body failed the HuntCardViewV2 contract"
        ) from exc


def parse_card_view_v2(artifact: Mapping[str, Any]) -> HuntCardViewV2:
    """Parse an S4_VIEW artifact strictly as a v2 card view."""
    return _card_view_v2_from_body(_parse_body(artifact))


def parse_card_view(artifact: Mapping[str, Any]) -> HuntCardView | HuntCardViewV2:
    """Parse an S4_VIEW artifact by body.schemaVersion (v1 -> v1, v2 -> v2)."""
    body = _parse_body(artifact)
    version = body.get("schemaVersion", 1)
    if isinstance(version, bool) or version not in (1, 2):
        raise StageArtifactInvalid("artifact body has an unsupported HuntCardView schemaVersion")
    if version == 2:
        return _card_view_v2_from_body(body)
    try:
        return HuntCardView.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid(
            "artifact body failed the HuntCardView contract"
        ) from exc


def parse_hunt_outcome(artifact: Mapping[str, Any]) -> HuntOutcome:
    body = _parse_body(artifact)
    try:
        return HuntOutcome.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid(
            "artifact body failed the HuntOutcome contract"
        ) from exc


def parse_hunt_report_draft(artifact: Mapping[str, Any]) -> HuntReportDraft:
    body = _parse_body(artifact)
    try:
        return HuntReportDraft.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid(
            "artifact body failed the HuntReportDraft contract"
        ) from exc


def parse_memory_candidate_batch(artifact: Mapping[str, Any]) -> MemoryCandidateBatch:
    body = _parse_body(artifact)
    try:
        return MemoryCandidateBatch.model_validate(body)
    except PydanticValidationError as exc:
        raise StageArtifactInvalid(
            "artifact body failed the MemoryCandidate contract"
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


def evaluate_g2_v2(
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
    context: RunContext | None = None,
    inventory_content: Mapping[str, Any] | None = None,
    ledger_rows: Sequence[LedgerRow] = (),
    now: datetime | None = None,
    model_score_audit: int | None = None,
) -> GateEvaluation:
    """G2 over a v2 batch: v1 invariants plus code-recomputed assessment."""
    _check_artifact_binding(
        run, artifact, artifact_type=GATE_ARTIFACT_TYPE["G2"], stage="S2"
    )
    batch = parse_hypothesis_batch(artifact)
    if batch.customerId != run.get("customer_id") or batch.runId != run.get("id"):
        raise StageArtifactInvalid("HypothesisProposal batch tenant/run mismatch")

    failures: list[str] = []
    if batch.schemaVersion != 2:
        failures.append("ASSESSMENT_MISMATCH")
    if len(batch.proposals) > _MAX_PROPOSALS:
        failures.append("TOO_MANY_HYPOTHESES")
    if not batch.proposals:
        failures.append("EMPTY_HYPOTHESES")
    inputs_valid = (
        context is not None
        and isinstance(inventory_content, Mapping)
        and now is not None
    )
    if not inputs_valid:
        failures.append("ASSESSMENT_MISMATCH")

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
        if (
            not inputs_valid
            or context is None
            or not isinstance(inventory_content, Mapping)
            or now is None
            or not isinstance(proposal, HypothesisProposalV2)
        ):
            failures.append("ASSESSMENT_MISMATCH")
            continue
        stored = proposal.assessment
        if (
            stored.attackCatalogVersion != ATTACK_CATALOG_VERSION
            or stored.telemetryCatalogVersion != TELEMETRY_CATALOG_VERSION
        ):
            failures.append("ASSESSMENT_MISMATCH")
        try:
            recomputed = assess_proposal(
                proposal.model_dump(mode="json"),
                report_text=report_text,
                report_revision_id=report_revision_id,
                report_digest=report_digest,
                allowed_techniques=allowed_techniques or (),
                profile_revision_id=context.profileRevisionId,
                profile_digest=context.profileDigest,
                inventory_content=inventory_content,
                inventory_revision_id=context.inventoryRevisionId,
                inventory_digest=context.inventoryDigest,
                ledger_rows=tuple(
                    row if isinstance(row, Mapping) else asdict(row)
                    for row in ledger_rows
                ),
                now=now,
                model_score_audit=model_score_audit,
            )
        except Exception:
            failures.append("ASSESSMENT_MISMATCH")
            continue
        if stored != recomputed:
            failures.append("ASSESSMENT_MISMATCH")
        for quality_failure in recomputed.quality.failures:
            failures.append(quality_failure.code)

    codes = _unique_codes(failures)
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "proposalCount": len(batch.proposals),
        "duplicates": duplicates,
        "failures": list(codes),
        "schemaVersion": 2,
        "assessmentRuleVersions": {
            "attackCatalogVersion": ATTACK_CATALOG_VERSION,
            "telemetryCatalogVersion": TELEMETRY_CATALOG_VERSION,
            "qualityRuleVersion": QUALITY_RULE_VERSION,
            "scoreRuleVersion": SCORE_RULE_VERSION,
            "noveltyRuleVersion": NOVELTY_RULE_VERSION,
        },
    }
    if codes:
        return GateEvaluation(
            gate="G2", outcome="FAIL", reason_code=codes[0], details=details
        )
    return GateEvaluation(
        gate="G2", outcome="PASS", reason_code="HYPOTHESIS_QUALITY_OK", details=details
    )


def _unique_codes(codes: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(codes))


def _g3_base_failures(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    plan: HuntPlan | HuntPlanV2,
    *,
    inventory_content: Mapping[str, Any],
    inventory_revision_id: uuid.UUID,
    customer_scope: Scope,
) -> tuple[list[str], int]:
    if plan.customerId != run.get("customer_id") or plan.runId != run.get("id"):
        raise StageArtifactInvalid("HuntPlan tenant/run does not match the run")
    failures: list[str] = []
    retention_days = inventory_retention_days(inventory_content)
    if plan.inventoryRevisionId != inventory_revision_id:
        failures.append("INVENTORY_PIN_MISMATCH")
    window = plan.window
    if (
        window.start >= window.end
        or window.start < window.retentionBound
        or window.retentionBound < window.end - timedelta(days=retention_days)
        or (window.end - window.start) > timedelta(days=retention_days)
    ):
        failures.append("WINDOW_EXCEEDS_RETENTION")
    if (
        not set(plan.scope.assets) <= set(customer_scope.assets)
        or not set(plan.scope.segments) <= set(customer_scope.segments)
        or not set(plan.scope.exclusions) <= set(customer_scope.exclusions)
    ):
        failures.append("SCOPE_OUTSIDE_CUSTOMER")
    if not plan.stories:
        failures.append("MISSING_STORIES")
    for story in plan.stories:
        if not story.expectedBenign.strip():
            failures.append("MISSING_EXPECTED_BENIGN")
        if not story.expectedMalicious.strip():
            failures.append("MISSING_EXPECTED_MALICIOUS")
    return failures, retention_days


def _evaluate_g3_v2(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    plan: HuntPlanV2,
    *,
    failures: list[str],
    retention_days: int,
    inventory_content: Mapping[str, Any],
    proposal_batch: HypothesisProposalBatch | None,
) -> GateEvaluation:
    """v2 G3: recompute coverage and plan fields from the pinned inventory."""
    proposals: list[HypothesisProposalV2] = []
    recomputed_coverages: list[Any] = []
    if (
        proposal_batch is None
        or proposal_batch.schemaVersion != 2
        or proposal_batch.customerId != run.get("customer_id")
        or proposal_batch.runId != run.get("id")
        or proposal_batch.customerId != plan.customerId
        or proposal_batch.runId != plan.runId
    ):
        failures.append("COVERAGE_MISMATCH")
    else:
        for proposal in proposal_batch.proposals:
            if not isinstance(proposal, HypothesisProposalV2):
                failures.append("COVERAGE_MISMATCH")
                continue
            stored = proposal.assessment.coverage
            if stored.inventoryRevisionId != plan.inventoryRevisionId:
                failures.append("COVERAGE_MISMATCH")
            try:
                recomputed = assess_coverage(
                    proposal.assessment.dataRequired,
                    inventory_content,
                    inventory_revision_id=plan.inventoryRevisionId,
                    inventory_digest=stored.inventoryDigest,
                )
            except Exception:
                failures.append("COVERAGE_MISMATCH")
                continue
            if (
                stored.status != recomputed.status
                or stored.requirements != recomputed.requirements
                or stored.requiredFieldCount != recomputed.requiredFieldCount
                or stored.matchedFieldCount != recomputed.matchedFieldCount
                or stored.gapCodes != recomputed.gapCodes
            ):
                failures.append("COVERAGE_MISMATCH")
            proposals.append(proposal)
            recomputed_coverages.append(recomputed)

    if (
        proposal_batch is not None
        and len(recomputed_coverages) == len(proposal_batch.proposals)
    ):
        recomputed_assessments = tuple(
            proposal.assessment.model_copy(update={"coverage": coverage})
            for proposal, coverage in zip(proposals, recomputed_coverages, strict=True)
        )
        expected = plan_v2_requirements(
            proposals, recomputed_assessments, inventory_content
        )
    else:
        expected = plan_v2_requirements((), (), inventory_content)

    stories_complete = bool(plan.stories) and all(
        story.expectedMalicious.strip() and story.expectedBenign.strip()
        for story in plan.stories
    )
    expected_feasibility = expected.feasibility if stories_complete else "NO-GO"
    expected_conditions = expected.conditions if stories_complete else ()
    if (
        plan.requirements != expected.requirements
        or plan.telemetryGaps != expected.telemetryGaps
        or (stories_complete and plan.feasibility != expected_feasibility)
        or (stories_complete and plan.conditions != expected_conditions)
    ):
        failures.append("COVERAGE_MISMATCH")

    codes = _unique_codes(failures)
    visibility_gap = False
    typed_outcome: str | None = None
    if codes:
        outcome, reason_code = "NO_GO", codes[0]
        visibility_gap = True
        typed_outcome = "VISIBILITY_GAP"
    elif expected_feasibility == "NO-GO":
        outcome, reason_code = "NO_GO", "TELEMETRY_GAP"
        visibility_gap = True
        typed_outcome = "VISIBILITY_GAP"
    elif expected_feasibility == "CONDITIONAL":
        outcome, reason_code = "CONDITIONAL", "TELEMETRY_GAP"
    else:
        outcome, reason_code = "GO", "FEASIBILITY_OK"
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "feasibility": expected_feasibility,
        "telemetryGaps": list(expected.telemetryGaps),
        "conditions": list(expected_conditions),
        "retentionDays": retention_days,
        "visibilityGap": visibility_gap,
        "typedOutcome": typed_outcome,
        "failures": list(codes),
        "schemaVersion": plan.schemaVersion,
        "coverageStatuses": [
            proposal.assessment.coverage.status for proposal in proposals
        ],
    }
    return GateEvaluation(
        gate="G3", outcome=outcome, reason_code=reason_code, details=details
    )


def evaluate_g3(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    inventory_content: Mapping[str, Any],
    inventory_revision_id: uuid.UUID,
    customer_scope: Scope,
    proposal_batch: HypothesisProposalBatch | None = None,
) -> GateEvaluation:
    """G3 Feasibility over the S3 HuntPlan and the pinned approved inventory."""
    _check_artifact_binding(
        run, artifact, artifact_type=GATE_ARTIFACT_TYPE["G3"], stage="S3"
    )
    plan = _parse_hunt_plan_union(artifact)
    failures, retention_days = _g3_base_failures(
        run,
        artifact,
        plan,
        inventory_content=inventory_content,
        inventory_revision_id=inventory_revision_id,
        customer_scope=customer_scope,
    )
    if isinstance(plan, HuntPlanV2):
        return _evaluate_g3_v2(
            run,
            artifact,
            plan,
            failures=failures,
            retention_days=retention_days,
            inventory_content=inventory_content,
            proposal_batch=proposal_batch,
        )

    expected_gaps: list[str] = []
    available_count = 0
    for requirement in plan.requirements:
        available, source = component_available(
            inventory_content, requirement.dataComponent
        )
        if not available:
            expected_gaps.append(requirement.dataComponent)
        else:
            available_count += 1
        if requirement.available != available or requirement.source != source[:200]:
            failures.append("FEASIBILITY_MISMATCH")
    expected_gaps_tuple = tuple(sorted(expected_gaps))
    if tuple(sorted(plan.telemetryGaps)) != expected_gaps_tuple:
        failures.append("TELEMETRY_GAP")
    stories_complete = bool(plan.stories) and all(
        story.expectedMalicious.strip() and story.expectedBenign.strip()
        for story in plan.stories
    )
    if not plan.requirements or available_count == 0 or not stories_complete:
        expected_feasibility = "NO-GO"
    elif expected_gaps_tuple:
        expected_feasibility = "CONDITIONAL"
    else:
        expected_feasibility = "GO"
    if plan.feasibility != expected_feasibility:
        failures.append("FEASIBILITY_MISMATCH")
    if expected_feasibility == "CONDITIONAL":
        expected_conditions = tuple(
            sorted(
                {
                    f"PROVIDE_TELEMETRY:{gap}"[:200]
                    for gap in expected_gaps_tuple
                }
            )
        )
        if tuple(sorted(set(plan.conditions))) != expected_conditions:
            failures.append("CONDITIONS_MISMATCH")

    codes = _unique_codes(failures)
    visibility_gap = False
    typed_outcome: str | None = None
    if codes:
        outcome, reason_code = "NO_GO", codes[0]
        visibility_gap = True
        typed_outcome = "VISIBILITY_GAP"
    elif expected_feasibility == "NO-GO":
        outcome, reason_code = "NO_GO", "TELEMETRY_GAP"
        visibility_gap = True
        typed_outcome = "VISIBILITY_GAP"
    elif expected_feasibility == "CONDITIONAL":
        outcome, reason_code = "CONDITIONAL", "TELEMETRY_GAP"
    else:
        outcome, reason_code = "GO", "FEASIBILITY_OK"
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "feasibility": expected_feasibility,
        "telemetryGaps": list(expected_gaps_tuple),
        "conditions": list(plan.conditions),
        "retentionDays": retention_days,
        "visibilityGap": visibility_gap,
        "typedOutcome": typed_outcome,
        "failures": list(codes),
    }
    return GateEvaluation(
        gate="G3", outcome=outcome, reason_code=reason_code, details=details
    )


def evaluate_g4(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    field_schema: ClosedFieldSchema | None,
    inventory_revision_id: uuid.UUID,
    expected_story_ids: Sequence[str] | None = None,
    field_schemas_by_story: Mapping[str, ClosedFieldSchema | None] | None = None,
) -> GateEvaluation:
    """G4 Query safety over QueryDraft[] against the pinned closed schema."""
    _check_artifact_binding(
        run, artifact, artifact_type=GATE_ARTIFACT_TYPE["G4"], stage="S4"
    )
    batch = parse_query_draft_batch(artifact)
    if batch.customerId != run.get("customer_id") or batch.runId != run.get("id"):
        raise StageArtifactInvalid("QueryDraft batch tenant/run does not match the run")

    expected_ids = (
        frozenset(expected_story_ids) if expected_story_ids is not None else None
    )
    failures: list[str] = []
    failed_story_ids: list[str] = []
    seen_story_ids: set[str] = set()
    if not batch.drafts:
        failures.append("NO_QUERY_DRAFT")
    for draft in batch.drafts:
        story_schema = (
            field_schema
            if field_schemas_by_story is None
            else field_schemas_by_story.get(draft.storyId)
        )
        schema_names = (
            frozenset(story_schema.names) if story_schema is not None else frozenset()
        )
        draft_failures: list[str] = []
        if draft.inventoryRevisionId != inventory_revision_id:
            draft_failures.append("INVENTORY_PIN_MISMATCH")
        if draft.queryDigest != query_digest(draft.query):
            draft_failures.append("QUERY_DIGEST_MISMATCH")
        if expected_ids is not None:
            if draft.storyId not in expected_ids:
                draft_failures.append("UNKNOWN_STORY")
            if draft.storyId in seen_story_ids:
                draft_failures.append("DUPLICATE_STORY")
        seen_story_ids.add(draft.storyId)
        query_fields: tuple[str, ...] = ()
        if story_schema is None:
            draft_failures.append("STATIC_CHECK_FAILED")
        else:
            check = static_check_aql(draft.query, story_schema)
            query_fields = check.fields
            if check.status != "PASS":
                draft_failures.append("STATIC_CHECK_FAILED")
            if check.unknownFields:
                draft_failures.append("UNKNOWN_FIELD")
            if draft.staticCheck != check.status:
                draft_failures.append("STATIC_CHECK_MISMATCH")
            if draft.staticCheck != "PASS":
                draft_failures.append("STATIC_CHECK_FAILED")
        mapped = {row.qradarField for row in draft.mapping}
        if any(row.qradarField not in schema_names for row in draft.mapping):
            draft_failures.append("MAPPING_PROVENANCE_MISSING")
        if any(field not in mapped for field in query_fields):
            draft_failures.append("MAPPING_PROVENANCE_MISSING")
        if query_fields and not draft.mapping:
            draft_failures.append("MAPPING_PROVENANCE_MISSING")
        codes_for_draft = _unique_codes(draft_failures)
        if codes_for_draft:
            failures.extend(codes_for_draft)
            failed_story_ids.append(draft.storyId)
    if expected_ids is not None:
        missing_story_ids = sorted(expected_ids - seen_story_ids)
        if missing_story_ids:
            failures.append("MISSING_STORY_DRAFT")
    else:
        missing_story_ids = []

    codes = _unique_codes(failures)
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "draftCount": len(batch.drafts),
        "failedStoryIds": failed_story_ids,
        "missingStoryIds": missing_story_ids,
        "failures": list(codes),
    }
    if codes:
        return GateEvaluation(
            gate="G4", outcome="FAIL", reason_code=codes[0], details=details
        )
    return GateEvaluation(
        gate="G4", outcome="PASS", reason_code="QUERY_SAFETY_OK", details=details
    )


def evaluate_g5(
    run: Mapping[str, Any],
    artifact: Mapping[str, Any],
    *,
    plan: HuntPlan | HuntPlanV2,
    query_batch: QueryDraftBatch,
    accepted_card_digests: Sequence[str],
) -> GateEvaluation:
    _check_artifact_binding(
        run, artifact, artifact_type=GATE_ARTIFACT_TYPE["G5"], stage="S6"
    )
    outcome = parse_hunt_outcome(artifact)
    if outcome.customerId != run.get("customer_id") or outcome.runId != run.get("id"):
        raise StageArtifactInvalid("HuntOutcome tenant/run does not match the run")
    if plan.customerId != outcome.customerId or plan.runId != outcome.runId:
        raise StageArtifactInvalid("pinned plan does not belong to the outcome")
    if query_batch.customerId != outcome.customerId or query_batch.runId != outcome.runId:
        raise StageArtifactInvalid("pinned query batch does not belong to the outcome")
    if outcome.hypothesisRef != plan.hypothesisRef:
        raise StageArtifactInvalid("HuntOutcome hypothesisRef does not match the pinned plan")
    if outcome.cardDigest not in set(accepted_card_digests):
        raise StageArtifactInvalid("HuntOutcome cardDigest is not an accepted harness card")
    try:
        computed = recompute_outcome_validation(
            outcome, plan=cast(HuntPlan, plan), query_batch=query_batch
        )
    except ValidationError as exc:
        raise StageArtifactInvalid(
            "HuntOutcome does not validate against the pinned plan"
        ) from exc
    if (
        outcome.verdict != computed.verdict
        or outcome.escalate != computed.escalate
        or outcome.validation != computed.validation
    ):
        raise StageArtifactInvalid(
            "HuntOutcome verdict does not match the coverage rule"
        )
    if outcome.escalate and (
        not outcome.typedOutcomes
        or outcome.typedOutcomes[0] != "SUSPICIOUS_SECURITY_EVENT"
    ):
        raise StageArtifactInvalid(
            "escalating HuntOutcome must list SUSPICIOUS_SECURITY_EVENT first"
        )
    details: dict[str, Any] = {
        "artifactId": str(artifact.get("id")),
        "artifactDigest": str(artifact.get("digest")),
        "verdict": outcome.verdict,
        "escalate": outcome.escalate,
        "typedOutcomes": list(outcome.typedOutcomes),
        "coverageConfirmed": outcome.coverageConfirmed,
        "allStoriesExecuted": outcome.validation.allStoriesExecuted,
        "plannedWindowCovered": outcome.validation.plannedWindowCovered,
        "dispositionCounts": outcome.validation.dispositionCounts.model_dump(mode="json"),
        "reasonCodes": list(outcome.validation.reasonCodes),
    }
    assert_safe_value(details)
    return GateEvaluation(
        gate="G5",
        outcome=computed.g5_outcome,
        reason_code=computed.reason_code,
        details=details,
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
    inventory_content: Mapping[str, Any] | None = None,
    inventory_revision_id: uuid.UUID | None = None,
    customer_scope: Scope | None = None,
    field_schema: ClosedFieldSchema | None = None,
    field_schemas_by_story: Mapping[str, ClosedFieldSchema | None] | None = None,
    expected_story_ids: Sequence[str] | None = None,
    plan: HuntPlan | HuntPlanV2 | None = None,
    query_batch: QueryDraftBatch | None = None,
    accepted_card_digests: Sequence[str] | None = None,
    context: RunContext | None = None,
    ledger_rows: Sequence[LedgerRow] = (),
    now: datetime | None = None,
    model_score_audit: int | None = None,
    proposal_batch: HypothesisProposalBatch | None = None,
) -> GateEvaluation:
    """Dispatch a quality gate; G0-G5 are implemented."""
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
        if parse_hypothesis_batch(artifact).schemaVersion == 2:
            return evaluate_g2_v2(
                run,
                artifact,
                report_text=report_text,
                report_revision_id=report_revision_id,
                report_digest=report_digest,
                report_id=report_id,
                allowed_techniques=allowed_techniques,
                report_platforms=report_platforms,
                existing_keys=existing_keys,
                context=context,
                inventory_content=inventory_content,
                ledger_rows=ledger_rows,
                now=now,
                model_score_audit=model_score_audit,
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
    if gate == "G3":
        if (
            inventory_content is None
            or inventory_revision_id is None
            or customer_scope is None
        ):
            raise StageArtifactInvalid(
                "G3 requires the pinned inventory and the customer scope"
            )
        return evaluate_g3(
            run,
            artifact,
            inventory_content=inventory_content,
            inventory_revision_id=inventory_revision_id,
            customer_scope=customer_scope,
            proposal_batch=proposal_batch,
        )
    if gate == "G4":
        if inventory_revision_id is None:
            raise StageArtifactInvalid("G4 requires the pinned inventory revision")
        return evaluate_g4(
            run,
            artifact,
            field_schema=field_schema,
            inventory_revision_id=inventory_revision_id,
            expected_story_ids=expected_story_ids,
            field_schemas_by_story=field_schemas_by_story,
        )
    if gate == "G5":
        if plan is None or query_batch is None or accepted_card_digests is None:
            raise StageArtifactInvalid(
                "G5 requires the pinned plan, query batch and accepted card digest"
            )
        return evaluate_g5(
            run,
            artifact,
            plan=plan,
            query_batch=query_batch,
            accepted_card_digests=accepted_card_digests,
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
    "evaluate_g2_v2",
    "evaluate_g3",
    "evaluate_g4",
    "evaluate_g5",
    "evaluate_gate",
    "parse_card_view",
    "parse_card_view_v2",
    "parse_hunt_outcome",
    "parse_hunt_plan",
    "parse_hunt_plan_v2",
    "parse_hunt_report_draft",
    "parse_hypothesis_batch",
    "parse_intel_brief",
    "parse_memory_candidate_batch",
    "parse_query_draft_batch",
    "parse_run_context",
]
