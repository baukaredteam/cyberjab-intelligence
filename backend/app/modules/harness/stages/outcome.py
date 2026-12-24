"""S6 Outcome Intake: pure coverage-bounded verdict, HuntOutcome and H2 helpers.

The verdict is deterministic code, never a model decision:
- ``SUPPORTED`` when at least one confirmed ``TP`` hit is present;
- ``REFUTED`` only when every planned story was executed on a window that
  covers the planned window inside retention, coverage is confirmed and no
  hit is ``TP`` or ``UNDETERMINED``;
- ``INCONCLUSIVE`` otherwise (including a shorter window, unconfirmed coverage,
  incomplete stories and untriaged hits).
An untriaged hit is normalized to ``UNDETERMINED``, never ``BENIGN``; any
``TP``/``UNDETERMINED`` sets ``escalate=True`` and puts
``SUSPICIOUS_SECURITY_EVENT`` first in ``typedOutcomes``. This module performs
no I/O and never mutates ``hunting.hunt_hypotheses`` (NOT_OBSERVED is not
REJECTED).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from app.core.errors import ValidationError
from app.modules.harness.contracts import (
    DispositionCounts,
    HitDisposition,
    HuntOutcome,
    HuntOutcomeIntake,
    HuntOutcomeType,
    HuntPlan,
    HuntVerdict,
    OutcomeHit,
    OutcomeWindow,
    QueryDraftBatch,
    ValidationReport,
)
from app.modules.harness.registry import (
    GateResult,
    RunState,
    RunTransition,
    StageRegistry,
)

H2Decision = Literal["ACCEPT", "REJECT", "REQUEST_CHANGES"]
G5Outcome = Literal["PASS", "INCONCLUSIVE", "ESCALATE"]

MVP_TYPED_OUTCOMES: tuple[HuntOutcomeType, ...] = (
    "VISIBILITY_GAP",
    "DETECTION_OPPORTUNITY",
    "SUSPICIOUS_SECURITY_EVENT",
    "HUNT_OPPORTUNITY",
)
_TYPED_OUTCOME_ORDER: tuple[HuntOutcomeType, ...] = (
    "SUSPICIOUS_SECURITY_EVENT",
    "VISIBILITY_GAP",
    "DETECTION_OPPORTUNITY",
    "HUNT_OPPORTUNITY",
)
_DISPOSITION_ORDER: dict[HitDisposition, int] = {
    "TP": 0,
    "FP": 1,
    "BENIGN": 2,
    "UNDETERMINED": 3,
}
_H2_REASON_CODES: dict[H2Decision, str] = {
    "ACCEPT": "HUMAN_ACCEPTED",
    "REJECT": "HUMAN_REJECTED",
    "REQUEST_CHANGES": "HUMAN_REQUESTED_CHANGES",
}
_MAX_NOTE_IN_DETAILS = 500


def normalize_note_digest(note: str | None) -> str | None:
    """SHA-256 of the whitespace-normalized human note; never keep raw notes."""
    if note is None:
        return None
    normalized = " ".join(note.split())
    if not normalized:
        return None
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def bounded_note(note: str | None) -> str | None:
    if note is None:
        return None
    normalized = " ".join(note.split())
    if not normalized:
        return None
    return normalized[:_MAX_NOTE_IN_DETAILS]


def canonical_typed_outcomes(
    selected: Sequence[HuntOutcomeType], *, escalate: bool
) -> tuple[HuntOutcomeType, ...]:
    """Keep only the 4 MVP categories, deduplicated, SUSPICIOUS first on escalation."""
    chosen = set(selected)
    if escalate:
        chosen.add("SUSPICIOUS_SECURITY_EVENT")
    return tuple(item for item in _TYPED_OUTCOME_ORDER if item in chosen)


@dataclass(frozen=True)
class VerdictComputation:
    """Pure outcome of the coverage-bounded verdict rule."""

    verdict: HuntVerdict
    escalate: bool
    g5_outcome: G5Outcome
    reason_code: str
    validation: ValidationReport


def compute_verdict(
    *,
    planned_story_ids: Sequence[str],
    queries_run: Sequence[str],
    planned_start: datetime,
    planned_end: datetime,
    retention_bound: datetime,
    window: OutcomeWindow,
    coverage_confirmed: bool,
    dispositions: Sequence[HitDisposition],
    untriaged: bool = False,
    untriaged_hits: int | None = None,
) -> VerdictComputation:
    """Deterministic coverage-bounded verdict over the planned stories/window."""
    planned = tuple(sorted({item.strip() for item in planned_story_ids if item.strip()}))
    executed = tuple(sorted({item.strip() for item in queries_run if item.strip()}))
    unknown = sorted(set(executed) - set(planned))
    if unknown:
        raise ValidationError(
            "queriesRun references a story outside the pinned plan: " + ", ".join(unknown)
        )
    all_stories_executed = bool(planned) and set(planned) <= set(executed)

    allowed_dispositions = frozenset({"TP", "FP", "BENIGN", "UNDETERMINED"})
    if any(item not in allowed_dispositions for item in dispositions):
        raise ValidationError("disposition is outside the MVP vocabulary")
    counts = DispositionCounts(
        TP=sum(1 for item in dispositions if item == "TP"),
        FP=sum(1 for item in dispositions if item == "FP"),
        BENIGN=sum(1 for item in dispositions if item == "BENIGN"),
        UNDETERMINED=sum(1 for item in dispositions if item == "UNDETERMINED"),
    )
    has_tp = counts.TP > 0
    has_undetermined = counts.UNDETERMINED > 0

    max_span = planned_end - retention_bound
    window_span = window.end - window.start
    window_within_retention = (
        window.start < window.end
        and window.start >= retention_bound
        and window_span <= max_span
    )
    planned_window_covered = (
        window_within_retention
        and window.start <= planned_start
        and window.end >= planned_end
    )

    if has_tp:
        verdict: HuntVerdict = "SUPPORTED"
    elif (
        coverage_confirmed
        and all_stories_executed
        and planned_window_covered
        and not has_undetermined
    ):
        verdict = "REFUTED"
    else:
        verdict = "INCONCLUSIVE"
    escalate = has_tp or has_undetermined

    if has_tp:
        reason_code = "TRUE_POSITIVE"
    elif has_undetermined:
        reason_code = "UNTRIAGED_HIT" if untriaged else "UNDETERMINED_HIT"
    elif verdict == "REFUTED":
        reason_code = "COVERAGE_CONFIRMED"
    elif not window_within_retention:
        reason_code = "WINDOW_OUTSIDE_RETENTION"
    elif not planned_window_covered:
        reason_code = "WINDOW_SHORTENED"
    elif not all_stories_executed:
        reason_code = "INCOMPLETE_STORIES"
    elif not coverage_confirmed:
        reason_code = "COVERAGE_UNCONFIRMED"
    else:
        reason_code = "INCONCLUSIVE"

    if escalate:
        g5_outcome: G5Outcome = "ESCALATE"
    elif verdict == "REFUTED":
        g5_outcome = "PASS"
    else:
        g5_outcome = "INCONCLUSIVE"

    resolved_untriaged = (
        untriaged_hits if untriaged_hits is not None else (1 if untriaged else 0)
    )
    validation = ValidationReport(
        plannedStoryIds=planned,
        executedStoryIds=executed,
        allStoriesExecuted=all_stories_executed,
        plannedWindowCovered=planned_window_covered,
        windowWithinRetention=window_within_retention,
        coverageConfirmed=coverage_confirmed,
        hasTruePositive=has_tp,
        hasUndetermined=has_undetermined,
        untriagedHits=resolved_untriaged,
        dispositionCounts=counts,
        verdict=verdict,
        escalate=escalate,
        reasonCodes=(reason_code,),
    )
    return VerdictComputation(
        verdict=verdict,
        escalate=escalate,
        g5_outcome=g5_outcome,
        reason_code=reason_code,
        validation=validation,
    )


def _normalized_tokens(values: Sequence[str], *, label: str) -> tuple[str, ...]:
    cleaned: list[str] = []
    for value in values:
        stripped = value.strip()
        if not stripped:
            raise ValidationError(f"{label} contains a blank value")
        cleaned.append(stripped)
    return tuple(sorted(set(cleaned)))


def _planned_ids(plan: HuntPlan, query_batch: QueryDraftBatch) -> tuple[str, ...]:
    planned = tuple(story.id for story in plan.stories)
    drafts = {draft.storyId: draft for draft in query_batch.drafts}
    if set(planned) != set(drafts):
        raise ValidationError("pinned query batch does not match the plan stories")
    if any(draft.staticCheck != "PASS" for draft in drafts.values()):
        raise ValidationError("planned query did not pass the static check")
    return planned


def build_hunt_outcome(
    intake: HuntOutcomeIntake,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    plan: HuntPlan,
    query_batch: QueryDraftBatch,
) -> HuntOutcome:
    """Validate manual intake against the pinned plan and derive the outcome."""
    if plan.customerId != customer_id or plan.runId != run_id:
        raise ValidationError("pinned plan does not belong to this run")
    if query_batch.customerId != customer_id or query_batch.runId != run_id:
        raise ValidationError("pinned query batch does not belong to this run")
    planned = _planned_ids(plan, query_batch)
    executed = _normalized_tokens(intake.queriesRun, label="queriesRun")
    unknown = sorted(set(executed) - set(planned))
    if unknown:
        raise ValidationError(
            "queriesRun references a story outside the pinned plan: " + ", ".join(unknown)
        )

    executed_set = set(executed)
    untriaged_count = 0
    normalized_hits: list[OutcomeHit] = []
    seen_hits: set[tuple[str, str, str | None]] = set()
    for raw in intake.hits:
        query_id = raw.queryId.strip()
        if not query_id:
            raise ValidationError("hit queryId is blank")
        if query_id not in executed_set:
            raise ValidationError("hit references a query that was not executed")
        disposition: HitDisposition = raw.disposition or "UNDETERMINED"
        if raw.disposition is None:
            untriaged_count += 1
        note_digest = normalize_note_digest(raw.note)
        key = (query_id, disposition, note_digest)
        if key in seen_hits:
            continue
        seen_hits.add(key)
        normalized_hits.append(
            OutcomeHit(
                queryId=query_id,
                disposition=disposition,
                noteDigest=note_digest,
            )
        )
    normalized_hits.sort(
        key=lambda hit: (
            hit.queryId,
            _DISPOSITION_ORDER[hit.disposition],
            hit.noteDigest or "",
        )
    )

    computed = compute_verdict(
        planned_story_ids=planned,
        queries_run=executed,
        planned_start=plan.window.start,
        planned_end=plan.window.end,
        retention_bound=plan.window.retentionBound,
        window=intake.window,
        coverage_confirmed=intake.coverageConfirmed,
        dispositions=tuple(hit.disposition for hit in normalized_hits),
        untriaged=untriaged_count > 0,
        untriaged_hits=untriaged_count,
    )
    typed_outcomes = canonical_typed_outcomes(
        intake.typedOutcomes, escalate=computed.escalate
    )
    return HuntOutcome(
        schemaVersion=1,
        customerId=customer_id,
        runId=run_id,
        hypothesisRef=intake.hypothesisRef,
        cardDigest=intake.cardDigest,
        queriesRun=executed,
        window=intake.window,
        dataActuallyQueried=_normalized_tokens(
            intake.dataActuallyQueried, label="dataActuallyQueried"
        ),
        coverageConfirmed=intake.coverageConfirmed,
        hits=tuple(normalized_hits),
        exclusions=_normalized_tokens(intake.exclusions, label="exclusions"),
        verdict=computed.verdict,
        escalate=computed.escalate,
        typedOutcomes=typed_outcomes,
        validation=computed.validation,
        notesDigest=normalize_note_digest(intake.notes),
    )


def recompute_outcome_validation(
    outcome: HuntOutcome,
    *,
    plan: HuntPlan,
    query_batch: QueryDraftBatch,
) -> VerdictComputation:
    """Re-derive the verdict and nested validation report from the stored body."""
    planned = _planned_ids(plan, query_batch)
    executed = set(outcome.queriesRun)
    if any(hit.queryId not in executed for hit in outcome.hits):
        raise ValidationError("hit references a query that was not executed")
    untriaged_count = outcome.validation.untriagedHits
    if untriaged_count > len(outcome.hits):
        raise ValidationError("validation untriaged count exceeds stored hits")
    return compute_verdict(
        planned_story_ids=planned,
        queries_run=outcome.queriesRun,
        planned_start=plan.window.start,
        planned_end=plan.window.end,
        retention_bound=plan.window.retentionBound,
        window=outcome.window,
        coverage_confirmed=outcome.coverageConfirmed,
        dispositions=tuple(hit.disposition for hit in outcome.hits),
        untriaged=untriaged_count > 0,
        untriaged_hits=untriaged_count,
    )


def h2_reason_code(decision: H2Decision) -> str:
    return _H2_REASON_CODES[decision]


def h2_transition(decision: H2Decision) -> RunTransition:
    return StageRegistry.next(
        RunState(status="WAITING_HUMAN", current_stage="H2"),
        GateResult(gate="H2", outcome=decision),
    )


def h2_gate_details(
    *,
    artifact_id: uuid.UUID,
    artifact_digest: str,
    expected_revision_id: uuid.UUID,
    decision: H2Decision,
    round_number: int,
    verdict: HuntVerdict,
    escalate: bool,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "expectedArtifactDigest": artifact_digest,
        "expectedArtifactId": str(artifact_id),
        "expectedRevisionId": str(expected_revision_id),
        "decision": decision,
        "round": round_number,
        "verdict": verdict,
        "escalate": escalate,
        "note": bounded_note(note),
        "noteDigest": normalize_note_digest(note),
    }


__all__ = [
    "MVP_TYPED_OUTCOMES",
    "G5Outcome",
    "H2Decision",
    "VerdictComputation",
    "bounded_note",
    "build_hunt_outcome",
    "canonical_typed_outcomes",
    "compute_verdict",
    "h2_gate_details",
    "h2_reason_code",
    "h2_transition",
    "normalize_note_digest",
    "recompute_outcome_validation",
]
