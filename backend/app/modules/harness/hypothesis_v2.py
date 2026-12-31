"""Code computes every v2 field from the pinned report, brief, telemetry catalog,
pinned inventory and tenant ledger. The existing four-field metadata-only cloud
adapter is called once per contract-valid candidate for usage/budget accounting;
its text never enters any v2 field.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from itertools import combinations
from typing import Any, Final, Literal

from pydantic import ValidationError as PydanticValidationError

from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudModelResponseRef,
    HypothesisModelPort,
    canonical_body,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.harness.contracts import (
    HypothesisProposalBatch,
    HypothesisProposalV2,
    HypothesisRubric,
    IntelBrief,
    RubricDimensions,
    RunContext,
    seal_hypothesis_proposal_v2,
)
from app.modules.harness.hypothesis_evaluation import (
    assess_proposal,
    extract_discriminators,
    extract_evidence_atoms,
)
from app.modules.harness.hypothesis_ledger import LedgerRow
from app.modules.harness.shape_lexicon import (
    has_unsafe_text,
    matched_banned_shapes,
    normalize_text,
)
from app.modules.harness.stages.common import AuthorizeFn, report_log_source
from app.modules.harness.stages.hypothesis import MAX_DURATION_SECONDS, MAX_PROPOSALS, ModelUsage
from app.modules.harness.stages.intel import admiralty_from_codes, technique_ids_in_report
from app.modules.hunting.attack_catalog import ATTACK_CATALOG
from app.modules.hunting.attack_telemetry import lookup_telemetry
from app.modules.hunting.contracts import HuntAdmiralty
from app.modules.hunting.evidence_verifier import extract_verified_evidence
from app.modules.hunting.hunt_card_generator import (
    HuntReportRevision,
    MetadataSource,
    build_cloud_request,
)
from app.modules.hunting.hypothesis_assessment import (
    AbleBlock,
    DataRequirement,
    Discriminator,
    EvidenceAtom,
    GroundedText,
    HypothesisAssessment,
)

_V2_ENABLED: Final = frozenset({"1", "true", "on", "yes"})
_ACTOR_TEMPLATE = "Reported process or service lineage from the pinned report"
_LOCATION_TEMPLATE = "Pinned tenant telemetry sources"
_FALLBACK_CONTRAST = (
    "Legitimate administrative automation does not produce this combination "
    "outside a documented maintenance window."
)


def hypothesis_schema_version(env: Mapping[str, object] | None = None) -> Literal[1, 2]:
    """Resolve the S2 flag; unset defaults to v2, unknown values fail-safe to v1."""
    source: Mapping[str, object] = os.environ if env is None else env
    missing = object()
    value = source.get("HARNESS_HYPOTHESIS_V2", missing)
    if value is missing:
        return 2
    if isinstance(value, bool):
        return 2 if value else 1
    if isinstance(value, int):
        return 2 if value == 1 else 1
    if isinstance(value, str):
        return 2 if value.strip().casefold() in _V2_ENABLED else 1
    return 1


def compose_atoms(
    evidence: Sequence[Mapping[str, Any]] | Sequence[Any],
) -> tuple[EvidenceAtom, ...]:
    """Exact-substring atoms extracted from verified quote indexes."""
    return extract_evidence_atoms(evidence)


def _distinct_atoms(atoms: Sequence[EvidenceAtom]) -> list[EvidenceAtom]:
    seen: set[str] = set()
    distinct: list[EvidenceAtom] = []
    for atom in atoms:
        key = normalize_text(atom.value)
        if key and key not in seen:
            seen.add(key)
            distinct.append(atom)
    return distinct


def _rank_atoms(atoms: Sequence[EvidenceAtom]) -> list[EvidenceAtom]:
    """Prefer technical atoms over process names that match ATT&CK catalog names."""
    return sorted(
        atoms, key=lambda atom: (atom.kind == "PROCESS_OR_SERVICE", atom.quoteIndex)
    )


def _ledger_mappings(
    rows: Sequence[LedgerRow | Mapping[str, Any]],
) -> tuple[Mapping[str, Any], ...]:
    return tuple(row if isinstance(row, Mapping) else asdict(row) for row in rows)


def compose_discriminators(
    evidence: Sequence[Mapping[str, Any]] | Sequence[Any],
    atoms: Sequence[EvidenceAtom],
) -> tuple[Discriminator, ...]:
    """Deterministic discriminators grounded in evidence atom indexes."""
    return extract_discriminators(evidence, atoms)


def _bounded(text: str, *, low: int, high: int) -> str | None:
    if len(text) < low or len(text) > high or has_unsafe_text(text):
        return None
    return text


def compose_statement(
    atoms: Sequence[EvidenceAtom],
    *,
    technique_id: str,
    log_source_type: str,
) -> str | None:
    """English 40..600 statement grounded in at least two distinct atoms."""
    if len(atoms) < 2:
        return None
    first, second = atoms[0].value, atoms[1].value
    text = (
        f"Hunt for {first} and {second} in {log_source_type} to validate the "
        f"reported {technique_id} lineage against pinned tenant telemetry."
    )
    bounded = _bounded(text, low=40, high=600)
    if bounded is None or matched_banned_shapes(bounded):
        return None
    if "Precedent:" in bounded:
        return None
    return bounded


def compose_able_block(
    evidence: Sequence[Mapping[str, Any]] | Sequence[Any],
    atoms: Sequence[EvidenceAtom],
) -> AbleBlock | None:
    """Quote-grounded behavior/evidence and template actor/location."""
    if len(atoms) < 2:
        return None
    first, second = atoms[0], atoms[1]
    for atom in (first, second):
        if not 1 <= len(atom.value) <= 500 or matched_banned_shapes(atom.value):
            return None
        if not 0 <= atom.quoteIndex < len(evidence):
            return None
        quote = evidence[atom.quoteIndex]
        quote_text = (
            str(quote.get("quote"))
            if isinstance(quote, Mapping)
            else str(getattr(quote, "quote", ""))
        )
        if atom.value not in quote_text:
            return None
    return AbleBlock(
        actor=GroundedText(
            text=_ACTOR_TEMPLATE, basis="TEMPLATE", quoteIndexes=()
        ),
        behavior=GroundedText(
            text=first.value, basis="QUOTE", quoteIndexes=(first.quoteIndex,)
        ),
        location=GroundedText(
            text=_LOCATION_TEMPLATE, basis="TEMPLATE", quoteIndexes=()
        ),
        evidenceToLookFor=GroundedText(
            text=second.value, basis="QUOTE", quoteIndexes=(second.quoteIndex,)
        ),
    )


def compose_why(
    atoms: Sequence[EvidenceAtom], *, technique_id: str
) -> str | None:
    """English 80..420 rationale containing at least one evidence atom."""
    if len(atoms) < 2:
        return None
    first, second = atoms[0].value, atoms[1].value
    candidates = (
        f"When {first} appears together with {second} in the pinned report, "
        f"analysts can scope {technique_id} triage to observable lineage instead "
        "of generic alerts; this concrete relation between artifacts and process "
        "context makes the resulting hunt testable and falsifiable.",
        f"Observing {first} alongside {second} in the pinned report provides a "
        f"concrete {technique_id} lineage signal that analysts can test against "
        "tenant telemetry and falsify with confirmed coverage.",
    )
    for text in candidates:
        bounded = _bounded(text, low=80, high=420)
        if bounded is not None and first.casefold() in bounded.casefold():
            return bounded
    return None


def compose_contrast(atoms: Sequence[EvidenceAtom]) -> str | None:
    """English 20..420 legitimate-activity contrast with cue and negation."""
    if len(atoms) >= 2:
        first, second = atoms[0].value, atoms[1].value
        text = (
            f"Legitimate administrative automation does not produce {first} "
            f"together with {second} outside a documented maintenance window."
        )
        bounded = _bounded(text, low=20, high=420)
        if bounded is not None:
            return bounded
    if atoms:
        text = (
            f"Legitimate administrative automation does not produce {atoms[0].value} "
            "outside a documented maintenance window."
        )
        bounded = _bounded(text, low=20, high=420)
        if bounded is not None:
            return bounded
    return _bounded(_FALLBACK_CONTRAST, low=20, high=420)


def compose_related_techniques(
    report_text: str,
    evidence: Sequence[Any],
    *,
    primary: str,
) -> tuple[str, ...]:
    """Active report IDs also present in this proposal's verified quotes."""
    quoted = " ".join(
        str(item.get("quote")) if isinstance(item, Mapping) else str(getattr(item, "quote", ""))
        for item in evidence
    )
    quoted_ids = set(technique_ids_in_report(quoted))
    result: list[str] = []
    for technique_id in technique_ids_in_report(report_text):
        if len(result) >= 3 or technique_id == primary or technique_id not in quoted_ids:
            continue
        entry = ATTACK_CATALOG.lookup(technique_id)
        if entry is None or entry.revoked or entry.deprecated:
            continue
        if technique_id not in result:
            result.append(technique_id)
    return tuple(result)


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


