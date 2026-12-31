"""S4 Query Builder: deterministic Sigma/Splunk-to-AQL drafts, no execution.

Every story of the S3 plan yields one QueryDraft. Drafts are transpiled by the
existing deterministic ``sigma_aql`` module against the closed schema built
from the pinned approved inventory revision; no model is called and no query
is sent anywhere. A draft that fails the static check stays visibly FAIL and
can never enter a composed card.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from typing import Any, Literal

from app.modules.harness.contracts import (
    ArtifactRef,
    HuntPlan,
    HuntPlanV2,
    QueryDraft,
    QueryDraftBatch,
    RunContext,
)
from app.modules.harness.stages.planner import PinnedFieldSchema
from app.modules.hunting.aql_static_check import static_check_aql
from app.modules.hunting.contracts import HuntAqlDraft, HuntFieldMapping
from app.modules.hunting.sigma_aql import (
    SKELETON_QUERY,
    transpile_sigma_to_aql,
    transpile_splunk_to_aql,
)
from app.modules.intel.report_link import ReportQueryAttachment

MAX_CHECK_DETAILS = 50
MAX_CHECK_DETAIL_LENGTH = 500


def query_digest(query: str) -> str:
    """Stable sha256 of the exact AQL query text."""
    return hashlib.sha256(query.encode("utf-8")).hexdigest()


def _check_details(details: tuple[str, ...]) -> tuple[str, ...]:
    ordered = tuple(dict.fromkeys(item[:MAX_CHECK_DETAIL_LENGTH] for item in details))
    return ordered[:MAX_CHECK_DETAILS]


def _failed_draft(
    *,
    context: RunContext,
    plan: HuntPlan | HuntPlanV2,
    story_id: str,
    detail: str,
) -> QueryDraft:
    return QueryDraft(
        schemaVersion=1,
        customerId=context.customerId,
        runId=context.runId,
        storyId=story_id,
        dialect="AQL",
        query=SKELETON_QUERY,
        mapping=(),
        staticCheck="FAIL",
        checkDetails=(detail,),
        inventoryRevisionId=plan.inventoryRevisionId,
        queryDigest=query_digest(SKELETON_QUERY),
    )


def _draft_from_hunt_draft(
    *,
    context: RunContext,
    plan: HuntPlan | HuntPlanV2,
    story_id: str,
    draft: HuntAqlDraft,
    field_schema: PinnedFieldSchema,
) -> QueryDraft:
    recheck = static_check_aql(draft.query, field_schema.closed)
    status: Literal["PASS", "FAIL"] = (
        "PASS" if draft.staticCheck == "PASS" and recheck.status == "PASS" else "FAIL"
    )
    if status == "PASS":
        details: tuple[str, ...] = ()
    else:
        details = _check_details(
            tuple(recheck.errors)
            or tuple(f"field not in inventory: {name}" for name in recheck.unknownFields)
            or ("STATIC_CHECK_FAILED",)
        )
    mapping: tuple[HuntFieldMapping, ...] = tuple(draft.mapping)
    return QueryDraft(
        schemaVersion=1,
        customerId=context.customerId,
        runId=context.runId,
        storyId=story_id,
        dialect="AQL",
        query=draft.query,
        mapping=mapping,
        staticCheck=status,
        checkDetails=details,
        inventoryRevisionId=plan.inventoryRevisionId,
        queryDigest=query_digest(draft.query),
    )


def _drafts_for_story(
    *,
    context: RunContext,
    plan: HuntPlan | HuntPlanV2,
    story_id: str,
    attachments: ReportQueryAttachment,
    field_schema: PinnedFieldSchema | None,
) -> QueryDraft:
    candidates: list[tuple[str, str]] = []
    candidates.extend(("sigma", query) for query in attachments.sigma)
    candidates.extend(("splunk", query) for query in attachments.splunk)
    if field_schema is None:
        return _failed_draft(
            context=context,
            plan=plan,
            story_id=story_id,
            detail="NO_APPROVED_INVENTORY_FIELDS",
        )
    if not candidates:
        return _failed_draft(
            context=context,
            plan=plan,
            story_id=story_id,
            detail="NO_QUERY_ATTACHMENT",
        )
    first_fail: QueryDraft | None = None
    for kind, text in candidates:
        if kind == "sigma":
            draft = transpile_sigma_to_aql(
                text,
                structure=field_schema.structure,
                schema=field_schema.closed,
                model=None,
                context=None,
            )
        else:
            draft = transpile_splunk_to_aql(
                text,
                structure=field_schema.structure,
                schema=field_schema.closed,
                model=None,
                context=None,
            )
        candidate = _draft_from_hunt_draft(
            context=context,
            plan=plan,
            story_id=story_id,
            draft=draft,
            field_schema=field_schema,
        )
        if candidate.staticCheck == "PASS":
            return candidate
        if first_fail is None:
            first_fail = candidate
    assert first_fail is not None
    return first_fail


def build_query_draft_batch(
    context: RunContext,
    plan: HuntPlan | HuntPlanV2,
    *,
    plan_artifact: dict[str, Any],
    attachments: ReportQueryAttachment,
    field_schema: PinnedFieldSchema | None,
    field_schemas: Mapping[str, PinnedFieldSchema | None] | None = None,
    rework_round: int = 0,
    review_note: str | None = None,
) -> QueryDraftBatch:
    """Build one statically checked draft per story; never executes AQL."""
    if plan.customerId != context.customerId or plan.runId != context.runId:
        raise ValueError("HuntPlan does not belong to the pinned RunContext")
    drafts = tuple(
        _drafts_for_story(
            context=context,
            plan=plan,
            story_id=story.id,
            attachments=attachments,
            field_schema=(
                field_schema if field_schemas is None else field_schemas.get(story.id)
            ),
        )
        for story in plan.stories
    )
    return QueryDraftBatch(
        schemaVersion=1,
        customerId=context.customerId,
        runId=context.runId,
        planRef=ArtifactRef(
            artifactId=uuid.UUID(str(plan_artifact["id"])),
            digest=str(plan_artifact["digest"]),
        ),
        drafts=drafts,
        reworkRound=rework_round,
        reviewNote=review_note,
    )


__all__ = ["build_query_draft_batch", "query_digest"]
