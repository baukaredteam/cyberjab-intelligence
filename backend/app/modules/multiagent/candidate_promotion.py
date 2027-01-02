"""M15-06 deterministic promotion of LLM candidates into frozen v2 proposals.

A model answer (``LlmCandidateDraft``) is *text plus selectors only*. This
module is the code-only checkpoint that turns a candidate into an ordinary
``HypothesisProposalV2`` (OQ-11, ``M15-multiagent-grill-spec.md`` §7.1):

* ``quoteSpans`` are checked as exact substrings of the pinned report and the
  ``evidence`` carried into v2 is rebuilt by ``extract_verified_evidence`` —
  the model never writes a quote;
* ``techniqueId`` is checked against the pinned ``ATTACK_CATALOG`` and the
  brief's allowed techniques; the telemetry hints are checked against the
  pinned catalog/inventory;
* the LLM text fills only ``statement``, ``assessment.why``,
  ``assessment.legitimateContrast``, ``assessment.able.behavior``,
  ``assessment.able.evidenceToLookFor`` and ``assessment.discriminators[].statement``
  (plus the validated ``discriminator.code``); everything that is evidence,
  coverage, novelty, score, quality, provenance or a digest is computed here;
* a candidate whose code-computed ``quality`` is not ``PASS`` is ``FAIL`` with
  closed ``reason_codes`` and never reaches the H1 queue.

``score`` is a *workflow priority* used later by consolidation (dedup/rank); it
is never a PASS/FAIL verdict. The module is pure: it parses strings, imports the
frozen M14 core as-is and opens no connection.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

from app.modules.harness.contracts import (
    HypothesisProposalBatch,
    HypothesisProposalV2,
    HypothesisRubric,
    RubricDimensions,
    RunContext,
    digest_body,
    seal_hypothesis_proposal_v2,
)
from app.modules.harness.hypothesis_evaluation import (
    assess_proposal,
    extract_evidence_atoms,
)
from app.modules.harness.stages.common import report_log_source
from app.modules.hunting.attack_catalog import ATTACK_CATALOG
from app.modules.hunting.attack_telemetry import (
    ATTACK_TELEMETRY,
    lookup_telemetry,
    normalize_source_token,
)
from app.modules.hunting.contracts import HuntAdmiralty
from app.modules.hunting.evidence_verifier import (
    extract_verified_evidence,
    verify_quote,
)
from app.modules.hunting.hunt_card_generator import HuntReportRevision
from app.modules.hunting.hypothesis_assessment import (
    AbleBlock,
    DataRequirement,
    Discriminator,
    EvidenceAtom,
    GroundedText,
    HypothesisAssessment,
)
from app.modules.multiagent.contracts import (
    SCHEMA_REFUSED,
    LlmCandidateDraft,
    LlmSchemaRefused,
    parse_llm_candidate,
)

PromotionStatus = Literal["PENDING", "PASS", "FAIL", "PROMOTED", "REJECTED"]

# Closed reason codes. The pre-checks below emit the first group; the rest are
# the frozen ``assess_quality`` failure codes passed through unchanged, so a
# FAIL always names *why* it failed without inventing a new vocabulary.
SCHEMA_REFUSED_CODE: Final = SCHEMA_REFUSED
QUOTE_NOT_VERIFIED: Final = "QUOTE_NOT_VERIFIED"
TECHNIQUE_UNKNOWN: Final = "TECHNIQUE_UNKNOWN"
TECHNIQUE_NOT_IN_BRIEF: Final = "TECHNIQUE_NOT_IN_BRIEF"
CANDIDATE_HINT_UNKNOWN: Final = "CANDIDATE_HINT_UNKNOWN"
UNGROUNDED_ABLE: Final = "UNGROUNDED_ABLE"
DISCRIMINATOR_UNGROUNDED: Final = "DISCRIMINATOR_UNGROUNDED"

REASON_CODES: Final[frozenset[str]] = frozenset(
    {
        SCHEMA_REFUSED_CODE,
        QUOTE_NOT_VERIFIED,
        TECHNIQUE_UNKNOWN,
        TECHNIQUE_NOT_IN_BRIEF,
        CANDIDATE_HINT_UNKNOWN,
        UNGROUNDED_ABLE,
        DISCRIMINATOR_UNGROUNDED,
        "UNSAFE_TEXT",
        "WEAK_WHY",
        "MISSING_LEGITIMATE_CONTRAST",
        "INSUFFICIENT_ATOMS",
        "LENGTH_BOUND",
        "ATOM_NOT_IN_QUOTE",
        "MISSING_DISCRIMINATOR",
        "WEAK_DISCRIMINATOR",
        "UNVERIFIED_EVIDENCE",
        "REPORT_PIN_MISMATCH",
        "RELATED_TECHNIQUE_UNGROUNDED",
        "ATTACK_ID_UNKNOWN",
        "ATTACK_ID_INACTIVE",
        "QUALITY_FAILED",
    }
)

# A deterministic namespace for the promoted S2 artifact address; the id is a
# pure function of ``(customerId, candidateRunId)`` so "one candidate_run ->
# at most one promoted batch" is checkable without a database.
PROMOTION_NAMESPACE: Final[uuid.UUID] = uuid.UUID(
    "6f1c6f3a-9d5a-4f6b-9f0e-2a2a0f7b1c06"
)

_ACTOR_TEMPLATE: Final = "Reported process or service lineage from the pinned report"
_LOCATION_TEMPLATE: Final = "Pinned tenant telemetry sources"


def _default_admiralty() -> HuntAdmiralty:
    return HuntAdmiralty(
        sourceReliability=None, informationCredibility=None, confidence="LOW"
    )


def _workflow_rubric() -> HypothesisRubric:
    dimensions = RubricDimensions(
        Specificity=2,
        Testability=3,
        Falsifiability=3,
        Relevance=2,
        PyramidLevel=2,
    )
    return HypothesisRubric(
        score=sum(
            (
                dimensions.Specificity,
                dimensions.Testability,
                dimensions.Falsifiability,
                dimensions.Relevance,
                dimensions.PyramidLevel,
            )
        ),
        dimensions=dimensions,
        reasons=("Deterministic workflow rubric; not a probability.",),
    )


class CandidateValidationOut(BaseModel):
    """The code verdict of one candidate; ``extra="forbid"`` and frozen."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: PromotionStatus
    reasonCodes: tuple[str, ...]
    assessmentDigest: str | None = None
    promotedArtifactId: uuid.UUID | None = None
    promotedProposalDigest: str | None = None