def _budget_limits(context: RunContext) -> BudgetLimits:
    return BudgetLimits(
        maxTokens=max(1, context.budget.maxTokens),
        maxCost=max(0.0, context.budget.maxCost),
        maxToolCalls=context.budget.maxToolCalls,
        maxDurationSeconds=MAX_DURATION_SECONDS,
    )


def _data_required(technique_id: str) -> tuple[DataRequirement, ...]:
    spec = lookup_telemetry(technique_id)
    if spec is None:
        return ()
    return tuple(
        DataRequirement(source=row.source, fields=row.fields, purpose=row.purpose)
        for row in spec.requirements
    )


def compose_v2_proposal(
    context: RunContext,
    report: HuntReportRevision,
    brief: IntelBrief,
    *,
    technique_id: str,
    inventory_content: Mapping[str, Any],
    inventory_revision_id: uuid.UUID,
    inventory_digest: str,
    ledger_rows: Sequence[LedgerRow],
    now: datetime,
    admiralty_proposal: HuntAdmiralty | None = None,
    model_score_audit: int | None = None,
) -> HypothesisProposalV2 | None:
    """Build and seal one contract-valid v2 proposal, or skip without a model call."""
    evidence = extract_verified_evidence(
        report.body,
        report_revision_id=report.report_revision_id,
        report_digest=report.report_digest,
        technique_id=technique_id,
        limit=3,
    )
    if not evidence:
        return None
    atoms = _rank_atoms(_distinct_atoms(compose_atoms(evidence)))
    discriminators = compose_discriminators(evidence, atoms)
    if len(atoms) < 2 or not 1 <= len(discriminators) <= 3:
        return None
    admiralty = admiralty_proposal or admiralty_from_codes(None)
    log_source = report_log_source(report)
    for pair in combinations(atoms, 2):
        able = compose_able_block(evidence, pair)
        statement = compose_statement(
            pair, technique_id=technique_id, log_source_type=log_source
        )
        why = compose_why(pair, technique_id=technique_id)
        contrast = compose_contrast(pair)
        if able is None or statement is None or why is None or contrast is None:
            continue
        draft: dict[str, Any] = {
            "schemaVersion": 2,
            "customerId": str(context.customerId),
            "runId": str(context.runId),
            "reportId": str(report.report_id),
            "reportRevisionId": str(report.report_revision_id),
            "reportDigest": report.report_digest,
            "statement": statement,
            "techniqueId": technique_id,
            "logSourceType": log_source,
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
                f"Authorized administrative activity or security tooling that "
                f"legitimately uses {technique_id}."
            ),
            "disproofCriterion": (
                f"No matching telemetry for {technique_id} in the pinned inventory "
                "during the hunting window, with confirmed coverage."
            ),
            "admiraltyProposal": admiralty.model_dump(mode="json"),
            "rubric": _workflow_rubric().model_dump(mode="json"),
            "relatedTechniqueIds": list(
                compose_related_techniques(report.body, evidence, primary=technique_id)
            ),
            "assessment": {
                "able": able.model_dump(mode="json"),
                "why": why,
                "legitimateContrast": contrast,
                "evidenceAtoms": [atom.model_dump(mode="json") for atom in atoms],
                "discriminators": [disc.model_dump(mode="json") for disc in discriminators],
                "dataRequired": [
                    item.model_dump(mode="json") for item in _data_required(technique_id)
                ],
            },
        }
        assessment: HypothesisAssessment = assess_proposal(
            draft,
            report_text=report.body,
            report_revision_id=report.report_revision_id,
            report_digest=report.report_digest,
            allowed_techniques=tuple(item.id for item in brief.techniques),
            profile_revision_id=context.profileRevisionId,
            profile_digest=context.profileDigest,
            inventory_content=inventory_content,
            inventory_revision_id=inventory_revision_id,
            inventory_digest=inventory_digest,
            ledger_rows=_ledger_mappings(ledger_rows),
            now=now,
            model_score_audit=model_score_audit,
        )
        if assessment.quality.status != "PASS":
            continue
        draft["assessment"] = assessment.model_dump(mode="json")
        try:
            return seal_hypothesis_proposal_v2(draft)
        except PydanticValidationError:
            continue
    return None


