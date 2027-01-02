"""S2 Hypothesis proposals: code-verified evidence, bounded cloud metadata.

For every technique candidate the code locates and verifies verbatim quotes
against the pinned report body *before* any model call. Few-shot examples are
read only for the run's own customer and stay in-contour (they are never part
of the four-field cloud request). The model sees only the frozen
`CloudHypothesisRequest` built by the hunt-card generator; with no cloud model
configured the in-contour metadata stub is used.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudModelResponseRef,
    HypothesisModelPort,
    canonical_body,
)
from app.modules.agents.workers import BudgetLimits
from app.modules.harness.contracts import (
    HypothesisProposal,
    HypothesisProposalBatch,
    HypothesisRubric,
    IntelBrief,
    RubricDimensions,
    RunContext,
    seal_hypothesis_proposal,
)
from app.modules.harness.stages.common import (
    AuthorizeFn,
    StageBudgetStopped,
    report_log_source,
)
from app.modules.harness.stages.intel import admiralty_from_codes
from app.modules.hunting.contracts import HuntAdmiralty
from app.modules.hunting.evidence_verifier import extract_verified_evidence
from app.modules.hunting.few_shot import FewShotSource, as_generator_examples
from app.modules.hunting.hunt_card_generator import (
    HuntReportRevision,
    MetadataSource,
    build_cloud_request,
    compose_statement,
)

MAX_PROPOSALS = 3
MAX_DURATION_SECONDS = 60

_MULTIAGENT_ENABLED: Final = frozenset({"1", "true", "on", "yes"})


def multiagent_enabled(
    env: Mapping[str, object] | None, candidate_run_id: uuid.UUID | None
) -> bool:
    """Fail-safe S2 source switch: true only for an explicit truthy flag + a run id.

    Unset / ``0`` / an unknown value / a missing ``candidateRunId`` all resolve to
    ``False`` so the deterministic ``build_hypothesis_batch_v2`` path is kept.
    """
    if candidate_run_id is None:
        return False
    source: Mapping[str, object] = os.environ if env is None else env
    missing = object()
    value = source.get("HARNESS_HYPOTHESIS_MULTIAGENT", missing)
    if value is missing:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    if isinstance(value, str):
        return value.strip().casefold() in _MULTIAGENT_ENABLED
    return False


@dataclass(frozen=True)
class ModelUsage:
    prompt_tokens: int
    completion_tokens: int
    cost_estimate: float

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def _workflow_rubric() -> HypothesisRubric:
    dimensions = RubricDimensions(
        Specificity=2,
        Testability=3,
        Falsifiability=3,
        Relevance=2,
        PyramidLevel=2,
    )
    score = (
        dimensions.Specificity
        + dimensions.Testability
        + dimensions.Falsifiability
        + dimensions.Relevance
        + dimensions.PyramidLevel
    )
    return HypothesisRubric(
        score=score,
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


def build_hypothesis_batch(
    context: RunContext,
    report: HuntReportRevision,
    brief: IntelBrief,
    *,
    model: HypothesisModelPort,
    few_shot_source: FewShotSource,
    metadata_registry: MetadataSource,
    sector: str,
    authorize: AuthorizeFn | None = None,
    on_usage: Callable[[ModelUsage], None] | None = None,
    admiralty_proposal: HuntAdmiralty | None = None,
) -> tuple[HypothesisProposalBatch, tuple[ModelUsage, ...]]:
    """Build up to three proposals from the pinned brief and report."""

    def auth(tool: str, arguments: dict[str, Any]) -> None:
        if authorize is not None:
            authorize(tool, arguments)

    admiralty = admiralty_proposal or admiralty_from_codes(None)
    log_source = report_log_source(report)
    budget = _budget_limits(context)
    proposals: list[HypothesisProposal] = []
    usages: list[ModelUsage] = []
    seen: set[tuple[str, str, str, str]] = set()
    techniques = list(dict.fromkeys(technique.id for technique in brief.techniques))
    for technique in techniques:
        if len(proposals) >= MAX_PROPOSALS:
            break
        evidence = extract_verified_evidence(
            report.body,
            report_revision_id=report.report_revision_id,
            report_digest=report.report_digest,
            technique_id=technique,
            limit=3,
        )
        if not evidence:
            continue
        auth("read_few_shot", {"runId": str(context.runId), "techniqueId": technique})
        examples = few_shot_source.examples_for(
            customer_id=context.customerId,
            sector=sector,
            technique_id=technique,
            limit=3,
        )
        generator_examples = as_generator_examples(examples)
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
        statement = compose_statement(
            model_text=response.text,
            technique_id=technique,
            log_source_type=log_source,
            evidence=evidence,
            few_shot=generator_examples,
        )
        proposal = seal_hypothesis_proposal(
            {
                "schemaVersion": 1,
                "customerId": str(context.customerId),
                "runId": str(context.runId),
                "reportId": str(report.report_id),
                "reportRevisionId": str(report.report_revision_id),
                "reportDigest": report.report_digest,
                "statement": statement,
                "techniqueId": technique,
                "logSourceType": log_source,
                "evidence": [quote.model_dump(mode="json") for quote in evidence],
                "alternatives": [
                    f"Benign administrative or dual-use activity matching {technique}.",
                    "Reporting inaccuracy or misattribution in the external source.",
                ],
                "expectedMalicious": (
                    f"Hosts exhibiting {technique} behavior without an approved "
                    "administrative rationale during the hunting window."
                ),
                "expectedBenign": (
                    f"Authorized administrative activity or security tooling that "
                    f"legitimately uses {technique}."
                ),
                "disproofCriterion": (
                    f"No matching telemetry for {technique} in the pinned inventory "
                    "during the hunting window, with confirmed coverage."
                ),
                "admiraltyProposal": admiralty.model_dump(mode="json"),
                "rubric": _workflow_rubric().model_dump(mode="json"),
            }
        )
        key = (
            str(proposal.customerId),
            str(proposal.reportId),
            proposal.techniqueId,
            proposal.contentDigest,
        )
        if key in seen:
            continue
        seen.add(key)
        proposals.append(proposal)
    auth("propose_hypothesis", {"runId": str(context.runId), "proposalCount": len(proposals)})
    batch = HypothesisProposalBatch(
        schemaVersion=1,
        customerId=context.customerId,
        runId=context.runId,
        proposals=tuple(proposals),
    )
    return batch, tuple(usages)


def build_promoted_hypothesis_batch(
    context: RunContext,
    report: HuntReportRevision,
    brief: IntelBrief,
    *,
    candidate_run_id: uuid.UUID,
    candidates: Sequence[Mapping[str, Any]],
    inventory_content: Mapping[str, Any],
    ledger_rows: Sequence[Any],
    now: datetime,
) -> tuple[HypothesisProposalBatch, tuple[ModelUsage, ...]]:
    """Rebuild the M15-06 promoted v2 batch for one candidate run at S2.

    Pure: reuses ``multiagent.candidate_promotion.promote_candidates`` as-is. The
    harness ``RunContext`` (pinned report/profile/inventory) binds every proposal
    to this harness run, so the promoted batch goes through the ordinary S2 -> G2
    v2 path. No network, no DB and no fresh model call: the candidates were
    generated and audited by M15 earlier.
    """
    from app.modules.multiagent.candidate_promotion import (  # local import: no cycle
        PromotionContext,
        promote_candidates,
    )

    promotion_context = PromotionContext(
        run_context=context,
        candidate_run_id=candidate_run_id,
        report=report,
        allowed_techniques=tuple(technique.id for technique in brief.techniques),
        inventory_content=inventory_content,
        now=now,
        ledger_rows=tuple(ledger_rows),
        admiralty_proposal=admiralty_from_codes(None),
    )
    result = promote_candidates(promotion_context, candidates)
    return result.batch, ()


__all__ = [
    "MAX_PROPOSALS",
    "ModelUsage",
    "StageBudgetStopped",
    "build_hypothesis_batch",
    "build_promoted_hypothesis_batch",
    "multiagent_enabled",
]