@dataclass(frozen=True)
class PromotionContext:
    """Everything pinned for one candidate run: report, brief, inventory, ledger."""

    run_context: RunContext
    candidate_run_id: uuid.UUID
    report: HuntReportRevision
    allowed_techniques: tuple[str, ...]
    inventory_content: Mapping[str, Any]
    now: datetime
    ledger_rows: tuple[Mapping[str, Any], ...] = ()
    admiralty_proposal: HuntAdmiralty | None = None

    @property
    def customer_id(self) -> uuid.UUID:
        return self.run_context.customerId

    @property
    def run_id(self) -> uuid.UUID:
        return self.run_context.runId


@dataclass(frozen=True)
class PromotionResult:
    """One candidate run's single promoted batch and its per-candidate verdicts."""

    batch: HypothesisProposalBatch
    outcomes: tuple[CandidateValidationOut, ...]
    artifact_id: uuid.UUID

    @property
    def promoted(self) -> tuple[CandidateValidationOut, ...]:
        return tuple(item for item in self.outcomes if item.status == "PROMOTED")


class DuplicatePromotion(ValueError):
    """A second promoted batch was attempted for one ``(customer, run)``."""


class PromotionRegistry:
    """In-memory guard: at most one promoted batch per ``(customer_id, run)``."""

    def __init__(self) -> None:
        self._keys: set[tuple[uuid.UUID, uuid.UUID]] = set()

    def record(self, context: PromotionContext, artifact_id: uuid.UUID) -> None:
        key = (context.customer_id, context.candidate_run_id)
        if key in self._keys:
            raise DuplicatePromotion(
                "a candidate run may promote at most one batch"
            )
        self._keys.add(key)
        del artifact_id