def build_hypothesis_batch_v2(
    context: RunContext,
    report: HuntReportRevision,
    brief: IntelBrief,
    *,
    inventory_content: Mapping[str, Any],
    inventory_revision_id: uuid.UUID,
    inventory_digest: str,
    ledger_rows: Sequence[LedgerRow],
    now: datetime,
    model: HypothesisModelPort,
    metadata_registry: MetadataSource,
    authorize: AuthorizeFn | None = None,
    on_usage: Callable[[ModelUsage], None] | None = None,
    admiralty_proposal: HuntAdmiralty | None = None,
    model_score_audit: int | None = None,
) -> tuple[HypothesisProposalBatch, tuple[ModelUsage, ...]]:
    """Build up to three v2 proposals from deterministic code inputs."""

    def auth(tool: str, arguments: dict[str, Any]) -> None:
        if authorize is not None:
            authorize(tool, arguments)

    budget = _budget_limits(context)
    proposals: list[HypothesisProposalV2] = []
    usages: list[ModelUsage] = []
    seen: set[tuple[str, str, str, str]] = set()
    techniques = list(dict.fromkeys(technique.id for technique in brief.techniques))
    for technique in techniques:
        if len(proposals) >= MAX_PROPOSALS:
            break
        proposal = compose_v2_proposal(
            context,
            report,
            brief,
            technique_id=technique,
            inventory_content=inventory_content,
            inventory_revision_id=inventory_revision_id,
            inventory_digest=inventory_digest,
            ledger_rows=ledger_rows,
            now=now,
            admiralty_proposal=admiralty_proposal,
            model_score_audit=model_score_audit,
        )
        if proposal is None:
            continue
        key = (
            str(proposal.customerId),
            str(proposal.reportId),
            proposal.techniqueId,
            proposal.contentDigest,
        )
        if key in seen:
            continue
        auth(
            "complete_hypothesis",
            {"runId": str(context.runId), "techniqueId": technique},
        )
        request = build_cloud_request(
            registry=metadata_registry,
            customer_id=context.customerId,
            technique_id=technique,
        )
        if set(canonical_body(request)) != set(CLOUD_REQUEST_KEYS):
            raise ValueError("outbound payload left the four-field allowlist")
        response = model.complete_hypothesis(
            request, customer_id=context.customerId, budget=budget
        )
        if not isinstance(response, CloudModelResponseRef):
            raise ValueError("the model returned an unexpected object")
        usage = ModelUsage(
            prompt_tokens=response.promptTokens,
            completion_tokens=response.completionTokens,
            cost_estimate=response.costEstimate,
        )
        usages.append(usage)
        if on_usage is not None:
            on_usage(usage)
        seen.add(key)
        proposals.append(proposal)
    auth("propose_hypothesis", {"runId": str(context.runId), "proposalCount": len(proposals)})
    batch = HypothesisProposalBatch(
        schemaVersion=2,
        customerId=context.customerId,
        runId=context.runId,
        proposals=tuple(proposals),
    )
    return batch, tuple(usages)


__all__ = [
    "build_hypothesis_batch_v2",
    "compose_able_block",
    "compose_atoms",
    "compose_contrast",
    "compose_discriminators",
    "compose_related_techniques",
    "compose_statement",
    "compose_v2_proposal",
    "compose_why",
    "hypothesis_schema_version",
]
