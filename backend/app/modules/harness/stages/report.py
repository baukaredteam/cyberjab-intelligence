"""S7 Reporter: deterministic HuntReportDraft and MemoryCandidate generation.

The report template is code, never a model call: every section cites the
immutable artifacts it rests on by `(artifactId, digest)`, the disclaimer is
fixed, and an escalating outcome puts the escalation line first. Memory
candidates only propose what may later be accepted through `memory.accept`;
this module never writes `memory.*` and never delivers or notifies anything.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ValidationError
from app.modules.customers.importing import canonical_digest
from app.modules.harness.contracts import (
    ESCALATION_HEADING,
    REPORT_DISCLAIMER,
    ArtifactRef,
    DispositionCounts,
    HuntOutcome,
    HuntPlan,
    HuntReportDraft,
    MemoryCandidate,
    MemoryCandidateBatch,
    QueryDraftBatch,
    ReportCoverage,
    ReportSection,
)
from app.modules.harness.registry import (
    GateResult,
    RunState,
    RunTransition,
    StageRegistry,
)
from app.modules.harness.stages.outcome import bounded_note, normalize_note_digest
from app.modules.memory.service import (
    EntityRef as MemoryEntityRef,
)
from app.modules.memory.service import (
    Link as MemoryLink,
)
from app.modules.memory.service import (
    Proposal as MemoryProposal,
)
from app.modules.memory.service import (
    SourceRef as MemorySourceRef,
)
from app.modules.products.service import publish_hunt_report as _publish_product

ESCALATION_FIRST_LINE = (
    "ESCALATION: SUSPICIOUS_SECURITY_EVENT — triage and escalate per the owner's "
    "process; the harness sends no notifications."
)
H3Decision = Literal["ACCEPT", "REJECT"]


@dataclass(frozen=True)
class ReportCard:
    """One pinned HuntHypothesisCard view referenced by the report."""

    ref: ArtifactRef
    techniqueId: str
    statement: str
    status: Literal["ACCEPTED", "REJECTED"]
    reason: str


@dataclass(frozen=True)
class S7Evidence:
    """Artifacts already parsed by the orchestrator, addressed by ref."""

    context_ref: ArtifactRef | None
    outcome: HuntOutcome | None
    outcome_ref: ArtifactRef | None
    plan: HuntPlan | None
    plan_ref: ArtifactRef | None
    proposal_ref: ArtifactRef | None
    query_batch: QueryDraftBatch | None
    query_ref: ArtifactRef | None
    cards: tuple[ReportCard, ...] = ()
    visibility_gap: bool = False


@dataclass(frozen=True)
class S7Documents:
    report: HuntReportDraft
    memory_candidates: MemoryCandidateBatch


@dataclass(frozen=True)
class PublishedHuntReport:
    product_id: uuid.UUID
    revision_id: uuid.UUID
    created: bool
    content_digest: str


def _unique_refs(*groups: ArtifactRef | None) -> tuple[ArtifactRef, ...]:
    seen: set[tuple[str, str]] = set()
    ordered: list[ArtifactRef] = []
    for ref in groups:
        if ref is None:
            continue
        key = (str(ref.artifactId), ref.digest)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(ref)
    return tuple(ordered)


def _empty_counts() -> DispositionCounts:
    return DispositionCounts(TP=0, FP=0, BENIGN=0, UNDETERMINED=0)


def _escalation_section(outcome: HuntOutcome, ref: ArtifactRef) -> ReportSection:
    body = (
        f"{ESCALATION_FIRST_LINE}\n"
        f"Вердикт: {outcome.verdict}; покрытие подтверждено: "
        f"{'да' if outcome.coverageConfirmed else 'нет'}; "
        "эскалация выполняется человеком, система уведомлений не отправляет."
    )
    return ReportSection(
        heading=ESCALATION_HEADING[:300],
        body=body[:8000],
        artifactRefs=(ref,),
    )


def _outcome_report_sections(
    evidence: S7Evidence, *, escalation: bool
) -> tuple[ReportSection, ...]:
    outcome = evidence.outcome
    outcome_ref = evidence.outcome_ref
    if outcome is None or outcome_ref is None:
        raise ValidationError("outcome report requires the accepted outcome artifact")
    counts = outcome.validation.dispositionCounts
    cards_refs = tuple(card.ref for card in evidence.cards)
    hypothesis_refs = _unique_refs(*cards_refs, evidence.proposal_ref, outcome_ref)
    plan_refs = _unique_refs(evidence.plan_ref, outcome_ref)
    query_refs = _unique_refs(evidence.query_ref, outcome_ref)

    sections: list[ReportSection] = []
    if escalation:
        sections.append(_escalation_section(outcome, outcome_ref))

    coverage_word = "подтверждено" if outcome.coverageConfirmed else "не подтверждено"
    refuted_sentence = ""
    if outcome.verdict == "REFUTED":
        refuted_sentence = (
            f" Не наблюдалось в окне {outcome.window.start.isoformat()} — "  # noqa: RUF001
            f"{outcome.window.end.isoformat()} при покрытии "
            f"{'подтверждено' if outcome.coverageConfirmed else 'не подтверждено'} "
            "(NOT_OBSERVED ≠ REJECTED)."
        )
    summary = (
        f"Черновик отчёта охоты (DRAFT). Вердикт: {outcome.verdict}. "
        f"Покрытие {coverage_word}. Окно: {outcome.window.start.isoformat()} — "
        f"{outcome.window.end.isoformat()}. Типизированные исходы: "
        f"{', '.join(outcome.typedOutcomes) or '—'}.{refuted_sentence} "
        f"{REPORT_DISCLAIMER}"
    )
    sections.append(
        ReportSection(
            heading="Summary",
            body=summary[:8000],
            artifactRefs=_unique_refs(outcome_ref, evidence.plan_ref) or (outcome_ref,),
        )
    )

    card_lines = [
        f"- {card.status}: {card.techniqueId} — {card.statement} ({card.reason})"
        for card in evidence.cards
    ]
    if not card_lines:
        card_lines = ["- Принятых или отклонённых хант-гипотез в этом run нет."]
    sections.append(
        ReportSection(
            heading="Hunt hypotheses",
            body=("\n".join(card_lines))[:8000],
            artifactRefs=hypothesis_refs,
        )
    )

    if evidence.plan is not None:
        plan = evidence.plan
        plan_body = (
            f"Feasibility: {plan.feasibility}. "
            f"Окно плана: {plan.window.start.isoformat()} — "
            f"{plan.window.end.isoformat()}. "
            f"Telemetry gaps: {', '.join(plan.telemetryGaps) or '—'}. "
            f"Условия: {', '.join(plan.conditions) or '—'}."
        )
    else:
        plan_body = "План охоты не приложен к отчёту."
    sections.append(
        ReportSection(heading="Plan and feasibility", body=plan_body[:8000], artifactRefs=plan_refs)
    )

    if evidence.query_batch is not None and evidence.query_ref is not None:
        drafts = evidence.query_batch.drafts
        passed = sum(1 for draft in drafts if draft.staticCheck == "PASS")
        query_body = (
            f"Черновиков запросов: {len(drafts)}; staticCheck PASS: {passed}; "
            "исполнение в SIEM не выполнялось."
        )
    else:
        query_body = "Запросы не формировались (visibility gap или нет плана охоты)."
    sections.append(
        ReportSection(
            heading="Queries and static check",
            body=query_body[:8000],
            artifactRefs=query_refs,
        )
    )

    outcome_body = (
        f"Выполнено запросов: {', '.join(outcome.queriesRun) or '—'}; "
        f"dataActuallyQueried: {', '.join(outcome.dataActuallyQueried) or '—'}; "
        f"coverageConfirmed: {outcome.coverageConfirmed}; "
        f"plannedWindowCovered: {outcome.validation.plannedWindowCovered}; "
        f"allStoriesExecuted: {outcome.validation.allStoriesExecuted}; "
        f"hits: {len(outcome.hits)} (TP={counts.TP}, FP={counts.FP}, "
        f"BENIGN={counts.BENIGN}, UNDETERMINED={counts.UNDETERMINED}); "
        f"reasonCodes: {', '.join(outcome.validation.reasonCodes) or '—'}."
    )
    sections.append(
        ReportSection(
            heading="Outcome and coverage",
            body=outcome_body[:8000],
            artifactRefs=_unique_refs(outcome_ref, evidence.query_ref),
        )
    )

    recommendations = [
        "Detection handoff и любые действия — только ссылка на артефакты, без доставки."
    ]
    if escalation:
        recommendations.append(
            "Эскалация suspicious security event по процессу владельца."
        )
    if "DETECTION_OPPORTUNITY" in outcome.typedOutcomes:
        recommendations.append(
            "Detection opportunity: кандидат в backlog, не готовое правило."
        )
    if "HUNT_OPPORTUNITY" in outcome.typedOutcomes:
        recommendations.append(
            "Hunt opportunity: возможен следующий run по ссылке на исход."
        )
    if "VISIBILITY_GAP" in outcome.typedOutcomes:
        recommendations.append(
            "Visibility gap: закрыть пробел телеметрии и перезапустить вопрос."
        )
    sections.append(
        ReportSection(
            heading="Recommendations",
            body=("\n".join(recommendations))[:8000],
            artifactRefs=(outcome_ref,),
        )
    )
    return tuple(sections)


def _visibility_gap_sections(evidence: S7Evidence) -> tuple[ReportSection, ...]:
    if evidence.plan is None or evidence.plan_ref is None:
        raise ValidationError("visibility gap report requires the pinned HuntPlan")
    plan = evidence.plan
    gaps = ", ".join(plan.telemetryGaps) or "нет доступных компонентов данных"
    base_refs = _unique_refs(evidence.plan_ref, evidence.context_ref)
    summary = (
        "Черновик отчёта охоты (DRAFT): Visibility Gap. Охота не выполнялась, "
        f"feasibility={plan.feasibility}. Пробел: {gaps}. "
        f"{REPORT_DISCLAIMER}"
    )
    return (
        ReportSection(heading="Summary", body=summary[:8000], artifactRefs=base_refs),
        ReportSection(
            heading="Visibility gap",
            body=(
                f"Источник/компонент не покрыт approved inventory: {gaps}. "
                f"Условия: {', '.join(plan.conditions) or '—'}. "
                "Запросы не формировались и в SIEM не исполнялись."
            )[:8000],
            artifactRefs=base_refs,
        ),
        ReportSection(
            heading="Hunt hypotheses",
            body="Гипотезы не передавались в охоту из-за отсутствия покрытия.",
            artifactRefs=_unique_refs(
                *[c.ref for c in evidence.cards],
                evidence.proposal_ref,
                evidence.plan_ref,
            ),
        ),
        ReportSection(
            heading="Next steps",
            body=(
                "Подключить отсутствующий источник данных и перезапустить вопрос; "
                "NOT_OBSERVED ≠ REJECTED."
            )[:8000],
            artifactRefs=base_refs,
        ),
    )


def _outcome_open_questions(outcome: HuntOutcome) -> tuple[str, ...]:
    questions: list[str] = []
    if outcome.escalate:
        questions.append(
            "Кто подтверждает и эскалирует suspicious security event "
            "по процессу владельца?"
        )
    if outcome.verdict == "INCONCLUSIVE":
        questions.append(
            "Какое окно и какое подтверждение покрытия нужны для повторной охоты?"
        )
    if outcome.verdict == "REFUTED":
        questions.append(
            "Появился ли новый источник или новая техника, требующие повторной проверки?"
        )
    if "DETECTION_OPPORTUNITY" in outcome.typedOutcomes:
        questions.append("Кто принимает detection opportunity в backlog detection engineering?")
    if "HUNT_OPPORTUNITY" in outcome.typedOutcomes:
        questions.append("Нужен ли следующий run по ссылке на этот исход?")
    return tuple(questions[:5])


def build_hunt_report_draft(
    *, customer_id: uuid.UUID, run_id: uuid.UUID, evidence: S7Evidence
) -> HuntReportDraft:
    """Build the deterministic DRAFT report from pinned evidence."""
    if evidence.outcome is not None:
        outcome = evidence.outcome
        if outcome.customerId != customer_id or outcome.runId != run_id:
            raise ValidationError("outcome evidence does not belong to this run")
        if evidence.visibility_gap:
            raise ValidationError("visibility gap report cannot carry a HuntOutcome")
        coverage = ReportCoverage(
            windowStart=outcome.window.start,
            windowEnd=outcome.window.end,
            coverageConfirmed=outcome.coverageConfirmed,
            plannedWindowCovered=outcome.validation.plannedWindowCovered,
            allStoriesExecuted=outcome.validation.allStoriesExecuted,
            dispositionCounts=outcome.validation.dispositionCounts,
            hits=len(outcome.hits),
            queriesRun=outcome.queriesRun,
            reasonCodes=outcome.validation.reasonCodes,
        )
        escalation = outcome.escalate or (
            bool(outcome.typedOutcomes)
            and outcome.typedOutcomes[0] == "SUSPICIOUS_SECURITY_EVENT"
        )
        return HuntReportDraft(
            customerId=customer_id,
            runId=run_id,
            title=f"Threat hunt report — {outcome.verdict} ({run_id})"[:300],
            sections=_outcome_report_sections(evidence, escalation=escalation),
            verdict=outcome.verdict,
            coverage=coverage,
            typedOutcomes=outcome.typedOutcomes,
            openQuestions=_outcome_open_questions(outcome),
            escalation=escalation,
        )
    if not evidence.visibility_gap:
        raise ValidationError("S7 requires an accepted outcome or a visibility gap")
    if evidence.plan is None or evidence.plan_ref is None:
        raise ValidationError("visibility gap report requires the pinned HuntPlan")
    coverage = ReportCoverage(
        windowStart=evidence.plan.window.start,
        windowEnd=evidence.plan.window.end,
        coverageConfirmed=False,
        plannedWindowCovered=False,
        allStoriesExecuted=False,
        dispositionCounts=_empty_counts(),
        hits=0,
        queriesRun=(),
        reasonCodes=("VISIBILITY_GAP",),
    )
    gaps = ", ".join(evidence.plan.telemetryGaps) or "unknown"
    return HuntReportDraft(
        customerId=customer_id,
        runId=run_id,
        title=f"Threat hunt report — Visibility Gap ({run_id})"[:300],
        sections=_visibility_gap_sections(evidence),
        verdict="INCONCLUSIVE",
        coverage=coverage,
        typedOutcomes=("VISIBILITY_GAP",),
        openQuestions=(
            f"Какой источник данных закрывает visibility gap: {gaps}?",
            "Когда перезапустить вопрос после подключения источника?",
        ),
        escalation=False,
    )


def build_memory_candidates(
    *, customer_id: uuid.UUID, run_id: uuid.UUID, evidence: S7Evidence
) -> MemoryCandidateBatch:
    """Build memory proposals; nothing here writes memory.*."""
    if evidence.outcome is not None:
        outcome = evidence.outcome
        outcome_ref = evidence.outcome_ref
        if outcome_ref is None:
            raise ValidationError("outcome memory candidate requires the outcome ref")
        accepted_cards = [card for card in evidence.cards if card.status == "ACCEPTED"]
        techniques = sorted({card.techniqueId for card in accepted_cards})
        decision_statement = (
            "Хант-гипотеза принята к охоте (accepted for hunting, not confirmed): "
            f"{', '.join(techniques)}; run {run_id}."
            if techniques
            else f"Hunt decision recorded for run {run_id}: verdict {outcome.verdict}."
        )
        decision_refs = _unique_refs(
            *[card.ref for card in accepted_cards],
            evidence.outcome_ref,
            evidence.plan_ref,
        )
        counts = outcome.validation.dispositionCounts
        window = (
            f"{outcome.window.start.isoformat()} — {outcome.window.end.isoformat()}"
        )
        coverage = "подтверждено" if outcome.coverageConfirmed else "не подтверждено"
        if outcome.verdict == "REFUTED":
            observation_statement = (
                f"Не наблюдалось в окне {window} при покрытии {coverage}: "  # noqa: RUF001
                f"TP={counts.TP}, UNDETERMINED={counts.UNDETERMINED}; "
                "вердикт REFUTED (NOT_OBSERVED ≠ REJECTED)."
            )
            uncertainty: Literal["LOW", "MODERATE", "HIGH"] = (
                "LOW" if outcome.coverageConfirmed else "HIGH"
            )
        elif outcome.verdict == "SUPPORTED":
            observation_statement = (
                f"Suspicious security event: вердикт SUPPORTED в окне {window} "
                f"при покрытии {coverage}; TP={counts.TP}; требуется эскалация "
                "по процессу владельца."
            )
            uncertainty = "MODERATE" if outcome.coverageConfirmed else "HIGH"
        else:
            observation_statement = (
                f"Наблюдение INCONCLUSIVE в окне {window} при покрытии {coverage}: "
                f"TP={counts.TP}, FP={counts.FP}, BENIGN={counts.BENIGN}, "
                f"UNDETERMINED={counts.UNDETERMINED}; NOT_OBSERVED ≠ REJECTED."
            )
            uncertainty = "HIGH"
        observation_refs = _unique_refs(evidence.outcome_ref, evidence.plan_ref)
        return MemoryCandidateBatch(
            customerId=customer_id,
            runId=run_id,
            candidates=(
                MemoryCandidate(
                    entityType="HYPOTHESIS",
                    statement=decision_statement[:2000],
                    uncertainty="MODERATE",
                    epistemicClass="DECISION",
                    sourceRefs=decision_refs,
                ),
                MemoryCandidate(
                    entityType="HYPOTHESIS",
                    statement=observation_statement[:2000],
                    uncertainty=uncertainty,
                    epistemicClass="OBSERVATION",
                    sourceRefs=observation_refs,
                ),
            ),
        )
    if not evidence.visibility_gap or evidence.plan is None or evidence.plan_ref is None:
        raise ValidationError("visibility gap memory candidate requires the pinned plan")
    gaps = ", ".join(evidence.plan.telemetryGaps) or "unknown data component"
    return MemoryCandidateBatch(
        customerId=customer_id,
        runId=run_id,
        candidates=(
            MemoryCandidate(
                entityType="HYPOTHESIS",
                statement=(
                    f"Visibility gap: {gaps} не покрыт approved inventory; "
                    f"охота не выполнялась, run {run_id}."
                )[:2000],
                uncertainty="HIGH",
                epistemicClass="DECISION",
                sourceRefs=(evidence.plan_ref,),
            ),
        ),
    )


def build_s7_documents(
    *, customer_id: uuid.UUID, run_id: uuid.UUID, evidence: S7Evidence
) -> S7Documents:
    """Pure S7 builder used by the orchestrator and by unit tests."""
    try:
        return S7Documents(
            report=build_hunt_report_draft(
                customer_id=customer_id, run_id=run_id, evidence=evidence
            ),
            memory_candidates=build_memory_candidates(
                customer_id=customer_id, run_id=run_id, evidence=evidence
            ),
        )
    except PydanticValidationError as exc:
        raise ValidationError("S7 documents failed contract validation") from exc


def validate_report_refs(
    report: HuntReportDraft, artifacts: Mapping[uuid.UUID, str]
) -> None:
    """Every thesis ref must address an artifact of this run with its exact digest."""
    if report.customerId is None:
        raise ValidationError("report has no tenant")
    for section in report.sections:
        if not section.artifactRefs:
            raise ValidationError("report section has no artifact reference")
        for ref in section.artifactRefs:
            if artifacts.get(ref.artifactId) != ref.digest:
                raise ValidationError("report references an unknown or mismatched artifact")


def validate_candidate_refs(
    batch: MemoryCandidateBatch, artifacts: Mapping[uuid.UUID, str]
) -> None:
    for candidate in batch.candidates:
        for ref in candidate.sourceRefs:
            if artifacts.get(ref.artifactId) != ref.digest:
                raise ValidationError(
                    "memory candidate references an unknown or mismatched artifact"
                )


def render_report_body(report: HuntReportDraft) -> str:
    """Deterministic text body for the draft product revision."""
    lines: list[str] = []
    if report.escalation:
        lines.extend([report.sections[0].body.splitlines()[0], ""])
    lines.extend(
        [
            report.title,
            "",
            f"Status: {report.status}",
            f"Verdict: {report.verdict}",
            f"Escalation: {'yes' if report.escalation else 'no'}",
            f"Coverage confirmed: {'yes' if report.coverage.coverageConfirmed else 'no'}",
            f"Typed outcomes: {', '.join(report.typedOutcomes) or '-'}",
            "",
            report.disclaimer,
            "",
        ]
    )
    for section in report.sections:
        lines.append(f"## {section.heading}")
        lines.append(section.body)
        lines.append(
            "Refs: "
            + ", ".join(
                f"{ref.artifactId}:{ref.digest}" for ref in section.artifactRefs
            )
        )
        lines.append("")
    if report.openQuestions:
        lines.append("## Open questions")
        lines.extend(f"- {question}" for question in report.openQuestions)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def publish_hunt_report(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    run_id: uuid.UUID,
    report: HuntReportDraft,
) -> PublishedHuntReport:
    """Publish the accepted report as a DRAFT HUNT_REPORT product (0 deliveries)."""
    seen: set[tuple[str, str]] = set()
    refs: list[dict[str, str]] = []
    for section in report.sections:
        for ref in section.artifactRefs:
            key = (str(ref.artifactId), ref.digest)
            if key not in seen:
                seen.add(key)
                refs.append({"artifactId": key[0], "digest": key[1]})
    if not refs:
        raise ValidationError("report has no artifact references to publish")
    body = render_report_body(report)
    digest = canonical_digest({"title": report.title, "body": body, "source_refs": refs})
    published = _publish_product(
        session,
        identity,
        customer_id=customer_id,
        harness_run_id=run_id,
        title=report.title,
        body=body,
        source_refs=refs,
        content_digest=digest,
    )
    return PublishedHuntReport(
        product_id=published.product_id,
        revision_id=published.revision_id,
        created=published.created,
        content_digest=published.content_digest,
    )


def memory_proposal(
    candidate: MemoryCandidate,
    *,
    entity_id: uuid.UUID,
    revision_id: uuid.UUID,
    revision_digest: str,
    run_id: uuid.UUID,
) -> MemoryProposal:
    """Map one MemoryCandidate onto the unchanged memory.accept proposal."""
    statement = candidate.statement
    rationale = (
        f"Harness H3 accepted report memory candidate for run {run_id}; "
        "manual review bound to an existing promoted analysis hypothesis revision."
    )[:4000]
    return MemoryProposal(
        entity_ref=MemoryEntityRef(
            type="HYPOTHESIS", entity_id=entity_id, revision_id=revision_id
        ),
        scope_key=f"harness:{run_id}",
        epistemic_class=candidate.epistemicClass,
        source_refs=(
            MemorySourceRef(
                entity="HYPOTHESIS",
                revision_id=revision_id,
                digest=revision_digest,
            ),
        ),
        statement=statement[:4000],
        uncertainty=candidate.uncertainty,
        rationale=rationale,
        expected_revision_id=revision_id,
        links=tuple(
            MemoryLink(
                type=link.type,
                to_id=link.toRecordId,
                to_revision_id=link.toRevisionId,
            )
            for link in candidate.linkCandidates
        ),
    )


def s7_transition() -> RunTransition:
    return StageRegistry.next(
        RunState(status="RUNNING", current_stage="S7"),
        GateResult(gate="S7", outcome="PROPOSED"),
    )


def h3_reason_code(decision: H3Decision, *, deferred: bool = False) -> str:
    if decision == "REJECT":
        return "HUMAN_REJECTED"
    return "MEMORY_CANDIDATE_DEFERRED" if deferred else "HUNT_PUBLISHED"


def h3_transition(decision: H3Decision) -> RunTransition:
    return StageRegistry.next(
        RunState(status="WAITING_HUMAN", current_stage="H3"),
        GateResult(gate="H3", outcome=decision),
    )


def h3_gate_details(
    *,
    artifact_id: uuid.UUID,
    artifact_digest: str,
    expected_revision_id: uuid.UUID,
    decision: H3Decision,
    round_number: int,
    memory_total: int,
    memory_record_ids: Sequence[uuid.UUID] = (),
    memory_deferred: bool = False,
    product_id: uuid.UUID | None = None,
    product_revision_id: uuid.UUID | None = None,
    feedback_ids: Sequence[uuid.UUID] = (),
    note: str | None = None,
    edited_statement: str | None = None,
) -> dict[str, Any]:
    return {
        "expectedArtifactDigest": artifact_digest,
        "expectedArtifactId": str(artifact_id),
        "expectedRevisionId": str(expected_revision_id),
        "decision": decision,
        "round": round_number,
        "memoryCandidatesTotal": memory_total,
        "memoryAccepted": len(memory_record_ids),
        "memoryDeferred": memory_deferred,
        "memoryRecordIds": [str(item) for item in memory_record_ids],
        "productId": str(product_id) if product_id is not None else None,
        "productRevisionId": (
            str(product_revision_id) if product_revision_id is not None else None
        ),
        "feedbackIds": [str(item) for item in feedback_ids],
        "note": bounded_note(note),
        "noteDigest": normalize_note_digest(note),
        "editedStatementDigest": normalize_note_digest(edited_statement),
    }


__all__ = [
    "ESCALATION_FIRST_LINE",
    "PublishedHuntReport",
    "ReportCard",
    "S7Documents",
    "S7Evidence",
    "build_hunt_report_draft",
    "build_memory_candidates",
    "build_s7_documents",
    "h3_gate_details",
    "h3_reason_code",
    "h3_transition",
    "memory_proposal",
    "publish_hunt_report",
    "render_report_body",
    "s7_transition",
    "validate_candidate_refs",
    "validate_report_refs",
]