def promotion_artifact_id(context: PromotionContext) -> uuid.UUID:
    return uuid.uuid5(
        PROMOTION_NAMESPACE, f"{context.customer_id}:{context.candidate_run_id}"
    )


def _unique_codes(codes: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(codes))


def _fail(*codes: str) -> CandidateValidationOut:
    return CandidateValidationOut(
        status="FAIL",
        reasonCodes=_unique_codes(code for code in codes if code),
    )


def _parse(candidate: LlmCandidateDraft | Mapping[str, Any]) -> LlmCandidateDraft:
    if isinstance(candidate, LlmCandidateDraft):
        return candidate
    return parse_llm_candidate(candidate)


def _technique_reason(candidate: LlmCandidateDraft, context: PromotionContext) -> str:
    entry = ATTACK_CATALOG.lookup(candidate.techniqueId)
    if entry is None or entry.revoked or entry.deprecated:
        return TECHNIQUE_UNKNOWN
    if candidate.techniqueId not in set(context.allowed_techniques):
        return TECHNIQUE_NOT_IN_BRIEF
    return ""


def _verified_evidence(
    candidate: LlmCandidateDraft, context: PromotionContext
) -> tuple[Any, ...]:
    for span in candidate.quoteSpans:
        if not verify_quote(context.report.body, span):
            return ()
    return extract_verified_evidence(
        context.report.body,
        report_revision_id=context.report.report_revision_id,
        report_digest=context.report.report_digest,
        technique_id=candidate.techniqueId,
        anchors=candidate.quoteSpans,
        limit=3,
    )


def _known_source_tokens(context: PromotionContext) -> frozenset[str]:
    tokens: set[str] = {normalize_source_token(report_log_source(context.report))}
    for spec in ATTACK_TELEMETRY.values():
        for requirement in spec.requirements:
            tokens.add(requirement.source)
            tokens.update(requirement.aliases)
    return frozenset(token for token in tokens if token)


def _inventory_field_names(context: PromotionContext) -> frozenset[str]:
    content = context.inventory_content
    fields = content.get("fields")
    if not isinstance(fields, (list, tuple)):
        return frozenset()
    return frozenset(
        str(item["name"])
        for item in fields
        if isinstance(item, Mapping) and isinstance(item.get("name"), str)
    )


def _known_field_names(context: PromotionContext) -> frozenset[str]:
    names: set[str] = set(_inventory_field_names(context))
    for spec in ATTACK_TELEMETRY.values():
        for requirement in spec.requirements:
            names.update(requirement.fields)
    return frozenset(names)


def _hints_reason(candidate: LlmCandidateDraft, context: PromotionContext) -> str:
    known_sources = _known_source_tokens(context)
    for source in candidate.requiredLogSourceTypes:
        token = normalize_source_token(source)
        if not token or token not in known_sources:
            return CANDIDATE_HINT_UNKNOWN
    known_fields = _known_field_names(context)
    for field in candidate.requiredFieldNames:
        if field not in known_fields:
            return CANDIDATE_HINT_UNKNOWN
    return ""


def _grounded_quote_indexes(
    text: str, evidence: Sequence[Any]
) -> tuple[int, ...]:
    folded = text.casefold()
    return tuple(
        index
        for index, quote in enumerate(evidence)
        if folded in str(quote.quote).casefold()
    )


def _able_block(
    candidate: LlmCandidateDraft, evidence: Sequence[Any]
) -> AbleBlock | None:
    behavior_indexes = _grounded_quote_indexes(candidate.able.behavior, evidence)
    evidence_indexes = _grounded_quote_indexes(
        candidate.able.evidenceToLookFor, evidence
    )
    if not behavior_indexes or not evidence_indexes:
        return None
    return AbleBlock(
        actor=GroundedText(text=_ACTOR_TEMPLATE, basis="TEMPLATE", quoteIndexes=()),
        behavior=GroundedText(
            text=candidate.able.behavior,
            basis="QUOTE",
            quoteIndexes=behavior_indexes,
        ),
        location=GroundedText(
            text=_LOCATION_TEMPLATE, basis="TEMPLATE", quoteIndexes=()
        ),
        evidenceToLookFor=GroundedText(
            text=candidate.able.evidenceToLookFor,
            basis="QUOTE",
            quoteIndexes=evidence_indexes,
        ),
    )


