"""S3 Hunt Planner: deterministic feasibility over the pinned approved inventory.

The planner is code only: no model, no network, no database read. Its inputs
are the S2 artifact reference, the verified proposals, the pinned inventory
content and the pinned RunContext. Feasibility is derived from the inventory
revision pinned at S0; a newer current revision never influences the plan.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.modules.harness.contracts import (
    ArtifactRef,
    HuntPlan,
    HuntPlanV2,
    HypothesisProposalBatch,
    HypothesisProposalV2,
    PlanRequirement,
    PlanRequirementV2,
    PlanStory,
    PlanWindow,
    RunContext,
    Scope,
    StageArtifactInvalid,
)
from app.modules.harness.hypothesis_evaluation import (
    V2PlanSpec,
    plan_v2_requirements,
)
from app.modules.harness.stages.common import normalize_token
from app.modules.hunting.aql_static_check import ClosedFieldSchema, closed_schema
from app.modules.hunting.hypothesis_assessment import HypothesisAssessment
from app.modules.hunting.log_onboarding import HuntFieldOut, HuntLogStructureOut

DEFAULT_RETENTION_DAYS = 90
PLAN_WINDOW_DAYS = 7
AVAILABLE_STATUS_CODES = frozenset({"source_sampled", "verified"})
_FIELD_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,119}$")
_INT_FIELDS = frozenset({"eventid", "eventcode", "port", "count", "size", "bytes"})

FieldType = Literal[
    "ip", "int", "long", "keyword", "text", "boolean", "timestamp", "enum"
]


@dataclass(frozen=True)
class PinnedFieldSchema:
    """Closed schema plus the structure view built from one pinned inventory."""

    structure: HuntLogStructureOut
    closed: ClosedFieldSchema


def inventory_retention_days(content: Mapping[str, Any]) -> int:
    """Retention days from the pinned inventory content; bounded fallback 90."""
    raw = content.get("retentionDays")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return DEFAULT_RETENTION_DAYS
    if raw < 1 or raw > 3650:
        return DEFAULT_RETENTION_DAYS
    return raw


def _inventory_entries(
    content: Mapping[str, Any], sections: Sequence[str] = ("siem", "log_sources")
) -> list[tuple[str, str, str, str]]:
    entries: list[tuple[str, str, str, str]] = []
    for section in sections:
        raw_items = content.get(section)
        if not isinstance(raw_items, Sequence) or isinstance(raw_items, (str, bytes)):
            continue
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            name = item.get("name")
            scope = item.get("scope")
            source = item.get("source")
            status = item.get("status_code")
            if all(isinstance(value, str) for value in (name, scope, source, status)):
                entries.append((str(name), str(scope), str(source), str(status)))
    return entries


def component_available(
    content: Mapping[str, Any], component: str
) -> tuple[bool, str]:
    """Whether the pinned inventory holds sampled/verified data for a component."""
    target = normalize_token(component)
    if not target:
        return False, "NONE"
    matches: list[tuple[str, str, str]] = []
    for name, scope, source, status in _inventory_entries(content):
        if target not in {normalize_token(name), normalize_token(source)}:
            continue
        if status in AVAILABLE_STATUS_CODES:
            matches.append((source, name, scope))
    if not matches:
        return False, "NONE"
    source, _name, _scope = sorted(matches)[0]
    return True, source[:200]


def _plan_window(now: datetime, inventory_content: Mapping[str, Any]) -> PlanWindow:
    retention_days = inventory_retention_days(inventory_content)
    retention_bound = now - timedelta(days=retention_days)
    start = max(now - timedelta(days=PLAN_WINDOW_DAYS), retention_bound)
    return PlanWindow(start=start, end=now, retentionBound=retention_bound)


def _plan_stories(batch: HypothesisProposalBatch) -> tuple[PlanStory, ...]:
    return tuple(
        PlanStory(
            id=f"story-{index + 1}",
            techniqueId=proposal.techniqueId,
            proposalContentDigest=proposal.contentDigest,
            methodology=(
                "Review matching AQL results in the planned window for "
                f"{proposal.techniqueId} on {proposal.logSourceType}, then confirm "
                "or refute the expected malicious behavior against the expected "
                "benign activity."
            )[:2000],
            expectedMalicious=proposal.expectedMalicious,
            expectedBenign=proposal.expectedBenign,
        )
        for index, proposal in enumerate(batch.proposals)
    )


def _plan_validation_plan(
    requirements: Sequence[PlanRequirement | PlanRequirementV2],
) -> str:
    covered = ", ".join(req.dataComponent for req in requirements if req.available)
    return (
        f"Confirm telemetry coverage for: {covered or 'none'}. "
        "For each story confirm whether the expected malicious behavior was "
        "observed and whether matching events are explained by the expected "
        "benign activity. A hypothesis is refuted only when planned coverage is "
        "confirmed and no true-positive or undetermined hits remain."
    )[:2000]


def _plan_question(intel_question: str) -> str:
    return " ".join(intel_question.split())[:2000] or (
        "What behavior described in the pinned report should be hunted in the "
        "customer telemetry?"
    )


def build_hunt_plan(
    context: RunContext,
    batch_artifact: Mapping[str, Any],
    batch: HypothesisProposalBatch,
    inventory_content: Mapping[str, Any],
    *,
    intel_question: str,
    clock: Callable[[], datetime] | None = None,
    rework_round: int = 0,
    review_note: str | None = None,
) -> HuntPlan:
    """Build the S3 plan from proposals and the pinned approved inventory."""
    now = (clock or (lambda: datetime.now(UTC)))()
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    window = _plan_window(now, inventory_content)

    components = sorted({proposal.logSourceType for proposal in batch.proposals})
    requirements: list[PlanRequirement] = []
    for component in components:
        available, source = component_available(inventory_content, component)
        requirements.append(
            PlanRequirement(
                dataComponent=component[:200],
                available=available,
                source=source,
            )
        )
    gaps = tuple(
        sorted(req.dataComponent for req in requirements if not req.available)
    )
    available_count = sum(1 for req in requirements if req.available)
    stories = _plan_stories(batch)
    stories_complete = all(
        story.expectedMalicious.strip() and story.expectedBenign.strip()
        for story in stories
    )
    if not requirements or available_count == 0 or not stories_complete:
        feasibility: Literal["GO", "CONDITIONAL", "NO-GO"] = "NO-GO"
        conditions: tuple[str, ...] = ()
    elif gaps:
        feasibility = "CONDITIONAL"
        conditions = tuple(
            f"PROVIDE_TELEMETRY:{gap}"[:200] for gap in gaps
        )
    else:
        feasibility = "GO"
        conditions = ()
    validation_plan = _plan_validation_plan(requirements)
    question = _plan_question(intel_question)
    return HuntPlan(
        schemaVersion=1,
        customerId=context.customerId,
        runId=context.runId,
        hypothesisRef=ArtifactRef(
            artifactId=uuid.UUID(str(batch_artifact["id"])),
            digest=str(batch_artifact["digest"]),
        ),
        inventoryRevisionId=context.inventoryRevisionId,
        scope=Scope(
            assets=context.scope.assets,
            segments=context.scope.segments,
            exclusions=context.scope.exclusions,
        ),
        window=window,
        requirements=tuple(requirements),
        telemetryGaps=gaps,
        feasibility=feasibility,
        conditions=conditions,
        stories=stories,
        validationPlan=validation_plan,
        intelQuestion=question,
        reworkRound=rework_round,
        reviewNote=review_note,
    )


def build_hunt_plan_v2(
    context: RunContext,
    batch_artifact: Mapping[str, Any],
    batch: HypothesisProposalBatch,
    inventory_content: Mapping[str, Any],
    *,
    intel_question: str,
    clock: Callable[[], datetime] | None = None,
    rework_round: int = 0,
    review_note: str | None = None,
) -> HuntPlanV2:
    """Build a v2 S3 plan with source-scoped fields from v2 assessments."""
    if batch.schemaVersion != 2:
        raise StageArtifactInvalid("HuntPlanV2 requires a v2 hypothesis batch")
    assessments: list[HypothesisAssessment] = []
    for proposal in batch.proposals:
        if not isinstance(proposal, HypothesisProposalV2):
            raise StageArtifactInvalid("HuntPlanV2 requires v2 proposals")
        assessments.append(proposal.assessment)
    spec: V2PlanSpec = plan_v2_requirements(
        batch.proposals, assessments, inventory_content
    )
    now = (clock or (lambda: datetime.now(UTC)))()
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    window = _plan_window(now, inventory_content)
    stories = _plan_stories(batch)
    stories_complete = all(
        story.expectedMalicious.strip() and story.expectedBenign.strip()
        for story in stories
    )
    feasibility = spec.feasibility
    conditions = spec.conditions
    if not stories_complete:
        feasibility = "NO-GO"
        conditions = ()
    return HuntPlanV2(
        schemaVersion=2,
        customerId=context.customerId,
        runId=context.runId,
        hypothesisRef=ArtifactRef(
            artifactId=uuid.UUID(str(batch_artifact["id"])),
            digest=str(batch_artifact["digest"]),
        ),
        inventoryRevisionId=context.inventoryRevisionId,
        scope=Scope(
            assets=context.scope.assets,
            segments=context.scope.segments,
            exclusions=context.scope.exclusions,
        ),
        window=window,
        requirements=spec.requirements,
        telemetryGaps=spec.telemetryGaps,
        feasibility=feasibility,
        conditions=conditions,
        stories=stories,
        validationPlan=_plan_validation_plan(spec.requirements),
        intelQuestion=_plan_question(intel_question),
        reworkRound=rework_round,
        reviewNote=review_note,
    )


def _infer_field_type(name: str) -> FieldType:
    lowered = name.lower()
    if lowered in _INT_FIELDS:
        return "int"
    if lowered in {"timestamp", "time", "starttime", "endtime"} or lowered.endswith(
        "_time"
    ):
        return "timestamp"
    if lowered == "ip" or lowered.endswith("_ip"):
        return "ip"
    return "keyword"


def inventory_field_schema(
    content: Mapping[str, Any],
    *,
    customer_id: uuid.UUID,
    inventory_revision_id: uuid.UUID,
    inventory_digest: str,
) -> PinnedFieldSchema | None:
    """Closed AQL field schema from the pinned inventory; None when empty."""
    fields: dict[str, HuntFieldOut] = {}
    for item in content.get("fields") or ():
        if not isinstance(item, Mapping):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not _FIELD_NAME.fullmatch(name):
            continue
        folded = name.casefold()
        if folded in fields:
            continue
        fields[folded] = HuntFieldOut(
            name=name,
            type=_infer_field_type(name),
            examples=["***"],
            pii=False,
        )
    if not fields:
        return None
    ordered = [fields[key] for key in sorted(fields)]
    first_source = sorted(
        {
            (str(item.get("name")), str(item.get("source")))
            for item in content.get("log_sources") or ()
            if isinstance(item, Mapping)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("source"), str)
        }
    )
    log_source_type = first_source[0][0] if first_source else "approved_inventory"
    product = first_source[0][1] if first_source else "approved_inventory"
    structure = HuntLogStructureOut(
        uploadId=uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"harness-inventory-upload:{customer_id}:{inventory_revision_id}",
        ),
        threadId=uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"harness-inventory-thread:{customer_id}:{inventory_revision_id}",
        ),
        customerId=customer_id,
        logSourceType=log_source_type[:120],
        sourceCategory="approved_inventory",
        product=product[:120],
        detectedFormat="inventory",
        eventNames=[],
        fields=ordered,
        sourceDigest=inventory_digest,
        redactionConfirmed=True,
        status="ACCEPTED",
    )
    try:
        schema = closed_schema(structure)
    except Exception:
        return None
    return PinnedFieldSchema(structure=structure, closed=schema)


_FIELD_STATUS_CODES = AVAILABLE_STATUS_CODES | frozenset({"sampled"})


def source_scoped_inventory_field_schema(
    content: Mapping[str, Any],
    *,
    source: str,
    aliases: Sequence[str] = (),
    customer_id: uuid.UUID,
    inventory_revision_id: uuid.UUID,
    inventory_digest: str,
) -> PinnedFieldSchema | None:
    """Closed AQL field schema for one source and its approved aliases."""
    allowed = {normalize_token(source)}
    allowed.update(normalize_token(alias) for alias in aliases)
    allowed.discard("")
    fields: dict[str, str] = {}
    for item in content.get("fields") or ():
        if not isinstance(item, Mapping):
            continue
        if item.get("status_code") not in _FIELD_STATUS_CODES:
            continue
        name = item.get("name")
        if not isinstance(name, str) or not _FIELD_NAME.fullmatch(name):
            continue
        scope = item.get("scope")
        item_source = item.get("source")
        tokens = {
            normalize_token(value)
            for value in (scope, item_source)
            if isinstance(value, str)
        }
        if not tokens & allowed:
            continue
        folded = name.casefold()
        if folded in fields and fields[folded] <= name:
            continue
        fields[folded] = name
    if not fields:
        return None
    ordered = [
        HuntFieldOut(
            name=fields[key],
            type=_infer_field_type(fields[key]),
            examples=["***"],
            pii=False,
        )
        for key in sorted(fields)
    ]
    structure = HuntLogStructureOut(
        uploadId=uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"harness-inventory-upload:{customer_id}:{inventory_revision_id}:{source}",
        ),
        threadId=uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"harness-inventory-thread:{customer_id}:{inventory_revision_id}:{source}",
        ),
        customerId=customer_id,
        logSourceType=source[:120],
        sourceCategory="approved_inventory",
        product=source[:120],
        detectedFormat="inventory",
        eventNames=[],
        fields=ordered,
        sourceDigest=inventory_digest,
        redactionConfirmed=True,
        status="ACCEPTED",
    )
    try:
        schema = closed_schema(structure)
    except Exception:
        return None
    return PinnedFieldSchema(structure=structure, closed=schema)


__all__ = [
    "AVAILABLE_STATUS_CODES",
    "DEFAULT_RETENTION_DAYS",
    "PLAN_WINDOW_DAYS",
    "PinnedFieldSchema",
    "build_hunt_plan",
    "build_hunt_plan_v2",
    "component_available",
    "inventory_field_schema",
    "inventory_retention_days",
    "source_scoped_inventory_field_schema",
]
