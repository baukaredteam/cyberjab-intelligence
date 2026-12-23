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
    HypothesisProposalBatch,
    PlanRequirement,
    PlanStory,
    PlanWindow,
    RunContext,
    Scope,
)
from app.modules.harness.stages.common import normalize_token
from app.modules.hunting.aql_static_check import ClosedFieldSchema, closed_schema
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
    retention_days = inventory_retention_days(inventory_content)
    retention_bound = now - timedelta(days=retention_days)
    start = max(now - timedelta(days=PLAN_WINDOW_DAYS), retention_bound)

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
    stories = tuple(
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
    covered = ", ".join(req.dataComponent for req in requirements if req.available)
    validation_plan = (
        f"Confirm telemetry coverage for: {covered or 'none'}. "
        "For each story confirm whether the expected malicious behavior was "
        "observed and whether matching events are explained by the expected "
        "benign activity. A hypothesis is refuted only when planned coverage is "
        "confirmed and no true-positive or undetermined hits remain."
    )[:2000]
    question = " ".join(intel_question.split())[:2000] or (
        "What behavior described in the pinned report should be hunted in the "
        "customer telemetry?"
    )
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
        window=PlanWindow(start=start, end=now, retentionBound=retention_bound),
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


__all__ = [
    "AVAILABLE_STATUS_CODES",
    "DEFAULT_RETENTION_DAYS",
    "PLAN_WINDOW_DAYS",
    "PinnedFieldSchema",
    "build_hunt_plan",
    "component_available",
    "inventory_field_schema",
    "inventory_retention_days",
]