def _data_required(technique_id: str) -> tuple[DataRequirement, ...]:
    spec = lookup_telemetry(technique_id)
    if spec is None:
        return ()
    return tuple(
        DataRequirement(source=row.source, fields=row.fields, purpose=row.purpose)
        for row in spec.requirements
    )


def _discriminator(
    candidate: LlmCandidateDraft, atoms: Sequence[EvidenceAtom]
) -> Discriminator | None:
    if not atoms:
        return None
    wanted = set(candidate.discriminator.quoteIndexes)
    grounded = tuple(
        index for index, atom in enumerate(atoms) if atom.quoteIndex in wanted
    )
    indexes = grounded or (0,)
    return Discriminator(
        code=candidate.discriminator.code,
        statement=candidate.discriminator.statement,
        atomIndexes=indexes,
    )


def _draft(
    candidate: LlmCandidateDraft,
    context: PromotionContext,
    *,
    evidence: Sequence[Any],
    atoms: Sequence[EvidenceAtom],
    able: AbleBlock,
    discriminator: Discriminator,
) -> dict[str, Any]:
    report = context.report
    technique_id = candidate.techniqueId
    return {
        "schemaVersion": 2,
        "customerId": str(context.customer_id),
        "runId": str(context.run_id),
        "reportId": str(report.report_id),
        "reportRevisionId": str(report.report_revision_id),
        "reportDigest": report.report_digest,
        "statement": candidate.statement,
        "techniqueId": technique_id,
        "logSourceType": report_log_source(report),
        "evidence": [quote.model_dump(mode="json") for quote in evidence],
        "alternatives": [
            f"Benign administrative or dual-use activity matching {technique_id}.",
            "Reporting inaccuracy or misattribution in the external source.",
        ],
        "expectedMalicious": (
            f"Hosts exhibiting {technique_id} behavior without an approved "
            "administrative rationale during the hunting window."
        ),
        "expectedBenign": (
            "Authorized administrative activity or security tooling that "
            f"legitimately uses {technique_id}."
        ),
        "disproofCriterion": (
            f"No matching telemetry for {technique_id} in the pinned inventory "
            "during the hunting window, with confirmed coverage."
        ),
        "admiraltyProposal": (
            context.admiralty_proposal or _default_admiralty()
        ).model_dump(mode="json"),
        "rubric": _workflow_rubric().model_dump(mode="json"),
        "relatedTechniqueIds": [],
        "assessment": {
            "able": able.model_dump(mode="json"),
            "why": candidate.why,
            "legitimateContrast": candidate.legitimateContrast,
            "evidenceAtoms": [atom.model_dump(mode="json") for atom in atoms],
            "discriminators": [discriminator.model_dump(mode="json")],
            "dataRequired": [
                item.model_dump(mode="json") for item in _data_required(technique_id)
            ],
        },
    }


def _assess(
    candidate: LlmCandidateDraft | Mapping[str, Any], context: PromotionContext
) -> tuple[CandidateValidationOut, HypothesisProposalV2 | None]:
    try:
        draft_candidate = _parse(candidate)
    except (LlmSchemaRefused, PydanticValidationError, ValueError, TypeError):
        return _fail(SCHEMA_REFUSED_CODE), None

    technique_reason = _technique_reason(draft_candidate, context)
    if technique_reason:
        return _fail(technique_reason), None

    evidence = _verified_evidence(draft_candidate, context)
    if not evidence:
        return _fail(QUOTE_NOT_VERIFIED), None

    hint_reason = _hints_reason(draft_candidate, context)
    if hint_reason:
        return _fail(hint_reason), None

    able = _able_block(draft_candidate, evidence)
    if able is None:
        return _fail(UNGROUNDED_ABLE), None

    atoms = extract_evidence_atoms(evidence)
    if len(atoms) < 2:
        return _fail("INSUFFICIENT_ATOMS", "LENGTH_BOUND"), None
    discriminator = _discriminator(draft_candidate, atoms)
    if discriminator is None:
        return _fail(DISCRIMINATOR_UNGROUNDED), None

    payload = _draft(
        draft_candidate,
        context,
        evidence=evidence,
        atoms=atoms,
        able=able,
        discriminator=discriminator,
    )
    try:
        assessment: HypothesisAssessment = assess_proposal(
            payload,
            report_text=context.report.body,
            report_revision_id=context.report.report_revision_id,
            report_digest=context.report.report_digest,
            allowed_techniques=context.allowed_techniques,
            profile_revision_id=context.run_context.profileRevisionId,
            profile_digest=context.run_context.profileDigest,
            inventory_content=context.inventory_content,
            inventory_revision_id=context.run_context.inventoryRevisionId,
            inventory_digest=context.run_context.inventoryDigest,
            ledger_rows=context.ledger_rows,
            now=context.now,
        )
    except (PydanticValidationError, ValueError):
        return _fail("QUALITY_FAILED"), None
    if assessment.quality.status != "PASS":
        codes = [failure.code for failure in assessment.quality.failures]
        return _fail(*codes or ("QUALITY_FAILED",)), None

    payload["assessment"] = assessment.model_dump(mode="json")
    try:
        proposal = seal_hypothesis_proposal_v2(payload)
    except PydanticValidationError:
        return _fail("QUALITY_FAILED"), None
    return (
        CandidateValidationOut(
            status="PASS",
            reasonCodes=(),
            assessmentDigest=digest_body(assessment),
            promotedProposalDigest=proposal.contentDigest,
        ),
        proposal,
    )


def validate(
    candidate: LlmCandidateDraft | Mapping[str, Any], context: PromotionContext
) -> CandidateValidationOut:
    """The deterministic verdict of one candidate: ``PASS`` or ``FAIL``."""
    outcome, _ = _assess(candidate, context)
    return outcome


def promote_candidates(
    context: PromotionContext,
    candidates: Sequence[LlmCandidateDraft | Mapping[str, Any]],
    *,
    registry: PromotionRegistry | None = None,
) -> PromotionResult:
    """Promote the PASS candidates of one run into a single v2 batch.

    Every candidate is validated by code; PASS candidates become ``PROMOTED``
    with the shared S2 artifact id, FAIL candidates stay ``FAIL`` with their
    ``reason_codes`` and are absent from the batch (and therefore from H1).
    """
    artifact_id = promotion_artifact_id(context)
    proposals: list[HypothesisProposalV2] = []
    outcomes: list[CandidateValidationOut] = []
    for candidate in candidates:
        outcome, proposal = _assess(candidate, context)
        if outcome.status == "PASS" and proposal is not None:
            proposals.append(proposal)
            outcomes.append(
                outcome.model_copy(
                    update={"status": "PROMOTED", "promotedArtifactId": artifact_id}
                )
            )
        else:
            outcomes.append(outcome)
    if registry is not None:
        registry.record(context, artifact_id)
    batch = HypothesisProposalBatch(
        schemaVersion=2,
        customerId=context.customer_id,
        runId=context.run_id,
        proposals=tuple(proposals),
    )
    return PromotionResult(
        batch=batch, outcomes=tuple(outcomes), artifact_id=artifact_id
    )


__all__ = [
    "CANDIDATE_HINT_UNKNOWN",
    "DISCRIMINATOR_UNGROUNDED",
    "PROMOTION_NAMESPACE",
    "QUOTE_NOT_VERIFIED",
    "REASON_CODES",
    "SCHEMA_REFUSED_CODE",
    "TECHNIQUE_NOT_IN_BRIEF",
    "TECHNIQUE_UNKNOWN",
    "UNGROUNDED_ABLE",
    "CandidateValidationOut",
    "DuplicatePromotion",
    "PromotionContext",
    "PromotionRegistry",
    "PromotionResult",
    "PromotionStatus",
    "promote_candidates",
    "promotion_artifact_id",
    "validate",
]
