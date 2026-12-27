"""S3 HuntPlan, S4 QueryDraft, G3/G4 and the H1 human gate.

Feasibility is computed only from the pinned approved inventory, and every AQL
draft is statically checked only against the closed schema built from that
same pinned inventory revision. A FAIL draft never enters a card; G4 allows a
single rework and then parks the run as NO_GO. H1 is a REVIEWER-only decision
(never the artifact author) wired to the review service and its append-only
definers for ACCEPT/REJECT, and to a bounded revision chain for
REQUEST_CHANGES. No code in this path calls a network provider or executes AQL.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import uuid
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ValidationError as AppValidationError
from app.main import create_app
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    H1DecisionRequest,
    HarnessAdvanceBlocked,
    HarnessSelfReviewDenied,
    HuntCardView,
    HuntPlan,
    HypothesisProposalBatch,
    PlanStory,
    PlanWindow,
    QueryDraftBatch,
    RunContext,
    Scope,
    TriggerRef,
    digest_body,
    seal_hypothesis_proposal,
    trigger_digest,
)
from app.modules.harness.gates import (
    evaluate_g3,
    evaluate_g4,
    parse_card_view,
    parse_hunt_plan,
    parse_hypothesis_batch,
    parse_query_draft_batch,
)
from app.modules.harness.human_gates import decide_h1
from app.modules.harness.stages.card_composition import (
    assert_not_self_review,
    compose_hunt_card,
)
from app.modules.harness.stages.h1 import (
    MAX_REQUEST_CHANGES_ROUNDS,
    assert_round_allowed,
    h1_gate_details,
)
from app.modules.harness.stages.planner import (
    DEFAULT_RETENTION_DAYS,
    PLAN_WINDOW_DAYS,
    build_hunt_plan,
    inventory_field_schema,
    inventory_retention_days,
)
from app.modules.harness.stages.query import build_query_draft_batch, query_digest
from app.modules.hunting.aql_static_check import static_check_aql
from app.modules.hunting.contracts import HuntAqlDraft, HuntFieldMapping
from app.modules.identity.scope import apply_identity_scope
from app.modules.intel.report_link import ReportQueryAttachment
from tests.conftest import build_settings
from tests.m8_llm_spy import socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0048"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-0000115c0001")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-0000115c0002")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-0000115c0011")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-0000115c0012")
SELF_A = uuid.UUID("00000000-0000-4000-8000-0000115c0013")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-0000115c0014")
REVIEWER_B = uuid.UUID("00000000-0000-4000-8000-0000115c0015")
ROLELESS_A = uuid.UUID("00000000-0000-4000-8000-0000115c0016")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-0000115c0021")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-0000115c0022")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-0000115c0023")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-0000115c0024")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-0000115c0031")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-0000115c0032")
PROFILE_A = uuid.UUID("00000000-0000-4000-8000-0000115c0041")
PROFILE_B = uuid.UUID("00000000-0000-4000-8000-0000115c0042")
INVENTORY_A = uuid.UUID("00000000-0000-4000-8000-0000115c0051")
INVENTORY_B = uuid.UUID("00000000-0000-4000-8000-0000115c0052")
INVENTORY_A_V2 = uuid.UUID("00000000-0000-4000-8000-0000115c0053")
MCP_SOURCE = uuid.UUID("00000000-0000-4000-8000-0000115c0061")
FEED_SOURCE = uuid.UUID("00000000-0000-4000-8000-0000115c0062")
FEED_ITEM = uuid.UUID("00000000-0000-4000-8000-0000115c0063")

DIGEST_A = "a5" * 32
DIGEST_B = "b5" * 32
PROFILE_DIGEST_A = "c5" * 32
PROFILE_DIGEST_B = "c6" * 32
INVENTORY_DIGEST_A = "d5" * 32
INVENTORY_DIGEST_B = "d6" * 32
INVENTORY_DIGEST_A_V2 = "d7" * 32

RUN_ID = uuid.UUID("00000000-0000-4000-8000-0000115c0071")
BATCH_ARTIFACT_ID = uuid.UUID("00000000-0000-4000-8000-0000115c0072")
FIXED_NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)

TECHNIQUE = "T1059.001"
TECHNIQUE_SECOND = "T1053.005"
INTEL_QUESTION = (
    "What behavior described in the pinned report should be hunted in the "
    "customer telemetry?"
)
REPORT_BODY = (
    "SYNTHETIC_REPORT_BODY_ The actor exploited a public-facing gateway. "
    "The loader executes PowerShell commands via technique T1059.001 on Windows hosts. "
    "Persistence uses a scheduled task via technique T1053.005 on Windows hosts."
)
REPORT_BODY_B = (
    "SYNTHETIC_REPORT_B_BODY_ An actor used PowerShell commands via technique "
    "T1059.001 on Windows hosts."
)
EVIDENCE_SENTENCE = (
    "The loader executes PowerShell commands via technique T1059.001 on Windows hosts."
)
SIGMA_RULE = (
    "title: PowerShell process creation\n"
    "detection:\n"
    "  selection:\n"
    "    CommandLine|contains: powershell\n"
    "    Image|endswith: svchost\n"
    "  condition: selection\n"
)
PINNED_SIGMA_RULE = (
    "title: Field that only exists in the newer inventory\n"
    "detection:\n"
    "  selection:\n"
    "    NewField: value\n"
    "    CommandLine|contains: powershell\n"
    "  condition: selection\n"
)
BUDGET = {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 60, "maxStages": 20}
REPORT_REF = {
    "reportId": str(REPORT_A),
    "reportRevisionId": str(REVISION_A),
    "reportDigest": DIGEST_A,
}
REPORT_REF_B = {
    "reportId": str(REPORT_B),
    "reportRevisionId": str(REVISION_B),
    "reportDigest": DIGEST_B,
}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _inventory(
    *,
    fields: Sequence[str] = ("CommandLine", "Image", "ParentImage"),
    log_sources: Sequence[tuple[str, str]] = (("synthetic-vpn", "verified"),),
    retention_days: int | None = None,
) -> dict[str, Any]:
    content: dict[str, Any] = {
        "siem": [
            {
                "name": "qradar",
                "scope": "customer",
                "source": "qradar",
                "status_code": "verified",
            }
        ],
        "log_sources": [
            {
                "name": name,
                "scope": "customer",
                "source": "synthetic-vpn",
                "status_code": status,
            }
            for name, status in log_sources
        ],
        "fields": [
            {
                "name": name,
                "scope": "customer",
                "source": "synthetic-vpn",
                "status_code": "verified",
                "gap_reason": None,
                "last_validated_at": "2026-12-01T00:00:00+00:00",
            }
            for name in fields
        ],
    }
    if retention_days is not None:
        content["retentionDays"] = retention_days
    return content


def _context(
    *,
    customer_id: uuid.UUID = CUSTOMER_A,
    run_id: uuid.UUID = RUN_ID,
) -> RunContext:
    ref = TriggerRef.model_validate(REPORT_REF)
    is_a = customer_id == CUSTOMER_A
    return RunContext.model_validate(
        {
            "schemaVersion": 1,
            "customerId": str(customer_id),
            "runId": str(run_id),
            "trigger": {
                "kind": "REPORT_REVISION",
                "ref": ref.model_dump(mode="json"),
                "triggerDigest": trigger_digest(ref),
            },
            "reportId": str(REPORT_A),
            "reportRevisionId": str(REVISION_A),
            "reportDigest": DIGEST_A,
            "profileRevisionId": str(PROFILE_A if is_a else PROFILE_B),
            "profileDigest": PROFILE_DIGEST_A if is_a else PROFILE_DIGEST_B,
            "inventoryRevisionId": str(INVENTORY_A if is_a else INVENTORY_B),
            "inventoryDigest": INVENTORY_DIGEST_A if is_a else INVENTORY_DIGEST_B,
            "relevance": {
                "outcome": "MATCH",
                "ruleVersion": "relevance-v1",
                "factors": [
                    "geography:MATCH",
                    "platform:MATCH",
                    "sector:MATCH",
                    "siem_inventory:UNKNOWN",
                ],
            },
            "scope": {
                "assets": ["asset-a"],
                "segments": ["segment-a"],
                "exclusions": [],
            },
            "budget": dict(BUDGET),
            "stageSetVersion": STAGE_SET_VERSION,
        }
    )


def _proposal(
    technique: str = TECHNIQUE,
    *,
    log_source: str = "synthetic_vpn",
    run_id: uuid.UUID = RUN_ID,
) -> Any:
    return seal_hypothesis_proposal(
        {
            "schemaVersion": 1,
            "customerId": str(CUSTOMER_A),
            "runId": str(run_id),
            "reportId": str(REPORT_A),
            "reportRevisionId": str(REVISION_A),
            "reportDigest": DIGEST_A,
            "statement": (
                f"Code-verified hypothesis for {technique} observed in the pinned report."
            ),
            "techniqueId": technique,
            "logSourceType": log_source,
            "evidence": [
                {
                    "quote": EVIDENCE_SENTENCE,
                    "reportRevisionId": str(REVISION_A),
                    "reportDigest": DIGEST_A,
                    "verified": True,
                }
            ],
            "alternatives": ["Benign administrative activity with the same command line."],
            "expectedMalicious": (
                "Unapproved PowerShell execution inconsistent with the administrative baseline."
            ),
            "expectedBenign": "Authorized administration or security tooling using PowerShell.",
            "disproofCriterion": (
                "No matching telemetry in the planned window with confirmed coverage."
            ),
            "admiraltyProposal": {
                "sourceReliability": None,
                "informationCredibility": None,
                "confidence": "LOW",
            },
            "rubric": {
                "score": 13,
                "dimensions": {
                    "Specificity": 3,
                    "Testability": 3,
                    "Falsifiability": 3,
                    "Relevance": 2,
                    "PyramidLevel": 2,
                },
                "reasons": ["Deterministic workflow rubric."],
                "convention": "WORKFLOW_NOT_PROBABILITY",
            },
        }
    )


def _batch(*proposals: Any) -> HypothesisProposalBatch:
    return HypothesisProposalBatch(
        schemaVersion=1,
        customerId=CUSTOMER_A,
        runId=RUN_ID,
        proposals=proposals or (_proposal(TECHNIQUE), _proposal(TECHNIQUE_SECOND)),
    )


def _artifact(
    artifact_type: str,
    stage: str,
    model: Any,
    *,
    artifact_id: uuid.UUID | None = None,
    customer_id: uuid.UUID = CUSTOMER_A,
    run_id: uuid.UUID = RUN_ID,
) -> dict[str, Any]:
    body = model.model_dump(mode="json")
    return {
        "id": str(artifact_id or uuid.uuid4()),
        "artifact_type": artifact_type,
        "stage": stage,
        "customer_id": customer_id,
        "run_id": run_id,
        "body": body,
        "digest": digest_body(body),
    }


def _run() -> dict[str, Any]:
    return {"id": RUN_ID, "customer_id": CUSTOMER_A}


def _plan_inputs(
    *,
    proposals: Sequence[Any] | None = None,
    inventory: Mapping[str, Any] | None = None,
    now: datetime = FIXED_NOW,
) -> tuple[HypothesisProposalBatch, dict[str, Any], HuntPlan, dict[str, Any]]:
    batch = _batch(*(proposals or (_proposal(TECHNIQUE), _proposal(TECHNIQUE_SECOND))))
    batch_artifact = _artifact(
        "HYPOTHESIS_PROPOSAL",
        "S2",
        batch,
        artifact_id=BATCH_ARTIFACT_ID,
    )
    content = _inventory() if inventory is None else dict(inventory)
    plan = build_hunt_plan(
        _context(),
        batch_artifact,
        batch,
        content,
        intel_question=INTEL_QUESTION,
        clock=lambda: now,
    )
    plan_artifact = _artifact("HUNT_PLAN", "S3", plan)
    return batch, batch_artifact, plan, plan_artifact


def _pinned_schema(
    content: Mapping[str, Any] | None = None,
):
    return inventory_field_schema(
        _inventory() if content is None else content,
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_A,
        inventory_digest=INVENTORY_DIGEST_A,
    )


def _drafts(
    *,
    sigma: str = SIGMA_RULE,
    content: Mapping[str, Any] | None = None,
    plan: HuntPlan | None = None,
    plan_artifact: Mapping[str, Any] | None = None,
    batch: HypothesisProposalBatch | None = None,
) -> QueryDraftBatch:
    if plan is None or plan_artifact is None or batch is None:
        batch, _batch_artifact, plan, plan_artifact = _plan_inputs(
            inventory=content
        )
    schema = _pinned_schema(content)
    assert schema is not None
    return build_query_draft_batch(
        _context(),
        plan,
        plan_artifact=plan_artifact,
        attachments=ReportQueryAttachment(sigma=(sigma,)),
        field_schema=schema,
    )


def _reject(cls: type[BaseException], **kwargs: Any) -> BaseException:
    try:
        cls(**kwargs)
    except cls as exc:
        return exc
    raise AssertionError(f"{cls.__name__} did not fail")


def test_planner_uses_pinned_inventory_for_go_conditional_and_no_go() -> None:
    with socket_guard():
        _batch_obj, _batch_artifact, go_plan, go_artifact = _plan_inputs()
        conditional_batch = _batch(
            _proposal(TECHNIQUE, log_source="synthetic_vpn"),
            _proposal(TECHNIQUE_SECOND, log_source="second_source"),
        )
        conditional = build_hunt_plan(
            _context(),
            _artifact(
                "HYPOTHESIS_PROPOSAL", "S2", conditional_batch, artifact_id=BATCH_ARTIFACT_ID
            ),
            conditional_batch,
            _inventory(),
            intel_question=INTEL_QUESTION,
            clock=lambda: FIXED_NOW,
        )
        no_go_batch = _batch(_proposal(TECHNIQUE))
        no_go = build_hunt_plan(
            _context(),
            _artifact(
                "HYPOTHESIS_PROPOSAL", "S2", no_go_batch, artifact_id=BATCH_ARTIFACT_ID
            ),
            no_go_batch,
            {"siem": [], "log_sources": [], "fields": []},
            intel_question=INTEL_QUESTION,
            clock=lambda: FIXED_NOW,
        )
        declared = build_hunt_plan(
            _context(),
            _artifact(
                "HYPOTHESIS_PROPOSAL",
                "S2",
                no_go_batch,
                artifact_id=BATCH_ARTIFACT_ID,
            ),
            no_go_batch,
            _inventory(log_sources=(("synthetic-vpn", "declared"),)),
            intel_question=INTEL_QUESTION,
            clock=lambda: FIXED_NOW,
        )

    assert go_plan.feasibility == "GO"
    assert go_plan.telemetryGaps == ()
    assert go_plan.conditions == ()
    assert len(go_plan.stories) == 2
    for story in go_plan.stories:
        assert story.expectedMalicious.strip()
        assert story.expectedBenign.strip()
        assert story.methodology.strip()
        assert story.techniqueId in (TECHNIQUE, TECHNIQUE_SECOND)
    assert [req.dataComponent for req in go_plan.requirements] == ["synthetic_vpn"]
    assert all(req.available for req in go_plan.requirements)
    assert go_plan.hypothesisRef.artifactId == BATCH_ARTIFACT_ID
    assert go_plan.hypothesisRef.digest == parse_hunt_plan(go_artifact).hypothesisRef.digest

    assert conditional.feasibility == "CONDITIONAL"
    assert conditional.telemetryGaps == ("second_source",)
    assert len(conditional.conditions) == 1
    assert [req.available for req in conditional.requirements] == [False, True]

    assert no_go.feasibility == "NO-GO"
    assert no_go.telemetryGaps == ("synthetic_vpn",)
    assert no_go.requirements[0].available is False
    assert declared.feasibility == "NO-GO"
    assert declared.telemetryGaps == ("synthetic_vpn",)


def test_planner_window_never_exceeds_pinned_retention() -> None:
    default_inventory = _inventory(retention_days=None)
    short_inventory = _inventory(retention_days=3)
    assert inventory_retention_days(default_inventory) == DEFAULT_RETENTION_DAYS
    assert inventory_retention_days(short_inventory) == 3
    assert inventory_retention_days({"retentionDays": 0}) == DEFAULT_RETENTION_DAYS
    assert inventory_retention_days({"retentionDays": True}) == DEFAULT_RETENTION_DAYS

    _batch_obj, _batch_artifact, default_plan, _ = _plan_inputs()
    _batch_obj, _batch_artifact, short_plan, _ = _plan_inputs(inventory=short_inventory)
    assert PLAN_WINDOW_DAYS == 7
    assert default_plan.window.end == FIXED_NOW
    assert default_plan.window.start == FIXED_NOW - timedelta(days=PLAN_WINDOW_DAYS)
    assert default_plan.window.retentionBound == FIXED_NOW - timedelta(days=90)
    assert short_plan.window.end == FIXED_NOW
    assert short_plan.window.start == FIXED_NOW - timedelta(days=3)
    assert short_plan.window.retentionBound == FIXED_NOW - timedelta(days=3)
    for plan in (default_plan, short_plan):
        assert plan.window.start >= plan.window.retentionBound
        assert plan.window.end > plan.window.start


def test_g3_reports_no_go_visibility_gap_and_rejects_tampered_plans() -> None:
    batch, _batch_artifact, plan, plan_artifact = _plan_inputs()
    context = _context()
    ok = evaluate_g3(
        _run(),
        plan_artifact,
        inventory_content=_inventory(),
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert (ok.gate, ok.outcome, ok.reason_code) == ("G3", "GO", "FEASIBILITY_OK")
    assert ok.details["visibilityGap"] is False

    no_go_batch = _batch(_proposal(TECHNIQUE))
    no_go_artifact = _artifact(
        "HYPOTHESIS_PROPOSAL", "S2", no_go_batch, artifact_id=BATCH_ARTIFACT_ID
    )
    no_go_plan = build_hunt_plan(
        context,
        no_go_artifact,
        no_go_batch,
        {"siem": [], "log_sources": [], "fields": []},
        intel_question=INTEL_QUESTION,
        clock=lambda: FIXED_NOW,
    )
    no_go_eval = evaluate_g3(
        _run(),
        _artifact("HUNT_PLAN", "S3", no_go_plan),
        inventory_content={"siem": [], "log_sources": [], "fields": []},
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert (no_go_eval.outcome, no_go_eval.reason_code) == ("NO_GO", "TELEMETRY_GAP")
    assert no_go_eval.details["visibilityGap"] is True
    assert no_go_eval.details["typedOutcome"] == "VISIBILITY_GAP"
    assert no_go_eval.details["telemetryGaps"] == ["synthetic_vpn"]

    conditional_batch = _batch(
        _proposal(TECHNIQUE, log_source="synthetic_vpn"),
        _proposal(TECHNIQUE_SECOND, log_source="second_source"),
    )
    conditional_plan = build_hunt_plan(
        context,
        _artifact(
            "HYPOTHESIS_PROPOSAL",
            "S2",
            conditional_batch,
            artifact_id=BATCH_ARTIFACT_ID,
        ),
        conditional_batch,
        _inventory(),
        intel_question=INTEL_QUESTION,
        clock=lambda: FIXED_NOW,
    )
    conditional_eval = evaluate_g3(
        _run(),
        _artifact("HUNT_PLAN", "S3", conditional_plan),
        inventory_content=_inventory(),
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert (conditional_eval.outcome, conditional_eval.reason_code) == (
        "CONDITIONAL",
        "TELEMETRY_GAP",
    )
    assert conditional_eval.details["visibilityGap"] is False
    missing_condition = conditional_plan.model_copy(update={"conditions": ()})
    condition_eval = evaluate_g3(
        _run(),
        _artifact("HUNT_PLAN", "S3", missing_condition),
        inventory_content=_inventory(),
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert condition_eval.outcome == "NO_GO"
    assert "CONDITIONS_MISMATCH" in condition_eval.details["failures"]

    over_retention = plan.model_copy(
        update={
            "window": PlanWindow(
                start=FIXED_NOW - timedelta(days=40),
                end=FIXED_NOW,
                retentionBound=FIXED_NOW - timedelta(days=30),
            )
        }
    )
    window_eval = evaluate_g3(
        _run(),
        _artifact("HUNT_PLAN", "S3", over_retention),
        inventory_content=_inventory(retention_days=30),
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert (window_eval.outcome, window_eval.reason_code) == (
        "NO_GO",
        "WINDOW_EXCEEDS_RETENTION",
    )
    assert window_eval.details["visibilityGap"] is True

    outside_scope = plan.model_copy(
        update={
            "scope": Scope(assets=("foreign-asset",), segments=("segment-a",))
        }
    )
    scope_eval = evaluate_g3(
        _run(),
        _artifact("HUNT_PLAN", "S3", outside_scope),
        inventory_content=_inventory(),
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert (scope_eval.outcome, scope_eval.reason_code) == (
        "NO_GO",
        "SCOPE_OUTSIDE_CUSTOMER",
    )

    story = plan.stories[0]
    missing_benign = plan.model_copy(
        update={
            "stories": (
                PlanStory(
                    id=story.id,
                    techniqueId=story.techniqueId,
                    proposalContentDigest=story.proposalContentDigest,
                    methodology=story.methodology,
                    expectedMalicious=story.expectedMalicious,
                    expectedBenign="   ",
                ),
                *plan.stories[1:],
            )
        }
    )
    story_eval = evaluate_g3(
        _run(),
        _artifact("HUNT_PLAN", "S3", missing_benign),
        inventory_content=_inventory(),
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert (story_eval.outcome, story_eval.reason_code) == (
        "NO_GO",
        "MISSING_EXPECTED_BENIGN",
    )

    claimed_go_with_gap = conditional_plan.model_copy(
        update={"feasibility": "GO", "telemetryGaps": (), "conditions": ()}
    )
    mismatch = evaluate_g3(
        _run(),
        _artifact("HUNT_PLAN", "S3", claimed_go_with_gap),
        inventory_content=_inventory(),
        inventory_revision_id=INVENTORY_A,
        customer_scope=context.scope,
    )
    assert mismatch.outcome == "NO_GO"
    assert "FEASIBILITY_MISMATCH" in mismatch.details["failures"]
    assert batch.proposals


def test_query_drafts_are_deterministic_pinned_and_socket_free() -> None:
    batch, _batch_artifact, plan, plan_artifact = _plan_inputs()
    with socket_guard():
        drafts = _drafts(plan=plan, plan_artifact=plan_artifact, batch=batch)
        again = _drafts(plan=plan, plan_artifact=plan_artifact, batch=batch)
    assert drafts == again
    assert len(drafts.drafts) == 2
    assert str(drafts.planRef.artifactId) == str(plan_artifact["id"])
    for draft in drafts.drafts:
        assert draft.dialect == "AQL"
        assert draft.staticCheck == "PASS"
        assert draft.inventoryRevisionId == INVENTORY_A
        assert draft.query.startswith("SELECT * FROM events WHERE ")
        assert "CommandLine LIKE '%powershell%'" in draft.query
        assert draft.queryDigest == query_digest(draft.query)
        assert draft.checkDetails == ()
        assert draft.mapping
        assert all(row.source == "DETERMINISTIC" for row in draft.mapping)
        assert {row.qradarField for row in draft.mapping} == {"CommandLine", "Image"}
    assert [draft.storyId for draft in drafts.drafts] == [
        story.id for story in plan.stories
    ]


def test_pinned_inventory_not_current_revision_decides_static_check() -> None:
    pinned_content = _inventory()
    current_content = _inventory(fields=("CommandLine", "Image", "ParentImage", "NewField"))
    pinned_schema = _pinned_schema(pinned_content)
    current_schema = _pinned_schema(current_content)
    assert pinned_schema is not None and current_schema is not None

    with socket_guard():
        pinned_drafts = _drafts(sigma=PINNED_SIGMA_RULE, content=pinned_content)
        current_drafts = _drafts(sigma=PINNED_SIGMA_RULE, content=current_content)
        check_current = static_check_aql(
            current_drafts.drafts[0].query, current_schema.closed
        )
        check_pinned_on_current = static_check_aql(
            pinned_drafts.drafts[0].query, current_schema.closed
        )
    assert pinned_drafts.drafts[0].staticCheck == "FAIL"
    assert "NewField" in pinned_drafts.drafts[0].checkDetails[0] or any(
        "NewField" in item for item in pinned_drafts.drafts[0].checkDetails
    )
    assert current_drafts.drafts[0].staticCheck == "PASS"
    assert check_current.status == "PASS"
    # The same query would pass against the newer schema: only the pinned one fails.
    assert check_pinned_on_current.status == "PASS"

    fail_plan_eval = evaluate_g4(
        _run(),
        _artifact("QUERY_DRAFT", "S4", pinned_drafts),
        field_schema=pinned_schema.closed,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=tuple(story.id for story in _plan_inputs()[2].stories),
    )
    assert fail_plan_eval.outcome == "FAIL"
    assert "STATIC_CHECK_FAILED" in fail_plan_eval.details["failures"]
    assert "UNKNOWN_FIELD" in fail_plan_eval.details["failures"]
    assert fail_plan_eval.details["failedStoryIds"]


def test_g4_rejects_fail_drafts_bad_provenance_digest_and_wrong_pin() -> None:
    batch, _batch_artifact, plan, plan_artifact = _plan_inputs()
    drafts = _drafts(plan=plan, plan_artifact=plan_artifact, batch=batch)
    schema = _pinned_schema()
    assert schema is not None
    story_ids = tuple(story.id for story in plan.stories)
    ok = evaluate_g4(
        _run(),
        _artifact("QUERY_DRAFT", "S4", drafts),
        field_schema=schema.closed,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=story_ids,
    )
    assert (ok.gate, ok.outcome, ok.reason_code) == ("G4", "PASS", "QUERY_SAFETY_OK")
    assert ok.details["failedStoryIds"] == []

    first = drafts.drafts[0]
    failed = first.model_copy(
        update={
            "staticCheck": "FAIL",
            "query": "SELECT * FROM events",
            "checkDetails": ("AQL_SYNTAX: expected WHERE",),
            "queryDigest": query_digest("SELECT * FROM events"),
        }
    )
    fail_eval = evaluate_g4(
        _run(),
        _artifact(
            "QUERY_DRAFT",
            "S4",
            drafts.model_copy(update={"drafts": (failed, *drafts.drafts[1:])}),
        ),
        field_schema=schema.closed,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=story_ids,
    )
    assert fail_eval.outcome == "FAIL"
    assert fail_eval.reason_code == "STATIC_CHECK_FAILED"
    assert fail_eval.details["failedStoryIds"] == [first.storyId]

    bad_mapping = first.model_copy(
        update={
            "mapping": (
                HuntFieldMapping(
                    sigmaField="CommandLine",
                    qradarField="GhostField",
                    source="DETERMINISTIC",
                ),
            )
        }
    )
    mapping_eval = evaluate_g4(
        _run(),
        _artifact(
            "QUERY_DRAFT",
            "S4",
            drafts.model_copy(update={"drafts": (bad_mapping, *drafts.drafts[1:])}),
        ),
        field_schema=schema.closed,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=story_ids,
    )
    assert mapping_eval.outcome == "FAIL"
    assert "MAPPING_PROVENANCE_MISSING" in mapping_eval.details["failures"]

    bad_digest = first.model_copy(update={"queryDigest": "0" * 64})
    digest_eval = evaluate_g4(
        _run(),
        _artifact(
            "QUERY_DRAFT",
            "S4",
            drafts.model_copy(update={"drafts": (bad_digest, *drafts.drafts[1:])}),
        ),
        field_schema=schema.closed,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=story_ids,
    )
    assert digest_eval.outcome == "FAIL"
    assert "QUERY_DIGEST_MISMATCH" in digest_eval.details["failures"]

    wrong_pin = first.model_copy(update={"inventoryRevisionId": INVENTORY_A_V2})
    pin_eval = evaluate_g4(
        _run(),
        _artifact(
            "QUERY_DRAFT",
            "S4",
            drafts.model_copy(update={"drafts": (wrong_pin, *drafts.drafts[1:])}),
        ),
        field_schema=schema.closed,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=story_ids,
    )
    assert pin_eval.outcome == "FAIL"
    assert "INVENTORY_PIN_MISMATCH" in pin_eval.details["failures"]

    no_schema = evaluate_g4(
        _run(),
        _artifact("QUERY_DRAFT", "S4", drafts),
        field_schema=None,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=story_ids,
    )
    assert no_schema.outcome == "FAIL"
    assert "STATIC_CHECK_FAILED" in no_schema.details["failures"]

    partial_batch = drafts.model_copy(update={"drafts": (first,)})
    partial_eval = evaluate_g4(
        _run(),
        _artifact("QUERY_DRAFT", "S4", partial_batch),
        field_schema=schema.closed,
        inventory_revision_id=INVENTORY_A,
        expected_story_ids=story_ids,
    )
    assert partial_eval.outcome == "FAIL"
    assert "MISSING_STORY_DRAFT" in partial_eval.details["failures"]
    assert partial_eval.details["missingStoryIds"] == [story_ids[1]]


def test_hunt_card_is_composed_with_the_real_query_draft_aql() -> None:
    batch, _batch_artifact, plan, plan_artifact = _plan_inputs()
    drafts = _drafts(plan=plan, plan_artifact=plan_artifact, batch=batch)
    draft = drafts.drafts[0]
    story = next(item for item in plan.stories if item.id == draft.storyId)
    proposal = next(
        item
        for item in batch.proposals
        if item.techniqueId == story.techniqueId
        and item.contentDigest == story.proposalContentDigest
    )
    aql = HuntAqlDraft(
        query=draft.query,
        mapping=draft.mapping,
        staticCheck=draft.staticCheck,
        note=(
            f"Static check: {draft.staticCheck}; queryDigest {draft.queryDigest}; "
            "no query was executed."
        ),
    )
    with socket_guard():
        card = compose_hunt_card(proposal, context=_context(), aql_draft=aql)
    assert card.status == "PROPOSED"
    assert card.aqlDraft.query == draft.query
    assert card.aqlDraft.staticCheck == "PASS"
    assert card.aqlDraft.query != "SELECT * FROM events"
    assert draft.query.startswith("SELECT * FROM events WHERE ")
    assert set(card.model_dump(mode="json")) == {
        "id",
        "customerId",
        "reportId",
        "reportDigest",
        "techniqueId",
        "logSourceType",
        "statement",
        "evidence",
        "admiralty",
        "aqlDraft",
        "status",
        "note",
        "linkedCustomerId",
        "linkedAsset",
        "contentDigest",
        "createdAt",
    }
    view = HuntCardView(
        customerId=CUSTOMER_A,
        runId=RUN_ID,
        card=card,
        planRef={"artifactId": str(plan_artifact["id"]), "digest": plan_artifact["digest"]},
        queryRef={"artifactId": str(uuid.uuid4()), "digest": "f" * 64},
    )
    parsed = parse_card_view(_artifact("HUNT_HYPOTHESIS_CARD_VIEW", "S4_VIEW", view))
    assert parsed.card.id == card.id


def test_h1_self_review_round_limit_and_gate_details_are_pure() -> None:
    with pytest.raises(HarnessSelfReviewDenied) as denied:
        assert_not_self_review(reviewer_id=ANALYST_A, author_id=ANALYST_A)
    assert denied.value.status_code == 403
    assert denied.value.reason_code == "SELF_REVIEW"
    assert_not_self_review(reviewer_id=REVIEWER_A, author_id=ANALYST_A)

    assert MAX_REQUEST_CHANGES_ROUNDS == 2
    assert assert_round_allowed([], customer_id=CUSTOMER_A, run_id=RUN_ID) == 1
    one = [{"gate": "H1", "outcome": "REQUEST_CHANGES"}]
    assert assert_round_allowed(one, customer_id=CUSTOMER_A, run_id=RUN_ID) == 2
    two = one * 2
    with pytest.raises(HarnessAdvanceBlocked) as limit:
        assert_round_allowed(two, customer_id=CUSTOMER_A, run_id=RUN_ID)
    assert limit.value.reason_code == "REVIEW_ROUND_LIMIT"

    details = h1_gate_details(
        artifact_id=uuid.uuid4(),
        artifact_digest="a" * 64,
        hypothesis_id=uuid.uuid4(),
        hypothesis_revision_id=uuid.uuid4(),
        previous_hypothesis_revision_id=uuid.uuid4(),
        decision="ACCEPT",
        round_number=1,
        feedback_id=uuid.uuid4(),
        review_audit_id=uuid.uuid4(),
        technique_id="T1059.001",
        note="  approved for hunting  ",
    )
    assert details["expectedArtifactDigest"] == "a" * 64
    assert details["round"] == 1
    assert details["techniqueId"] == "T1059.001"
    assert details["note"] == "approved for hunting"
    assert details["noteDigest"] == hashlib.sha256(b"approved for hunting").hexdigest()
    assert "vault://" not in json.dumps(details)
    bounded = h1_gate_details(
        artifact_id=uuid.uuid4(),
        artifact_digest="a" * 64,
        hypothesis_id=uuid.uuid4(),
        hypothesis_revision_id=uuid.uuid4(),
        previous_hypothesis_revision_id=uuid.uuid4(),
        decision="REQUEST_CHANGES",
        round_number=1,
        note="x" * 5000,
    )
    assert len(bounded["note"]) == 500

    request = H1DecisionRequest.model_validate(
        {
            "artifactId": str(uuid.uuid4()),
            "expectedArtifactDigest": "a" * 64,
            "hypothesisId": str(uuid.uuid4()),
            "expectedRevisionId": str(uuid.uuid4()),
            "decision": "ACCEPT",
        }
    )
    assert request.decision == "ACCEPT"
    with pytest.raises(ValidationError):
        H1DecisionRequest.model_validate(
            {
                **request.model_dump(mode="json"),
                "decision": "APPROVE",
            }
        )
    with pytest.raises(ValidationError):
        H1DecisionRequest.model_validate(
            {**request.model_dump(mode="json"), "unexpected": True}
        )


def test_h1_request_changes_requires_non_empty_note_at_model_boundary() -> None:
    base = {
        "artifactId": str(uuid.uuid4()),
        "expectedArtifactDigest": "a" * 64,
        "hypothesisId": str(uuid.uuid4()),
        "expectedRevisionId": str(uuid.uuid4()),
        "decision": "REQUEST_CHANGES",
    }
    for payload in (
        base,
        {**base, "note": None},
        {**base, "note": ""},
        {**base, "note": "   "},
        {**base, "note": "\t\n "},
    ):
        with pytest.raises(ValidationError):
            H1DecisionRequest.model_validate(payload)
    valid = H1DecisionRequest.model_validate({**base, "note": "  tighten scope  "})
    assert valid.note == "tighten scope"
    for decision in ("ACCEPT", "REJECT"):
        for extra in ({}, {"note": None}, {"note": "   "}):
            allowed = H1DecisionRequest.model_validate(
                {**base, "decision": decision, **extra}
            )
            assert allowed.decision == decision
            assert allowed.note is None


def test_s3_s4_modules_have_no_network_or_aql_execution_imports() -> None:
    harness_dir = Path(__file__).resolve().parents[1] / "app" / "modules" / "harness"
    forbidden_imports = {
        "socket",
        "requests",
        "httpx",
        "urllib",
        "urllib3",
        "aiohttp",
        "http",
        "subprocess",
    }
    for filename in (
        "gates.py",
        "human_gates.py",
        "orchestrator.py",
        "stages/planner.py",
        "stages/query.py",
        "stages/h1.py",
    ):
        source = (harness_dir / filename).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_imports, filename
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in forbidden_imports, filename
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                owner = node.func.value
                assert not (
                    isinstance(owner, ast.Name)
                    and owner.id in ("requests", "httpx", "urllib")
                ), filename
        lowered = source.lower()
        assert "requests.post" not in lowered and "requests.get" not in lowered
        assert "run_query(" not in lowered


def _alembic_upgrade() -> None:
    import subprocess

    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    result = subprocess.run(
        ["uv", "run", "alembic", "upgrade", "head"],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    if _version(migrator) != HEAD_REVISION:
        _alembic_upgrade()
    assert _version(migrator) == HEAD_REVISION
    yield migrator
    migrator.dispose()


@pytest.fixture(scope="module")
def runtime_engine() -> Iterator[Engine]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    yield runtime
    runtime.dispose()


def _user_email(user_id: uuid.UUID) -> str:
    return f"h05-{user_id.hex[-8:]}@test.local"


_TRIGGER_TABLES = (
    "harness.runs",
    "harness.artifacts",
    "harness.run_events",
    "harness.gate_results",
    "governance.audit_events",
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypothesis_feedback",
    "intelligence.report_revisions",
    "customers.revision_approvals",
    "customers.profile_revisions",
    "customers.inventory_revisions",
    "customers.field_catalog_entries",
    "relevance.matches",
    "intel.feed_items",
    "intel.feed_sources",
    "intel.mcp_sources",
)


def _reset(engine: Engine) -> None:
    params = {
        "a": CUSTOMER_A,
        "b": CUSTOMER_B,
        "u1": ANALYST_A,
        "u2": REVIEWER_A,
        "u3": SELF_A,
        "u4": ANALYST_B,
        "u5": REVIEWER_B,
        "ra": REPORT_A,
        "rb": REPORT_B,
    }
    with engine.begin() as connection:
        for table in _TRIGGER_TABLES:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b) "
                "OR actor_id IN (:u1, :u2, :u3, :u4, :u5)"
            ),
            params,
        )
        for table in (
            "harness.gate_results",
            "harness.run_events",
            "harness.artifacts",
            "harness.runs",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params
            )
        connection.execute(
            text(
                "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                "WHERE customer_id IN (:a, :b)"
            ),
            params,
        )
        for table in (
            "hunting.hunt_hypothesis_feedback",
            "hunting.hunt_hypothesis_evidence",
            "hunting.hunt_hypotheses",
            "intel.feed_items",
            "intel.feed_sources",
            "intel.mcp_sources",
            "relevance.matches",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params
            )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN (:ra, :rb)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:ra, :rb)"), params
        )
        for table in (
            "customers.revision_approvals",
            "customers.field_catalog_entries",
            "customers.profile_revisions",
            "customers.inventory_revisions",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"), params
            )
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles WHERE user_id IN (:u1, :u2, :u3, :u4, :u5)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:u1, :u2, :u3, :u4, :u5)"),
            params,
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"), params
        )
        for table in reversed(_TRIGGER_TABLES):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _seed_inventory(
    connection: Any,
    *,
    inventory: uuid.UUID,
    customer: uuid.UUID,
    revision_no: int,
    content: Mapping[str, Any],
    digest: str,
    creator: uuid.UUID,
    approver: uuid.UUID,
    marker: str,
) -> None:
    connection.execute(
        text(
            "INSERT INTO customers.inventory_revisions "
            "(id, customer_id, revision_no, content, content_digest, schema_marker, "
            "created_by) VALUES (:id, :c, :no, CAST(:content AS jsonb), :digest, "
            ":marker, :by) ON CONFLICT DO NOTHING"
        ),
        {
            "id": inventory,
            "c": customer,
            "no": revision_no,
            "content": json.dumps(dict(content)),
            "digest": digest,
            "marker": marker,
            "by": creator,
        },
    )
    connection.execute(
        text(
            "INSERT INTO customers.revision_approvals ("
            "id, customer_id, entity_type, revision_id, revision_no, content_digest, "
            "decision, approver_id, rationale, correlation_id) VALUES "
            "(:id, :c, 'inventory', :rev, :no, :digest, 'APPROVED', :approver, "
            "'h05 synthetic approval', :corr) ON CONFLICT DO NOTHING"
        ),
        {
            "id": uuid.uuid4(),
            "c": customer,
            "rev": inventory,
            "no": revision_no,
            "digest": digest,
            "approver": approver,
            "corr": f"h05-seed-{revision_no}",
        },
    )


def _seed_field_catalog(
    connection: Any,
    *,
    customer: uuid.UUID,
    inventory: uuid.UUID,
    names: Sequence[str],
) -> None:
    for field_name in names:
        connection.execute(
            text(
                "INSERT INTO customers.field_catalog_entries "
                "(id, customer_id, inventory_revision_id, name, scope, source, "
                "status_code) VALUES "
                "(:id, :c, :rev, :name, 'customers', 'windows_sysmon', 'verified') "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": uuid.uuid4(),
                "c": customer,
                "rev": inventory,
                "name": field_name,
            },
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'H05 Client A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar'), "
                "(:b, 'H05 Client B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic-vpn'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user_id, roles, customer in (
            (ANALYST_A, ("ANALYST",), CUSTOMER_A),
            (REVIEWER_A, ("REVIEWER",), CUSTOMER_A),
            (SELF_A, ("ANALYST", "REVIEWER"), CUSTOMER_A),
            (ANALYST_B, ("ANALYST",), CUSTOMER_B),
            (REVIEWER_B, ("REVIEWER",), CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true) ON CONFLICT DO NOTHING"
                ),
                {
                    "id": user_id,
                    "email": _user_email(user_id),
                    "name": f"h05 {user_id.hex[-4:]}",
                },
            )
            for role in roles:
                connection.execute(
                    text(
                        "INSERT INTO identity.user_roles (user_id, role_name) "
                        "VALUES (:id, :role) ON CONFLICT DO NOTHING"
                    ),
                    {"id": user_id, "role": role},
                )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) VALUES "
                    "(:id, :customer, 'write') ON CONFLICT DO NOTHING"
                ),
                {"id": user_id, "customer": customer},
            )
        for profile, customer, digest in (
            (PROFILE_A, CUSTOMER_A, PROFILE_DIGEST_A),
            (PROFILE_B, CUSTOMER_B, PROFILE_DIGEST_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.profile_revisions "
                    "(id, customer_id, revision_no, content, content_digest) "
                    "VALUES (:id, :c, 1, CAST(:content AS jsonb), :digest) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": profile,
                    "c": customer,
                    "content": json.dumps(
                        {
                            "sector": "aviation",
                            "geo": ["Kazakhstan"],
                            "platforms": ["synthetic-vpn"],
                            "technologies": ["synthetic-vpn"],
                        }
                    ),
                    "digest": digest,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO customers.revision_approvals ("
                    "id, customer_id, entity_type, revision_id, revision_no, "
                    "content_digest, decision, approver_id, rationale, correlation_id"
                    ") VALUES (:id, :c, 'profile', :rev, 1, :digest, 'APPROVED', "
                    ":approver, 'h05 synthetic approval', 'h05-seed-profile') "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": customer,
                    "rev": profile,
                    "digest": digest,
                    "approver": REVIEWER_A if customer == CUSTOMER_A else REVIEWER_B,
                },
            )
        _seed_inventory(
            connection,
            inventory=INVENTORY_A,
            customer=CUSTOMER_A,
            revision_no=1,
            content=_inventory(),
            digest=INVENTORY_DIGEST_A,
            creator=ANALYST_A,
            approver=REVIEWER_A,
            marker="h05-v1",
        )
        _seed_inventory(
            connection,
            inventory=INVENTORY_B,
            customer=CUSTOMER_B,
            revision_no=1,
            content={"siem": [], "log_sources": [], "fields": []},
            digest=INVENTORY_DIGEST_B,
            creator=ANALYST_B,
            approver=REVIEWER_B,
            marker="h05-v1",
        )
        _seed_field_catalog(
            connection,
            customer=CUSTOMER_A,
            inventory=INVENTORY_A,
            names=("CommandLine", "Image", "ParentImage"),
        )
        _seed_field_catalog(
            connection,
            customer=CUSTOMER_B,
            inventory=INVENTORY_B,
            names=("CommandLine", "Image", "ParentImage"),
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:h05-report-a'), (:b, 'feed:h05-report-b') "
                "ON CONFLICT DO NOTHING"
            ),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES "
                "(:ra, :a, 1, 'h05 report A', :body_a, "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :da), "
                "(:rb, :b, 1, 'h05 report B', :body_b, "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :db) ON CONFLICT DO NOTHING"
            ),
            {
                "ra": REVISION_A,
                "rb": REVISION_B,
                "a": REPORT_A,
                "b": REPORT_B,
                "body_a": REPORT_BODY,
                "body_b": REPORT_BODY_B,
                "da": DIGEST_A,
                "db": DIGEST_B,
            },
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches "
                "(id, customer_id, report_id, current_revision_id) VALUES "
                "(:ma, :ca, :ra, NULL), (:mb, :cb, :rb, NULL) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "ma": MATCH_A,
                "mb": MATCH_B,
                "ca": CUSTOMER_A,
                "cb": CUSTOMER_B,
                "ra": REPORT_A,
                "rb": REPORT_B,
            },
        )
        connection.execute(
            text(
                "INSERT INTO intel.mcp_sources "
                "(id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                "tool_allowlist, sync_schedule, enabled, source_reliability, status) "
                "VALUES (:id, :customer, :scope, "
                "'https://intel.feed.example/mcp', 'token_header', "
                "'vault://h05/synthetic/ref', ARRAY['get_report'], 'interval:15m', "
                "false, 'B', 'ACTIVE')"
            ),
            {
                "id": MCP_SOURCE,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
            },
        )
        connection.execute(
            text(
                "INSERT INTO intel.feed_sources "
                "(id, customer_id, scope_key, mcp_source_id, channel_key, "
                "source_reliability, status) VALUES "
                "(:id, :customer, :scope, :mcp, 'h05-synthetic', 'B', 'ACTIVE')"
            ),
            {
                "id": FEED_SOURCE,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "mcp": MCP_SOURCE,
            },
        )
        connection.execute(
            text(
                "INSERT INTO intel.feed_items "
                "(id, customer_id, scope_key, source_id, external_id, content_digest, "
                "raw, tlp, report_id) VALUES "
                "(:id, :customer, :scope, :source, 'h05-report-a', :digest, "
                "CAST(:raw AS jsonb), 'CLEAR', :report)"
            ),
            {
                "id": FEED_ITEM,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "source": FEED_SOURCE,
                "digest": DIGEST_A,
                "raw": json.dumps(
                    {
                        "title": "H05 synthetic report A",
                        "summary": REPORT_BODY,
                        "sigma": [SIGMA_RULE],
                    }
                ),
                "report": REPORT_A,
            },
        )


def _set_sigma_attachment(engine: Engine, sigma_rule: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE intel.feed_items DISABLE TRIGGER USER"
            )
        )
        connection.execute(
            text("UPDATE intel.feed_items SET raw = CAST(:raw AS jsonb) WHERE id = :id"),
            {
                "id": FEED_ITEM,
                "raw": json.dumps(
                    {
                        "title": "H05 synthetic report A",
                        "summary": REPORT_BODY,
                        "sigma": [sigma_rule],
                    }
                ),
            },
        )
        connection.execute(
            text("ALTER TABLE intel.feed_items ENABLE TRIGGER USER")
        )


FOREIGN_DIGEST = "e5" * 32
FOREIGN_SIGMA_RULE = (
    "title: Foreign attachment from a later feed item\n"
    "detection:\n"
    "  selection:\n"
    "    Image|endswith: explorer\n"
    "    ParentImage|contains: WINWORD\n"
    "  condition: selection\n"
)


def _insert_foreign_feed_item(
    engine: Engine,
    *,
    digest: str = FOREIGN_DIGEST,
    sigma_rule: str = FOREIGN_SIGMA_RULE,
) -> uuid.UUID:
    item_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO intel.feed_items "
                "(id, customer_id, scope_key, source_id, external_id, content_digest, "
                "raw, tlp, report_id, fetched_at) VALUES "
                "(:id, :customer, :scope, :source, :external, :digest, "
                "CAST(:raw AS jsonb), 'CLEAR', :report, now() + interval '1 hour')"
            ),
            {
                "id": item_id,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "source": FEED_SOURCE,
                "external": f"h05-foreign-{item_id.hex[:8]}",
                "digest": digest,
                "raw": json.dumps(
                    {
                        "title": "H05 foreign report A",
                        "summary": REPORT_BODY,
                        "sigma": [sigma_rule],
                    }
                ),
                "report": REPORT_A,
            },
        )
    return item_id


def _delete_pinned_feed_item(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE intel.feed_items DISABLE TRIGGER USER")
        )
        connection.execute(
            text("DELETE FROM intel.feed_items WHERE id = :id"),
            {"id": FEED_ITEM},
        )
        connection.execute(
            text("ALTER TABLE intel.feed_items ENABLE TRIGGER USER")
        )


def _insert_inventory_v2(engine: Engine) -> None:
    with engine.begin() as connection:
        _seed_inventory(
            connection,
            inventory=INVENTORY_A_V2,
            customer=CUSTOMER_A,
            revision_no=2,
            content=_inventory(fields=("CommandLine", "Image", "ParentImage", "NewField")),
            digest=INVENTORY_DIGEST_A_V2,
            creator=ANALYST_A,
            approver=REVIEWER_A,
            marker="h05-v2",
        )
        _seed_field_catalog(
            connection,
            customer=CUSTOMER_A,
            inventory=INVENTORY_A_V2,
            names=("CommandLine", "Image", "ParentImage", "NewField"),
        )


@pytest.fixture
def seeded(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _reset(migrator_engine)
    _seed(migrator_engine)
    try:
        yield migrator_engine, runtime
    finally:
        _reset(migrator_engine)
        runtime.dispose()


def _client() -> TestClient:
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    return TestClient(app)


def _headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User": _user_email(user_id)}


def _runs_url(customer: uuid.UUID = CUSTOMER_A) -> str:
    return f"/api/analyst/v1/customers/{customer}/harness/runs"


_FACTORS = [
    "geography:MATCH",
    "platform:MATCH",
    "sector:MATCH",
    "siem_inventory:UNKNOWN",
]


def _context_body(run: Mapping[str, Any]) -> dict[str, Any]:
    customer = str(run["customerId"])
    is_a = customer == str(CUSTOMER_A)
    ref_values = dict(run["triggerRef"])
    ref = TriggerRef.model_validate(ref_values)
    return {
        "schemaVersion": 1,
        "customerId": customer,
        "runId": str(run["id"]),
        "trigger": {
            "kind": "REPORT_REVISION",
            "ref": ref_values,
            "triggerDigest": trigger_digest(ref),
        },
        "reportId": str(ref.reportId),
        "reportRevisionId": str(ref.reportRevisionId),
        "reportDigest": str(ref.reportDigest),
        "profileRevisionId": str(PROFILE_A if is_a else PROFILE_B),
        "profileDigest": PROFILE_DIGEST_A if is_a else PROFILE_DIGEST_B,
        "inventoryRevisionId": str(INVENTORY_A if is_a else INVENTORY_B),
        "inventoryDigest": INVENTORY_DIGEST_A if is_a else INVENTORY_DIGEST_B,
        "relevance": {
            "outcome": "MATCH",
            "ruleVersion": "relevance-v1",
            "factors": list(_FACTORS),
        },
        "scope": {"assets": ["asset-a"], "segments": ["segment-a"], "exclusions": []},
        "budget": dict(run["budgetLimits"]),
        "stageSetVersion": STAGE_SET_VERSION,
    }


def _create(
    client: TestClient,
    headers: Mapping[str, str],
    *,
    customer: uuid.UUID = CUSTOMER_A,
    trigger_ref: Mapping[str, Any] | None = None,
    budget: Mapping[str, Any] | None = None,
) -> Any:
    default_ref = REPORT_REF if customer == CUSTOMER_A else REPORT_REF_B
    return client.post(
        _runs_url(customer),
        headers=dict(headers),
        json={
            "triggerKind": "REPORT_REVISION",
            "triggerRef": dict(trigger_ref or default_ref),
            "budgetLimits": dict(budget or BUDGET),
        },
    )


def _advance(
    client: TestClient,
    headers: Mapping[str, str],
    run: Mapping[str, Any],
    *,
    key: str,
    body: Mapping[str, Any] | None = None,
    expected_revision: str | None = None,
    customer: uuid.UUID = CUSTOMER_A,
) -> Any:
    payload: dict[str, Any] = {
        "expectedRevisionId": expected_revision or str(run["revisionId"]),
        "idempotencyKey": key,
    }
    if body is not None:
        payload["artifact"] = {
            "stage": "S0",
            "artifactType": "RUN_CONTEXT",
            "schemaVersion": 1,
            "body": dict(body),
        }
    return client.post(
        f"{_runs_url(customer)}/{run['id']}/advance",
        headers=dict(headers),
        json=payload,
    )


def _timeline(
    client: TestClient,
    headers: Mapping[str, str],
    run_id: str,
    *,
    customer: uuid.UUID = CUSTOMER_A,
) -> dict[str, Any]:
    response = client.get(
        f"{_runs_url(customer)}/{run_id}/timeline", headers=dict(headers)
    )
    assert response.status_code == 200, response.text
    return response.json()


def _h1(
    client: TestClient,
    headers: Mapping[str, str],
    run_id: str,
    artifact: Mapping[str, Any],
    hypothesis_id: uuid.UUID | str,
    revision_id: uuid.UUID | str,
    decision: str,
    *,
    note: str | None = None,
    customer: uuid.UUID = CUSTOMER_A,
) -> Any:
    body: dict[str, Any] = {
        "artifactId": str(artifact["id"]),
        "expectedArtifactDigest": str(artifact["digest"]),
        "hypothesisId": str(hypothesis_id),
        "expectedRevisionId": str(revision_id),
        "decision": decision,
    }
    if note is not None:
        body["note"] = note
    return client.post(
        f"{_runs_url(customer)}/{run_id}/h1/decisions",
        headers=dict(headers),
        json=body,
    )


def _to_s2(
    client: TestClient,
    headers: Mapping[str, str],
    *,
    customer: uuid.UUID = CUSTOMER_A,
) -> dict[str, Any]:
    created = _create(client, headers, customer=customer)
    assert created.status_code == 201, created.text
    run = created.json()
    s0 = _advance(client, headers, run, key="s0", body=_context_body(run), customer=customer)
    assert s0.status_code == 200, s0.text
    run = s0.json()["run"]
    s1 = _advance(client, headers, run, key="s1", customer=customer)
    assert s1.status_code == 200, s1.text
    run = s1.json()["run"]
    s2 = _advance(client, headers, run, key="s2", customer=customer)
    assert s2.status_code == 200, s2.text
    out = s2.json()
    assert out["gateResult"]["outcome"] == "PASS"
    assert (out["run"]["status"], out["run"]["currentStage"]) == ("RUNNING", "S3")
    return out["run"]


def _to_h1(
    client: TestClient,
    headers: Mapping[str, str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    run = _to_s2(client, headers)
    s3 = _advance(client, headers, run, key="s3")
    assert s3.status_code == 200, s3.text
    s3_body = s3.json()
    assert s3_body["gateResult"]["gate"] == "G3"
    assert s3_body["gateResult"]["outcome"] == "GO", s3_body["gateResult"]
    assert (s3_body["run"]["status"], s3_body["run"]["currentStage"]) == (
        "RUNNING",
        "S4",
    )
    run = s3_body["run"]
    s4 = _advance(client, headers, run, key="s4")
    assert s4.status_code == 200, s4.text
    s4_body = s4.json()
    assert s4_body["gateResult"]["gate"] == "G4"
    assert s4_body["gateResult"]["outcome"] == "PASS", s4_body["gateResult"]
    assert (s4_body["run"]["status"], s4_body["run"]["currentStage"]) == (
        "WAITING_HUMAN",
        "H1",
    )
    return s4_body["run"], s4_body


def _hypotheses(engine: Engine, customer: uuid.UUID = CUSTOMER_A) -> list[Mapping[str, Any]]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT id, revision_id, technique_id, status, content_digest, "
                    "feedback_ref FROM hunting.hunt_hypotheses WHERE customer_id = :c "
                    "ORDER BY created_at, id"
                ),
                {"c": customer},
            ).mappings()
        )


def _audits(
    migrator: Engine,
    *,
    run_id: str | uuid.UUID | None = None,
    action: str | None = None,
    customer: uuid.UUID | None = None,
    object_id: uuid.UUID | None = None,
) -> list[Mapping[str, Any]]:
    clauses: list[str] = ["true"]
    params: dict[str, Any] = {}
    if run_id is not None:
        clauses.append("correlation_id = :corr")
        params["corr"] = str(run_id)
    if action is not None:
        clauses.append("action = :action")
        params["action"] = action
    if customer is not None:
        clauses.append("customer_id = :customer")
        params["customer"] = customer
    if object_id is not None:
        clauses.append("object_id = :object_id")
        params["object_id"] = object_id
    with migrator.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT id, actor_id, action, object_type, object_id, customer_id, "
                    "correlation_id, payload FROM governance.audit_events "
                    f"WHERE {' AND '.join(clauses)} ORDER BY occurred_at, id"
                ),
                params,
            ).mappings()
        )


def _gate_rows(engine: Engine, run_id: str | uuid.UUID) -> list[Mapping[str, Any]]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT gate, outcome, reason_code, details, artifact_id, decided_by "
                    "FROM harness.gate_results WHERE run_id = :run ORDER BY decided_at, id"
                ),
                {"run": uuid.UUID(str(run_id))},
            ).mappings()
        )


@db
def test_db_s3_s4_h1_accept_end_to_end_with_real_query_draft_and_feedback(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, s4_body = _to_h1(client, analyst)
        assert s4_body["artifact"]["artifactType"] == "QUERY_DRAFT"
        assert s4_body["artifact"]["stage"] == "S4"

        timeline = _timeline(client, analyst, run["id"])
        by_type: dict[str, list[dict[str, Any]]] = {}
        for artifact in timeline["artifacts"]:
            by_type.setdefault(artifact["artifactType"], []).append(artifact)
        assert len(by_type["HUNT_PLAN"]) == 1
        assert len(by_type["QUERY_DRAFT"]) == 1
        assert len(by_type["HUNT_HYPOTHESIS_CARD_VIEW"]) == 2
        plan = parse_hunt_plan(by_type["HUNT_PLAN"][0])
        assert plan.feasibility == "GO"
        assert plan.telemetryGaps == ()
        drafts = parse_query_draft_batch(by_type["QUERY_DRAFT"][0])
        assert len(drafts.drafts) == 2
        assert all(draft.staticCheck == "PASS" for draft in drafts.drafts)
        cards = [parse_card_view(row) for row in by_type["HUNT_HYPOTHESIS_CARD_VIEW"]]
        assert {card.card.techniqueId for card in cards} == {TECHNIQUE, TECHNIQUE_SECOND}
        draft_queries = {draft.storyId: draft for draft in drafts.drafts}
        for view in cards:
            assert view.card.status == "PROPOSED"
            assert view.card.aqlDraft.staticCheck == "PASS"
            assert view.card.aqlDraft.query.startswith("SELECT * FROM events WHERE ")
            assert "CommandLine LIKE '%powershell%'" in view.card.aqlDraft.query
            story = next(
                item
                for item in plan.stories
                if item.techniqueId == view.card.techniqueId
            )
            assert draft_queries[story.id].query == view.card.aqlDraft.query
            assert view.queryRef.artifactId == uuid.UUID(
                by_type["QUERY_DRAFT"][0]["id"]
            )
            assert view.planRef.artifactId == uuid.UUID(by_type["HUNT_PLAN"][0]["id"])
        gate_pairs = [(g.gate, g.outcome) for g in _gate_rows(migrator, run["id"])]
        assert gate_pairs == [
            ("G0", "PASS"),
            ("G1", "PASS"),
            ("G2", "PASS"),
            ("G3", "GO"),
            ("G4", "PASS"),
        ]

        hypotheses = _hypotheses(migrator)
        assert len(hypotheses) == 2
        assert all(row["status"] == "PROPOSED" for row in hypotheses)
        author_audits = _audits(
            migrator, action="HUNT_HYPOTHESIS_PROPOSED", customer=CUSTOMER_A
        )
        assert len(author_audits) == 2
        assert all(row["actor_id"] == ANALYST_A for row in author_audits)

        card_artifact = by_type["HUNT_HYPOTHESIS_CARD_VIEW"][0]
        view = parse_card_view(card_artifact)
        hypothesis = next(
            row for row in hypotheses if str(row["id"]) == str(view.card.id)
        )
        assert hypothesis["status"] == "PROPOSED"

        accepted = _h1(
            client,
            reviewer,
            run["id"],
            card_artifact,
            view.card.id,
            hypothesis["revision_id"],
            "ACCEPT",
            note="  accepted for hunting  ",
        )
        assert accepted.status_code == 200, accepted.text
        body = accepted.json()
        assert body["decision"] == "ACCEPT"
        assert body["hypothesisStatus"] == "ACCEPTED"
        assert body["hypothesisId"] == str(view.card.id)
        assert body["artifactDigest"] == card_artifact["digest"]
        assert body["feedbackId"]
        assert body["auditId"]
        assert body["gateResult"]["gate"] == "H1"
        assert body["gateResult"]["outcome"] == "ACCEPT"
        assert body["gateResult"]["decidedBy"] == str(REVIEWER_A)
        assert body["run"]["status"] == "WAITING_HUMAN"
        assert body["run"]["currentStage"] == "H1"

        stored = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        assert stored["status"] == "ACCEPTED"
        assert stored["revision_id"] == uuid.UUID(body["hypothesisRevisionId"])
        assert stored["revision_id"] != hypothesis["revision_id"]
        assert stored["feedback_ref"] == uuid.UUID(body["feedbackId"])

        with migrator.connect() as connection:
            feedback = list(
                connection.execute(
                    text(
                        "SELECT kind, reviewer_id, technique_id, accepted_statement, sector "
                        "FROM hunting.hunt_hypothesis_feedback "
                        "WHERE customer_id = :c AND hypothesis_id = :h"
                    ),
                    {"c": CUSTOMER_A, "h": view.card.id},
                ).mappings()
            )
        assert len(feedback) == 1
        assert feedback[0]["kind"] == "ACCEPT"
        assert feedback[0]["reviewer_id"] == REVIEWER_A
        assert feedback[0]["technique_id"] == view.card.techniqueId
        assert feedback[0]["accepted_statement"] == view.card.statement
        assert feedback[0]["sector"] == "aviation"

        assert _audits(
            migrator,
            action="HUNT_HYPOTHESIS_ACCEPTED",
            customer=CUSTOMER_A,
            object_id=view.card.id,
        )
        h1_rows = [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"]
        assert len(h1_rows) == 1
        assert h1_rows[0]["outcome"] == "ACCEPT"
        assert h1_rows[0]["details"]["expectedArtifactDigest"] == card_artifact["digest"]
        assert h1_rows[0]["details"]["expectedArtifactId"] == str(card_artifact["id"])
        assert h1_rows[0]["details"]["hypothesisId"] == str(view.card.id)
        assert h1_rows[0]["details"]["hypothesisRevisionId"] == body[
            "hypothesisRevisionId"
        ]
        assert h1_rows[0]["details"]["feedbackId"] == body["feedbackId"]

        after = _timeline(client, analyst, run["id"])
        artifact_status = {
            artifact["id"]: artifact["status"] for artifact in after["artifacts"]
        }
        assert artifact_status[card_artifact["id"]] == "ACCEPTED"
        assert any(
            event["eventType"] == "HUMAN_DECISION"
            and event["payload"]["decision"] == "ACCEPT"
            and event["payload"]["artifactId"] == card_artifact["id"]
            for event in after["events"]
        )
        assert any(
            event["eventType"] == "GATE_RESULT"
            and event["payload"]["gate"] == "H1"
            and event["payload"]["outcome"] == "ACCEPT"
            for event in after["events"]
        )
        assert any(row["action"] == "HARNESS_GATE_RESULT" for row in _audits(
            migrator, run_id=run["id"], action="HARNESS_GATE_RESULT"
        ))
        assert all(
            "vault://" not in json.dumps(dict(row["payload"]))
            for row in _audits(migrator, customer=CUSTOMER_A)
        )

        replay = _h1(
            client,
            reviewer,
            run["id"],
            card_artifact,
            view.card.id,
            body["hypothesisRevisionId"],
            "ACCEPT",
        )
        assert replay.status_code == 409, replay.text
        assert len(
            [
                row
                for row in _hypotheses(migrator)
                if str(row["id"]) == str(view.card.id)
            ]
        ) == 1
        with migrator.connect() as connection:
            feedback_count = connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id = :c AND hypothesis_id = :h"
                ),
                {"c": CUSTOMER_A, "h": view.card.id},
            ).scalar_one()
        assert feedback_count == 1
        assert len([g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"]) == 1

        other_artifact = next(
            artifact
            for artifact in by_type["HUNT_HYPOTHESIS_CARD_VIEW"]
            if artifact["id"] != card_artifact["id"]
        )
        other_view = parse_card_view(other_artifact)
        other_hypothesis = next(
            row
            for row in _hypotheses(migrator)
            if str(row["id"]) == str(other_view.card.id)
        )
        accepted_second = _h1(
            client,
            reviewer,
            run["id"],
            other_artifact,
            other_view.card.id,
            other_hypothesis["revision_id"],
            "ACCEPT",
            note="second card accepted for hunting",
        )
        assert accepted_second.status_code == 200, accepted_second.text
        second_body = accepted_second.json()
        assert second_body["hypothesisStatus"] == "ACCEPTED"
        assert second_body["run"]["status"] == "RUNNING"
        assert second_body["run"]["currentStage"] == "S6"
        assert all(row["status"] == "ACCEPTED" for row in _hypotheses(migrator))


@db
def test_db_h1_self_review_on_production_route_is_403_and_audited(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        self_user = _headers(SELF_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, self_user)
        timeline = _timeline(client, self_user, run["id"])
        card_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        view = parse_card_view(card_artifact)
        hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        before_revision = hypothesis["revision_id"]

        denied = _h1(
            client,
            self_user,
            run["id"],
            card_artifact,
            view.card.id,
            before_revision,
            "ACCEPT",
        )
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "FORBIDDEN"
        assert _hypotheses(migrator)[0]["status"] == "PROPOSED"
        assert all(row["status"] == "PROPOSED" for row in _hypotheses(migrator))
        with migrator.connect() as connection:
            feedback_count = connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one()
        assert feedback_count == 0
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"] == []
        denied_audits = _audits(
            migrator,
            run_id=run["id"],
            action="HARNESS_SELF_REVIEW_DENIED",
        )
        assert denied_audits
        after_status = next(
            artifact["status"]
            for artifact in _timeline(client, self_user, run["id"])["artifacts"]
            if artifact["id"] == card_artifact["id"]
        )
        assert after_status == "PROPOSED"

        allowed = _h1(
            client,
            reviewer,
            run["id"],
            card_artifact,
            view.card.id,
            before_revision,
            "ACCEPT",
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["hypothesisStatus"] == "ACCEPTED"


@db
def test_db_h1_binding_rejects_mismatches_and_reject_closes_run(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)
        timeline = _timeline(client, analyst, run["id"])
        card_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        view = parse_card_view(card_artifact)
        hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        revision = hypothesis["revision_id"]

        base_body = {
            "artifactId": card_artifact["id"],
            "expectedArtifactDigest": card_artifact["digest"],
            "hypothesisId": str(view.card.id),
            "expectedRevisionId": str(revision),
            "decision": "REJECT",
        }
        url = f"{_runs_url()}/{run['id']}/h1/decisions"
        stale_digest = client.post(
            url,
            headers=reviewer,
            json={**base_body, "expectedArtifactDigest": "0" * 64},
        )
        assert stale_digest.status_code == 409, stale_digest.text
        assert stale_digest.json()["code"] == "CONFLICT"
        wrong_hypothesis = client.post(
            url,
            headers=reviewer,
            json={**base_body, "hypothesisId": str(uuid.uuid4())},
        )
        assert wrong_hypothesis.status_code == 409, wrong_hypothesis.text
        stale_revision = client.post(
            url,
            headers=reviewer,
            json={**base_body, "expectedRevisionId": str(uuid.uuid4())},
        )
        assert stale_revision.status_code == 409, stale_revision.text
        assert all(row["status"] == "PROPOSED" for row in _hypotheses(migrator))
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"] == []

        rejected = client.post(url, headers=reviewer, json=base_body)
        assert rejected.status_code == 200, rejected.text
        body = rejected.json()
        assert body["decision"] == "REJECT"
        assert body["hypothesisStatus"] == "REJECTED"
        assert body["run"]["status"] == "WAITING_HUMAN"
        assert body["run"]["currentStage"] == "H1"
        assert body["gateResult"]["outcome"] == "REJECT"
        stored = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        assert stored["status"] == "REJECTED"
        assert _audits(
            migrator,
            action="HUNT_HYPOTHESIS_REJECTED",
            customer=CUSTOMER_A,
            object_id=view.card.id,
        )
        with migrator.connect() as connection:
            feedback = list(
                connection.execute(
                    text(
                        "SELECT kind, accepted_statement FROM "
                        "hunting.hunt_hypothesis_feedback "
                        "WHERE customer_id = :c AND hypothesis_id = :h"
                    ),
                    {"c": CUSTOMER_A, "h": view.card.id},
                ).mappings()
            )
        assert len(feedback) == 1
        assert feedback[0]["kind"] == "REJECT"
        assert feedback[0]["accepted_statement"] is None
        repeat = client.post(url, headers=reviewer, json=base_body)
        assert repeat.status_code == 409, repeat.text
        assert len([g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"]) == 1
        assert not any(
            event["eventType"] == "RUN_FINISHED"
            for event in _timeline(client, analyst, run["id"])["events"]
        )

        other_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
            and artifact["id"] != card_artifact["id"]
        )
        other_view = parse_card_view(other_artifact)
        other_hypothesis = next(
            row
            for row in _hypotheses(migrator)
            if str(row["id"]) == str(other_view.card.id)
        )
        second_reject = client.post(
            url,
            headers=reviewer,
            json={
                "artifactId": other_artifact["id"],
                "expectedArtifactDigest": other_artifact["digest"],
                "hypothesisId": str(other_view.card.id),
                "expectedRevisionId": str(other_hypothesis["revision_id"]),
                "decision": "REJECT",
                "note": "reason for second card",
            },
        )
        assert second_reject.status_code == 200, second_reject.text
        second_body = second_reject.json()
        assert second_body["hypothesisStatus"] == "REJECTED"
        assert second_body["run"]["status"] == "COMPLETED"
        assert second_body["run"]["currentStage"] == "DONE"
        assert all(row["status"] == "REJECTED" for row in _hypotheses(migrator))
        after = _timeline(client, analyst, run["id"])
        assert any(event["eventType"] == "RUN_FINISHED" for event in after["events"])
        assert len([g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"]) == 2


@db
def test_db_h1_request_changes_two_rounds_keep_proposed_and_parent_chain(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)

        def artifacts_by_type(run_id: str) -> dict[str, list[dict[str, Any]]]:
            timeline = _timeline(client, analyst, run_id)
            grouped: dict[str, list[dict[str, Any]]] = {}
            for artifact in timeline["artifacts"]:
                grouped.setdefault(artifact["artifactType"], []).append(artifact)
            return grouped

        first = artifacts_by_type(run["id"])
        first_card = first["HUNT_HYPOTHESIS_CARD_VIEW"][0]
        first_view = parse_card_view(first_card)
        hypothesis_before = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(first_view.card.id)
        )
        revision_before = hypothesis_before["revision_id"]

        changes = _h1(
            client,
            reviewer,
            run["id"],
            first_card,
            first_view.card.id,
            revision_before,
            "REQUEST_CHANGES",
            note="clarify benign baseline",
        )
        assert changes.status_code == 200, changes.text
        body = changes.json()
        assert body["decision"] == "REQUEST_CHANGES"
        assert body["hypothesisStatus"] == "PROPOSED"
        assert body["hypothesisRevisionId"] == str(revision_before)
        assert body["round"] == 1
        assert body["feedbackId"] is None
        assert body["run"]["status"] == "RUNNING"
        assert body["run"]["currentStage"] == "S2"
        assert body["gateResult"]["outcome"] == "REQUEST_CHANGES"

        hypothesis_now = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(first_view.card.id)
        )
        assert hypothesis_now["status"] == "PROPOSED"
        assert hypothesis_now["revision_id"] == revision_before
        with migrator.connect() as connection:
            feedback_count = connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one()
        assert feedback_count == 0
        assert any(
            g["gate"] == "H1" and g["outcome"] == "REQUEST_CHANGES"
            for g in _gate_rows(migrator, run["id"])
        )
        old_timeline = _timeline(client, analyst, run["id"])
        old_status = {
            artifact["id"]: artifact["status"] for artifact in old_timeline["artifacts"]
        }
        assert old_status[first_card["id"]] == "SUPERSEDED"
        other_card = next(
            row
            for row in first["HUNT_HYPOTHESIS_CARD_VIEW"]
            if row["id"] != first_card["id"]
        )
        assert old_status[other_card["id"]] == "PROPOSED"
        other_view = parse_card_view(other_card)
        target_technique = first_view.card.techniqueId

        s2 = _advance(client, analyst, body["run"], key="rework1-s2")
        assert s2.status_code == 200, s2.text
        s2_body = s2.json()
        assert s2_body["gateResult"]["outcome"] == "PASS"
        assert (s2_body["run"]["status"], s2_body["run"]["currentStage"]) == (
            "RUNNING",
            "S3",
        )
        s2_artifacts = [
            artifact
            for artifact in _timeline(client, analyst, run["id"])["artifacts"]
            if artifact["artifactType"] == "HYPOTHESIS_PROPOSAL"
        ]
        assert len(s2_artifacts) == 2
        newest_s2 = s2_artifacts[-1]
        oldest_s2 = next(
            artifact for artifact in s2_artifacts if artifact["id"] != newest_s2["id"]
        )
        assert newest_s2["parentArtifactId"] == oldest_s2["id"]
        reworked_proposals = parse_hypothesis_batch(newest_s2).proposals
        assert [item.techniqueId for item in reworked_proposals] == [target_technique]
        assert newest_s2["body"]["reviewNote"] == "clarify benign baseline"

        s3 = _advance(client, analyst, s2_body["run"], key="rework1-s3")
        assert s3.status_code == 200, s3.text
        s3_body = s3.json()
        assert (s3_body["run"]["status"], s3_body["run"]["currentStage"]) == (
            "RUNNING",
            "S4",
        )
        s4 = _advance(client, analyst, s3_body["run"], key="rework1-s4")
        assert s4.status_code == 200, s4.text
        s4_body = s4.json()
        assert (s4_body["run"]["status"], s4_body["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H1",
        )
        second = artifacts_by_type(run["id"])
        plan_rows = second["HUNT_PLAN"]
        draft_rows = second["QUERY_DRAFT"]
        card_rows = second["HUNT_HYPOTHESIS_CARD_VIEW"]
        assert len(plan_rows) == 2
        assert len(draft_rows) == 2
        assert len(card_rows) == 3
        assert plan_rows[-1]["parentArtifactId"] == plan_rows[0]["id"]
        assert draft_rows[-1]["parentArtifactId"] == draft_rows[0]["id"]
        reworked_plan = parse_hunt_plan(plan_rows[-1])
        assert [story.techniqueId for story in reworked_plan.stories] == [
            target_technique
        ]
        assert reworked_plan.reviewNote == "clarify benign baseline"
        reworked_drafts = parse_query_draft_batch(draft_rows[-1])
        assert len(reworked_drafts.drafts) == 1
        assert reworked_drafts.reviewNote == "clarify benign baseline"
        old_card_ids = {
            row["id"] for row in first["HUNT_HYPOTHESIS_CARD_VIEW"]
        }
        new_cards = [
            row
            for row in card_rows
            if row["status"] == "PROPOSED" and row["id"] not in old_card_ids
        ]
        assert len(new_cards) == 1
        assert new_cards[0]["parentArtifactId"] == first_card["id"]
        assert new_cards[0]["body"]["reviewNote"] == "clarify benign baseline"
        restatus = {row["id"]: row["status"] for row in card_rows}
        assert restatus[first_card["id"]] == "SUPERSEDED"
        assert restatus[other_card["id"]] == "PROPOSED"
        other_hypothesis = next(
            row
            for row in _hypotheses(migrator)
            if str(row["id"]) == str(other_view.card.id)
        )
        assert other_hypothesis["status"] == "PROPOSED"

        second_card = parse_card_view(new_cards[0])
        second_hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(second_card.card.id)
        )
        second_changes = _h1(
            client,
            reviewer,
            run["id"],
            new_cards[0],
            second_card.card.id,
            second_hypothesis["revision_id"],
            "REQUEST_CHANGES",
            note="still not precise",
        )
        assert second_changes.status_code == 200, second_changes.text
        second_body = second_changes.json()
        assert second_body["round"] == 2
        assert second_body["run"]["currentStage"] == "S2"
        assert second_body["hypothesisStatus"] == "PROPOSED"

        r2 = _advance(client, analyst, second_body["run"], key="rework2-s2").json()
        assert r2["gateResult"]["outcome"] == "PASS"
        r3 = _advance(client, analyst, r2["run"], key="rework2-s3").json()
        assert r3["gateResult"]["outcome"] == "GO"
        r4 = _advance(client, analyst, r3["run"], key="rework2-s4").json()
        assert r4["gateResult"]["outcome"] == "PASS"
        assert r4["run"]["currentStage"] == "H1"
        third = artifacts_by_type(run["id"])
        third_cards = [
            row
            for row in third["HUNT_HYPOTHESIS_CARD_VIEW"]
            if row["status"] == "PROPOSED"
        ]
        assert len(third_cards) == 2
        newest_third = next(
            row for row in third_cards if row["id"] not in old_card_ids
        )
        assert newest_third["id"] != new_cards[0]["id"]
        third_card = parse_card_view(newest_third)
        third_hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(third_card.card.id)
        )
        limited = _h1(
            client,
            reviewer,
            run["id"],
            newest_third,
            third_card.card.id,
            third_hypothesis["revision_id"],
            "REQUEST_CHANGES",
            note="third round must fail",
        )
        assert limited.status_code == 409, limited.text
        assert limited.json()["code"] == "CONFLICT"
        assert _timeline(client, analyst, run["id"])["run"]["currentStage"] == "H1"
        assert (
            len(
                [
                    g
                    for g in _gate_rows(migrator, run["id"])
                    if g["gate"] == "H1" and g["outcome"] == "REQUEST_CHANGES"
                ]
            )
            == 2
        )
        assert all(row["status"] == "PROPOSED" for row in _hypotheses(migrator))


@db
def test_db_p1_1_accept_one_reject_other_finalizes_both(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)
        timeline = _timeline(client, analyst, run["id"])
        cards = {
            parse_card_view(artifact).card.techniqueId: artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        }
        assert set(cards) == {TECHNIQUE, TECHNIQUE_SECOND}
        views = {tech: parse_card_view(artifact) for tech, artifact in cards.items()}
        hypotheses = {str(row["id"]): row for row in _hypotheses(migrator)}

        accepted = _h1(
            client,
            reviewer,
            run["id"],
            cards[TECHNIQUE],
            views[TECHNIQUE].card.id,
            hypotheses[str(views[TECHNIQUE].card.id)]["revision_id"],
            "ACCEPT",
            note="accept first card",
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["hypothesisStatus"] == "ACCEPTED"
        assert accepted.json()["run"]["status"] == "WAITING_HUMAN"
        assert accepted.json()["run"]["currentStage"] == "H1"

        rejected = _h1(
            client,
            reviewer,
            run["id"],
            cards[TECHNIQUE_SECOND],
            views[TECHNIQUE_SECOND].card.id,
            hypotheses[str(views[TECHNIQUE_SECOND].card.id)]["revision_id"],
            "REJECT",
            note="reject second card",
        )
        assert rejected.status_code == 200, rejected.text
        body = rejected.json()
        assert body["hypothesisStatus"] == "REJECTED"
        assert body["run"]["status"] == "RUNNING"
        assert body["run"]["currentStage"] == "S6"

        stored = {row["technique_id"]: row["status"] for row in _hypotheses(migrator)}
        assert stored == {TECHNIQUE: "ACCEPTED", TECHNIQUE_SECOND: "REJECTED"}
        after = _timeline(client, analyst, run["id"])
        statuses = {artifact["id"]: artifact["status"] for artifact in after["artifacts"]}
        assert statuses[cards[TECHNIQUE]["id"]] == "ACCEPTED"
        assert statuses[cards[TECHNIQUE_SECOND]["id"]] == "REJECTED"
        h1_rows = [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"]
        assert [(row["outcome"], row["artifact_id"]) for row in h1_rows] == [
            ("ACCEPT", uuid.UUID(cards[TECHNIQUE]["id"])),
            ("REJECT", uuid.UUID(cards[TECHNIQUE_SECOND]["id"])),
        ]
        with migrator.connect() as connection:
            feedback_kind = connection.execute(
                text(
                    "SELECT kind FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id = :c AND hypothesis_id = :h"
                ),
                {"c": CUSTOMER_A, "h": views[TECHNIQUE_SECOND].card.id},
            ).scalar_one()
        assert feedback_kind == "REJECT"
        assert (
            _h1(
                client,
                reviewer,
                run["id"],
                cards[TECHNIQUE],
                views[TECHNIQUE].card.id,
                hypotheses[str(views[TECHNIQUE].card.id)]["revision_id"],
                "ACCEPT",
            ).status_code
            == 409
        )
        assert (
            _h1(
                client,
                reviewer,
                run["id"],
                cards[TECHNIQUE_SECOND],
                views[TECHNIQUE_SECOND].card.id,
                hypotheses[str(views[TECHNIQUE_SECOND].card.id)]["revision_id"],
                "REJECT",
            ).status_code
            == 409
        )


@db
def test_db_p1_1_request_changes_after_accept_revises_only_target_card(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)
        timeline = _timeline(client, analyst, run["id"])
        cards = {
            parse_card_view(artifact).card.techniqueId: artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        }
        views = {tech: parse_card_view(artifact) for tech, artifact in cards.items()}
        original_card_ids = {artifact["id"] for artifact in cards.values()}
        hypotheses = {str(row["id"]): row for row in _hypotheses(migrator)}
        target = TECHNIQUE_SECOND
        accepted_card = _h1(
            client,
            reviewer,
            run["id"],
            cards[TECHNIQUE],
            views[TECHNIQUE].card.id,
            hypotheses[str(views[TECHNIQUE].card.id)]["revision_id"],
            "ACCEPT",
            note="accept first",
        )
        assert accepted_card.status_code == 200, accepted_card.text
        assert accepted_card.json()["run"]["status"] == "WAITING_HUMAN"
        assert accepted_card.json()["run"]["currentStage"] == "H1"
        accepted_artifact_before = next(
            artifact
            for artifact in _timeline(client, analyst, run["id"])["artifacts"]
            if artifact["id"] == cards[TECHNIQUE]["id"]
        )
        target_revision = hypotheses[str(views[target].card.id)]["revision_id"]
        note = "please clarify benign baseline"

        changes = _h1(
            client,
            reviewer,
            run["id"],
            cards[target],
            views[target].card.id,
            target_revision,
            "REQUEST_CHANGES",
            note=note,
        )
        assert changes.status_code == 200, changes.text
        assert changes.json()["run"]["status"] == "RUNNING"
        assert changes.json()["run"]["currentStage"] == "S2"
        assert changes.json()["hypothesisStatus"] == "PROPOSED"

        rc_timeline = _timeline(client, analyst, run["id"])
        rc_status = {
            artifact["id"]: artifact["status"] for artifact in rc_timeline["artifacts"]
        }
        assert rc_status[cards[TECHNIQUE]["id"]] == "ACCEPTED"
        assert rc_status[cards[target]["id"]] == "SUPERSEDED"
        assert rc_status[cards[TECHNIQUE]["id"]] == "ACCEPTED"
        h1_row = next(
            g
            for g in _gate_rows(migrator, run["id"])
            if g["gate"] == "H1" and str(g["artifact_id"]) == cards[target]["id"]
        )
        assert h1_row["details"]["note"] == note
        assert h1_row["details"]["noteDigest"] == hashlib.sha256(note.encode()).hexdigest()
        assert h1_row["details"]["techniqueId"] == target

        s2 = _advance(client, analyst, changes.json()["run"], key="mix-r1-s2")
        assert s2.status_code == 200, s2.text
        assert s2.json()["gateResult"]["outcome"] == "PASS"
        s3 = _advance(client, analyst, s2.json()["run"], key="mix-r1-s3")
        assert s3.status_code == 200, s3.text
        assert s3.json()["gateResult"]["outcome"] == "GO"
        s4 = _advance(client, analyst, s3.json()["run"], key="mix-r1-s4")
        assert s4.status_code == 200, s4.text
        assert s4.json()["gateResult"]["outcome"] == "PASS"
        assert (s4.json()["run"]["status"], s4.json()["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H1",
        )

        after = _timeline(client, analyst, run["id"])
        by_type: dict[str, list[dict[str, Any]]] = {}
        for artifact in after["artifacts"]:
            by_type.setdefault(artifact["artifactType"], []).append(artifact)
        proposals = parse_hypothesis_batch(by_type["HYPOTHESIS_PROPOSAL"][-1])
        assert [item.techniqueId for item in proposals.proposals] == [target]
        assert by_type["HYPOTHESIS_PROPOSAL"][-1]["body"]["reviewNote"] == note
        plan = parse_hunt_plan(by_type["HUNT_PLAN"][-1])
        assert [story.techniqueId for story in plan.stories] == [target]
        assert plan.reviewNote == note
        drafts = parse_query_draft_batch(by_type["QUERY_DRAFT"][-1])
        assert len(drafts.drafts) == 1
        assert drafts.reviewNote == note
        new_cards = [
            artifact
            for artifact in by_type["HUNT_HYPOTHESIS_CARD_VIEW"]
            if artifact["status"] == "PROPOSED"
            and artifact["id"] not in original_card_ids
        ]
        assert len(new_cards) == 1
        assert parse_card_view(new_cards[0]).card.techniqueId == target
        assert new_cards[0]["parentArtifactId"] == cards[target]["id"]
        assert new_cards[0]["body"]["reviewNote"] == note
        accepted_artifact_after = next(
            artifact
            for artifact in after["artifacts"]
            if artifact["id"] == cards[TECHNIQUE]["id"]
        )
        assert accepted_artifact_after["status"] == "ACCEPTED"
        assert accepted_artifact_after["digest"] == accepted_artifact_before["digest"]
        assert accepted_artifact_after["revisionId"] == accepted_artifact_before["revisionId"]
        hyp_status = {row["technique_id"]: row["status"] for row in _hypotheses(migrator)}
        assert hyp_status == {TECHNIQUE: "ACCEPTED", target: "PROPOSED"}
        target_hyp = next(
            row for row in _hypotheses(migrator) if row["technique_id"] == target
        )
        assert target_hyp["revision_id"] == target_revision
        assert len([g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"]) == 2

        new_view = parse_card_view(new_cards[0])
        final_accept = _h1(
            client,
            reviewer,
            run["id"],
            new_cards[0],
            new_view.card.id,
            target_hyp["revision_id"],
            "ACCEPT",
            note="revised card accepted",
        )
        assert final_accept.status_code == 200, final_accept.text
        assert final_accept.json()["run"]["status"] == "RUNNING"
        assert final_accept.json()["run"]["currentStage"] == "S6"
        assert all(row["status"] == "ACCEPTED" for row in _hypotheses(migrator))


@db
def test_db_p1_2_s4_uses_only_pinned_attachment_after_later_feed_item(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _to_s2(client, analyst)
        _insert_foreign_feed_item(migrator)
        s3 = _advance(client, analyst, run, key="pinned-s3")
        assert s3.status_code == 200, s3.text
        assert s3.json()["gateResult"]["outcome"] == "GO"
        s4 = _advance(client, analyst, s3.json()["run"], key="pinned-s4")
        assert s4.status_code == 200, s4.text
        assert s4.json()["gateResult"]["outcome"] == "PASS"
        timeline = _timeline(client, analyst, run["id"])
        draft_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "QUERY_DRAFT"
        )
        drafts = parse_query_draft_batch(draft_artifact)
        assert len(drafts.drafts) == 2
        for draft in drafts.drafts:
            assert "powershell" in draft.query
            assert "svchost" in draft.query
            assert "explorer" not in draft.query
            assert "WINWORD" not in draft.query
        cards = [
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        ]
        assert len(cards) == 2
        for card in cards:
            query = parse_card_view(card).card.aqlDraft.query
            assert "powershell" in query and "explorer" not in query


@db
def test_db_p1_2_missing_pinned_attachment_fails_closed_not_foreign(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _to_s2(client, analyst)
        _insert_foreign_feed_item(migrator)
        _delete_pinned_feed_item(migrator)
        s3 = _advance(client, analyst, run, key="pinned-s3")
        assert s3.status_code == 200, s3.text
        assert s3.json()["gateResult"]["outcome"] == "GO"
        s4 = _advance(client, analyst, s3.json()["run"], key="pinned-s4")
        assert s4.status_code == 409, s4.text
        assert s4.json()["code"] == "CONFLICT"
        timeline = _timeline(client, analyst, run["id"])
        assert not [
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] in ("QUERY_DRAFT", "HUNT_HYPOTHESIS_CARD_VIEW")
        ]
        assert _hypotheses(migrator) == []
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "G4"] == []
        assert timeline["run"]["currentStage"] == "S4"


@db
def test_db_p1_3_m10_route_denies_harness_card_and_h1_remains_available(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)
        timeline = _timeline(client, analyst, run["id"])
        card_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        view = parse_card_view(card_artifact)
        hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        m10_url = (
            f"/api/analyst/v1/customers/{CUSTOMER_A}/hunting/hypotheses/"
            f"{view.card.id}/decisions"
        )
        bypass = client.post(
            m10_url,
            headers=reviewer,
            json={
                "expectedRevisionId": str(hypothesis["revision_id"]),
                "decision": "ACCEPT",
            },
        )
        assert bypass.status_code == 409, bypass.text
        assert bypass.json()["code"] == "CONFLICT"
        stored = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        assert stored["status"] == "PROPOSED"
        assert stored["revision_id"] == hypothesis["revision_id"]
        after_bypass = _timeline(client, analyst, run["id"])
        statuses = {artifact["id"]: artifact["status"] for artifact in after_bypass["artifacts"]}
        assert statuses[card_artifact["id"]] == "PROPOSED"
        assert after_bypass["run"]["status"] == "WAITING_HUMAN"
        assert after_bypass["run"]["currentStage"] == "H1"
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"] == []
        with migrator.connect() as connection:
            feedback_count = connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one()
        assert feedback_count == 0
        denied_audits = _audits(
            migrator,
            action="HUNT_HYPOTHESIS_HARNESS_ROUTE_DENIED",
            customer=CUSTOMER_A,
        )
        assert denied_audits
        assert any(
            row["object_id"] == view.card.id for row in denied_audits
        )

        allowed = _h1(
            client,
            reviewer,
            run["id"],
            card_artifact,
            view.card.id,
            hypothesis["revision_id"],
            "ACCEPT",
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["hypothesisStatus"] == "ACCEPTED"


@db
def test_db_p2_1_requester_cannot_review_own_run(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        requester = _headers(SELF_A)
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        created = _create(client, requester)
        assert created.status_code == 201, created.text
        run = created.json()
        assert run["requestedBy"] == str(SELF_A)
        s0 = _advance(client, analyst, run, key="req-s0", body=_context_body(run))
        assert s0.status_code == 200, s0.text
        run = s0.json()["run"]
        for key in ("req-s1", "req-s2", "req-s3", "req-s4"):
            response = _advance(client, analyst, run, key=key)
            assert response.status_code == 200, response.text
            run = response.json()["run"]
        assert (run["status"], run["currentStage"]) == ("WAITING_HUMAN", "H1")
        timeline = _timeline(client, analyst, run["id"])
        card_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        view = parse_card_view(card_artifact)
        hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )

        denied = _h1(
            client,
            requester,
            run["id"],
            card_artifact,
            view.card.id,
            hypothesis["revision_id"],
            "ACCEPT",
        )
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "FORBIDDEN"
        assert all(row["status"] == "PROPOSED" for row in _hypotheses(migrator))
        after_denied = _timeline(client, analyst, run["id"])
        statuses = {artifact["id"]: artifact["status"] for artifact in after_denied["artifacts"]}
        assert statuses[card_artifact["id"]] == "PROPOSED"
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"] == []
        with migrator.connect() as connection:
            feedback_count = connection.execute(
                text(
                    "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                    "WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one()
        assert feedback_count == 0
        assert _audits(
            migrator,
            run_id=run["id"],
            action="HARNESS_SELF_REVIEW_DENIED",
        )
        allowed = _h1(
            client,
            reviewer,
            run["id"],
            card_artifact,
            view.card.id,
            hypothesis["revision_id"],
            "ACCEPT",
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["hypothesisStatus"] == "ACCEPTED"


@db
def test_db_p2_2_request_changes_note_stored_and_visible_in_rework(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)
        timeline = _timeline(client, analyst, run["id"])
        original_card_ids = {
            artifact["id"]
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        }
        card_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        view = parse_card_view(card_artifact)
        hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        note = "please clarify benign baseline"
        changes = _h1(
            client,
            reviewer,
            run["id"],
            card_artifact,
            view.card.id,
            hypothesis["revision_id"],
            "REQUEST_CHANGES",
            note=note,
        )
        assert changes.status_code == 200, changes.text
        h1_row = next(
            g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"
        )
        assert h1_row["details"]["note"] == note
        assert h1_row["details"]["noteDigest"] == hashlib.sha256(note.encode()).hexdigest()
        assert h1_row["details"]["techniqueId"] == view.card.techniqueId

        s2 = _advance(client, analyst, changes.json()["run"], key="note-s2")
        assert s2.status_code == 200, s2.text
        s3 = _advance(client, analyst, s2.json()["run"], key="note-s3")
        assert s3.status_code == 200, s3.text
        s4 = _advance(client, analyst, s3.json()["run"], key="note-s4")
        assert s4.status_code == 200, s4.text
        after = _timeline(client, analyst, run["id"])
        by_type: dict[str, list[dict[str, Any]]] = {}
        for artifact in after["artifacts"]:
            by_type.setdefault(artifact["artifactType"], []).append(artifact)
        assert by_type["HYPOTHESIS_PROPOSAL"][-1]["body"]["reviewNote"] == note
        assert parse_hunt_plan(by_type["HUNT_PLAN"][-1]).reviewNote == note
        assert parse_query_draft_batch(by_type["QUERY_DRAFT"][-1]).reviewNote == note
        new_cards = [
            artifact
            for artifact in by_type["HUNT_HYPOTHESIS_CARD_VIEW"]
            if artifact["status"] == "PROPOSED"
            and artifact["id"] not in original_card_ids
        ]
        assert len(new_cards) == 1
        assert new_cards[0]["body"]["reviewNote"] == note
        assert note in json.dumps([artifact["body"] for artifact in after["artifacts"]])


@db
def test_db_h1_request_changes_requires_note_without_mutations(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)
        timeline_before = _timeline(client, analyst, run["id"])
        card_artifact = next(
            artifact
            for artifact in timeline_before["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        view = parse_card_view(card_artifact)
        hypotheses_before = [dict(row) for row in _hypotheses(migrator)]
        hypothesis = next(
            row for row in hypotheses_before if str(row["id"]) == str(view.card.id)
        )

        def feedback_count() -> int:
            with migrator.connect() as connection:
                return int(
                    connection.execute(
                        text(
                            "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                            "WHERE customer_id = :c"
                        ),
                        {"c": CUSTOMER_A},
                    ).scalar_one()
                )

        def snapshot() -> tuple[Any, ...]:
            return (
                _timeline(client, analyst, run["id"]),
                [dict(row) for row in _hypotheses(migrator)],
                [dict(row) for row in _gate_rows(migrator, run["id"])],
                [dict(row) for row in _audits(migrator, run_id=run["id"])],
                [dict(row) for row in _audits(migrator, customer=CUSTOMER_A)],
                feedback_count(),
            )

        before = snapshot()
        assert before[0]["run"]["status"] == "WAITING_HUMAN"
        assert before[0]["run"]["currentStage"] == "H1"
        url = f"{_runs_url()}/{run['id']}/h1/decisions"
        base = {
            "artifactId": card_artifact["id"],
            "expectedArtifactDigest": card_artifact["digest"],
            "hypothesisId": str(view.card.id),
            "expectedRevisionId": str(hypothesis["revision_id"]),
            "decision": "REQUEST_CHANGES",
        }
        invalid_bodies: tuple[dict[str, Any], ...] = (
            base,
            {**base, "note": None},
            {**base, "note": ""},
            {**base, "note": "   "},
            {**base, "note": "\t\n  "},
        )
        for payload in invalid_bodies:
            response = client.post(url, headers=reviewer, json=payload)
            assert response.status_code == 422, response.text
            assert response.json()["code"] == "VALIDATION"
            assert snapshot() == before

        identity = Identity(
            user_id=REVIEWER_A,
            email=_user_email(REVIEWER_A),
            display_name="h05 reviewer",
            roles=("REVIEWER",),
            customer_ids=(CUSTOMER_A,),
        )
        for note in (None, "   "):
            unvalidated = H1DecisionRequest.model_construct(
                artifactId=uuid.UUID(card_artifact["id"]),
                expectedArtifactDigest=card_artifact["digest"],
                hypothesisId=view.card.id,
                expectedRevisionId=hypothesis["revision_id"],
                decision="REQUEST_CHANGES",
                note=note,
            )
            with Session(runtime) as session, pytest.raises(
                AppValidationError
            ) as direct:
                decide_h1(
                    session,
                    identity,
                    customer_id=CUSTOMER_A,
                    run_id=uuid.UUID(run["id"]),
                    request=unvalidated,
                )
            assert direct.value.status_code == 422
            assert snapshot() == before

        note = "please clarify benign baseline"
        changes = _h1(
            client,
            reviewer,
            run["id"],
            card_artifact,
            view.card.id,
            hypothesis["revision_id"],
            "REQUEST_CHANGES",
            note=f"  {note}  ",
        )
        assert changes.status_code == 200, changes.text
        body = changes.json()
        assert body["decision"] == "REQUEST_CHANGES"
        assert body["round"] == 1
        assert body["hypothesisStatus"] == "PROPOSED"
        assert body["run"]["status"] == "RUNNING"
        assert body["run"]["currentStage"] == "S2"
        assert body["gateResult"]["details"]["note"] == note
        assert body["gateResult"]["details"]["noteDigest"] == hashlib.sha256(
            note.encode()
        ).hexdigest()
        after = _timeline(client, analyst, run["id"])
        statuses = {artifact["id"]: artifact["status"] for artifact in after["artifacts"]}
        assert statuses[card_artifact["id"]] == "SUPERSEDED"
        h1_rows = [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H1"]
        assert len(h1_rows) == 1
        assert h1_rows[0]["details"]["note"] == note
        assert h1_rows[0]["details"]["noteDigest"] == hashlib.sha256(
            note.encode()
        ).hexdigest()
        stored = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        assert stored["status"] == "PROPOSED"


@db
def test_db_h1_accept_without_note_is_200_and_repeat_is_409_and_invalid_decision_422(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run, _ = _to_h1(client, analyst)
        timeline = _timeline(client, analyst, run["id"])
        card_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        view = parse_card_view(card_artifact)
        hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        url = f"{_runs_url()}/{run['id']}/h1/decisions"
        base = {
            "artifactId": card_artifact["id"],
            "expectedArtifactDigest": card_artifact["digest"],
            "hypothesisId": str(view.card.id),
            "expectedRevisionId": str(hypothesis["revision_id"]),
        }
        wrong = client.post(
            url, headers=reviewer, json={**base, "decision": "APPROVE"}
        )
        assert wrong.status_code == 422, wrong.text
        assert wrong.json()["code"] == "VALIDATION"
        accepted = client.post(
            url, headers=reviewer, json={**base, "decision": "ACCEPT"}
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["hypothesisStatus"] == "ACCEPTED"
        assert accepted.json()["run"]["status"] == "WAITING_HUMAN"
        assert accepted.json()["run"]["currentStage"] == "H1"
        repeat_accept = client.post(
            url, headers=reviewer, json={**base, "decision": "ACCEPT"}
        )
        assert repeat_accept.status_code == 409, repeat_accept.text


@db
def test_db_h1_self_review_403_and_reject_without_note_then_repeat_409(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        requester = _headers(SELF_A)
        reviewer = _headers(REVIEWER_A)
        created = _create(client, requester)
        assert created.status_code == 201, created.text
        self_run = created.json()
        s0 = _advance(
            client, analyst, self_run, key="self-s0", body=_context_body(self_run)
        )
        assert s0.status_code == 200, s0.text
        self_run = s0.json()["run"]
        for key in ("self-s1", "self-s2", "self-s3", "self-s4"):
            step = _advance(client, analyst, self_run, key=key)
            assert step.status_code == 200, step.text
            self_run = step.json()["run"]
        assert (self_run["status"], self_run["currentStage"]) == ("WAITING_HUMAN", "H1")
        self_timeline = _timeline(client, analyst, self_run["id"])
        self_card = next(
            artifact
            for artifact in self_timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        self_view = parse_card_view(self_card)
        self_hypothesis = next(
            row
            for row in _hypotheses(migrator)
            if str(row["id"]) == str(self_view.card.id)
        )
        self_url = f"{_runs_url()}/{self_run['id']}/h1/decisions"
        self_base = {
            "artifactId": self_card["id"],
            "expectedArtifactDigest": self_card["digest"],
            "hypothesisId": str(self_view.card.id),
            "expectedRevisionId": str(self_hypothesis["revision_id"]),
        }
        self_review = client.post(
            self_url, headers=requester, json={**self_base, "decision": "REJECT"}
        )
        assert self_review.status_code == 403, self_review.text
        assert self_review.json()["code"] == "FORBIDDEN"
        assert [g for g in _gate_rows(migrator, self_run["id"]) if g["gate"] == "H1"] == []
        rejected = client.post(
            self_url, headers=reviewer, json={**self_base, "decision": "REJECT"}
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["hypothesisStatus"] == "REJECTED"
        repeat_reject = client.post(
            self_url, headers=reviewer, json={**self_base, "decision": "REJECT"}
        )
        assert repeat_reject.status_code == 409, repeat_reject.text


@db
def test_db_g4_fail_never_creates_card_and_stops_after_one_rework(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    _set_sigma_attachment(migrator, PINNED_SIGMA_RULE)
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _to_s2(client, analyst)
        # A newer approved inventory now exists; S3/S4 must stay on the pinned v1.
        _insert_inventory_v2(migrator)
        s3 = _advance(client, analyst, run, key="s3")
        assert s3.status_code == 200, s3.text
        s3_body = s3.json()
        assert s3_body["gateResult"]["outcome"] == "GO"
        run = s3_body["run"]

        first = _advance(client, analyst, run, key="s4-1")
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["gateResult"]["gate"] == "G4"
        assert first_body["gateResult"]["outcome"] == "FAIL"
        assert first_body["gateResult"]["reasonCode"] == "STATIC_CHECK_FAILED"
        assert "UNKNOWN_FIELD" in first_body["gateResult"]["details"]["failures"]
        assert first_body["gateResult"]["details"]["repairRound"] == 1
        assert first_body["gateResult"]["details"]["repairLimit"] == 1
        assert (first_body["run"]["status"], first_body["run"]["currentStage"]) == (
            "RUNNING",
            "S4",
        )
        timeline = _timeline(client, analyst, run["id"])
        assert not [
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] in ("HUNT_HYPOTHESIS_CARD_VIEW",)
        ]
        assert _hypotheses(migrator) == []
        stage_failed = [
            event
            for event in timeline["events"]
            if event["eventType"] == "STAGE_FAILED"
            and event["payload"].get("gate") == "G4"
        ]
        assert len(stage_failed) == 1
        assert stage_failed[0]["payload"]["repairRound"] == 1
        assert stage_failed[0]["payload"]["repairLimit"] == 1
        draft_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "QUERY_DRAFT"
        )
        draft_batch = parse_query_draft_batch(draft_artifact)
        assert draft_batch.drafts[0].staticCheck == "FAIL"
        assert "NewField" in draft_batch.drafts[0].query

        second = _advance(client, analyst, first_body["run"], key="s4-2")
        assert second.status_code == 200, second.text
        second_body = second.json()
        assert second_body["gateResult"]["gate"] == "G4"
        assert second_body["gateResult"]["outcome"] == "FAIL"
        assert "repairRound" not in second_body["gateResult"]["details"]
        assert (second_body["run"]["status"], second_body["run"]["currentStage"]) == (
            "NO_GO",
            "DONE",
        )
        final_timeline = _timeline(client, analyst, run["id"])
        assert not [
            artifact
            for artifact in final_timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        ]
        assert _hypotheses(migrator) == []
        g4_rows = [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "G4"]
        assert [row["outcome"] for row in g4_rows] == ["FAIL", "FAIL"]

        # Same rule against the newer (current) inventory would have passed.
        current_drafts = _drafts(
            sigma=PINNED_SIGMA_RULE,
            content=_inventory(fields=("CommandLine", "Image", "ParentImage", "NewField")),
        )
        assert current_drafts.drafts[0].staticCheck == "PASS"


@db
def test_db_g3_no_go_emits_visibility_gap_and_no_queries_or_cards(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_B)
        created = _create(client, analyst, customer=CUSTOMER_B)
        assert created.status_code == 201, created.text
        run = created.json()
        s0 = _advance(
            client, analyst, run, key="s0", body=_context_body(run), customer=CUSTOMER_B
        )
        assert s0.status_code == 200, s0.text
        run = s0.json()["run"]
        s1 = _advance(client, analyst, run, key="s1", customer=CUSTOMER_B)
        assert s1.status_code == 200, s1.text
        run = s1.json()["run"]
        s2 = _advance(client, analyst, run, key="s2", customer=CUSTOMER_B)
        assert s2.status_code == 200, s2.text
        assert s2.json()["gateResult"]["outcome"] == "PASS"
        run = s2.json()["run"]

        s3 = _advance(client, analyst, run, key="s3", customer=CUSTOMER_B)
        assert s3.status_code == 200, s3.text
        body = s3.json()
        gate = body["gateResult"]
        assert gate["gate"] == "G3"
        assert gate["outcome"] == "NO_GO"
        assert gate["reasonCode"] == "TELEMETRY_GAP"
        assert gate["details"]["visibilityGap"] is True
        assert gate["details"]["typedOutcome"] == "VISIBILITY_GAP"
        assert gate["details"]["telemetryGaps"] == ["synthetic_vpn"]
        assert (body["run"]["status"], body["run"]["currentStage"]) == (
            "RUNNING",
            "S7",
        )
        assert body["artifact"]["artifactType"] == "HUNT_PLAN"
        plan = parse_hunt_plan(body["artifact"])
        assert plan.feasibility == "NO-GO"
        assert plan.telemetryGaps == ("synthetic_vpn",)

        timeline = _timeline(client, analyst, run["id"], customer=CUSTOMER_B)
        assert not [
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] in ("QUERY_DRAFT", "HUNT_HYPOTHESIS_CARD_VIEW")
        ]
        assert _hypotheses(migrator, CUSTOMER_B) == []
        s4 = _advance(
            client, analyst, body["run"], key="s4", customer=CUSTOMER_B
        )
        assert s4.status_code == 200, s4.text
        s4_body = s4.json()
        assert s4_body["artifact"]["artifactType"] == "HUNT_REPORT_DRAFT"
        assert s4_body["artifact"]["body"]["typedOutcomes"] == ["VISIBILITY_GAP"]
        assert (s4_body["run"]["status"], s4_body["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H3",
        )
        after = _advance(
            client, analyst, s4_body["run"], key="s5", customer=CUSTOMER_B
        )
        assert after.status_code == 409, after.text
        assert after.json()["code"] == "CONFLICT"

@db
def test_db_report_run_context_draft_matches_s0_pins_and_is_tenant_scoped(
    seeded: tuple[Engine, Engine],
) -> None:
    with _client() as client:
        analyst = _headers(ANALYST_A)
        url = (
            f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/"
            f"report-run-context?report_id={REPORT_A}"
        )
        response = client.get(url, headers=analyst)
        assert response.status_code == 200, response.text
        draft = response.json()
        expected = _context_body(
            {
                "customerId": str(CUSTOMER_A),
                "id": str(RUN_ID),
                "triggerRef": REPORT_REF,
                "budgetLimits": BUDGET,
            }
        )
        for key in (
            "reportId",
            "reportRevisionId",
            "reportDigest",
            "profileRevisionId",
            "profileDigest",
            "inventoryRevisionId",
            "inventoryDigest",
            "relevance",
            "stageSetVersion",
        ):
            assert draft[key] == expected[key], key
        assert draft["scope"] == {"assets": [], "segments": [], "exclusions": []}
        assert draft["trigger"]["kind"] == "REPORT_REVISION"
        assert draft["trigger"]["triggerDigest"] == expected["trigger"]["triggerDigest"]
        assert {
            key: value
            for key, value in draft["trigger"]["ref"].items()
            if value is not None
        } == REPORT_REF
        assert draft["relevance"]["outcome"] == "MATCH"

        reviewer = client.get(url, headers=_headers(REVIEWER_A))
        assert reviewer.status_code == 200, reviewer.text
        foreign = client.get(url, headers=_headers(REVIEWER_B))
        assert foreign.status_code == 404, foreign.text
        analyst_b = _headers(ANALYST_B)
        assert (
            client.get(
                f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/"
                f"report-run-context?report_id={REPORT_A}",
                headers=analyst_b,
            ).status_code
            == 404
        )
        missing = client.get(
            f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/"
            f"report-run-context?report_id={uuid.uuid4()}",
            headers=analyst,
        )
        assert missing.status_code == 404, missing.text


def _runtime_access_denials(
    engine: Engine,
    *,
    actor_id: uuid.UUID,
    customer_ids: tuple[uuid.UUID, ...],
) -> list[Mapping[str, Any]]:
    identity = Identity(
        user_id=actor_id,
        email=_user_email(actor_id),
        display_name="h08 runtime audit",
        roles=(),
        customer_ids=customer_ids,
    )
    with Session(engine) as session, session.begin():
        apply_identity_scope(session, identity)
        rows = session.execute(
            text(
                "SELECT actor_id, action, customer_id, object_id, payload "
                "FROM governance.audit_events "
                "WHERE action = 'HARNESS_ACCESS_DENIED' AND actor_id = :actor"
            ),
            {"actor": actor_id},
        ).mappings()
        return [dict(row) for row in rows]


@db
def test_db_report_run_context_denials_are_audited_and_tenant_scoped(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    url = (
        f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/"
        f"report-run-context?report_id={REPORT_A}"
    )
    endpoint = (
        f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/report-run-context"
    )
    with migrator.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                "VALUES (:id, :email, 'h08 roleless', true) ON CONFLICT DO NOTHING"
            ),
            {"id": ROLELESS_A, "email": _user_email(ROLELESS_A)},
        )
        connection.execute(
            text(
                "INSERT INTO identity.customer_access "
                "(user_id, customer_id, access_level) VALUES (:id, :customer, 'write') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": ROLELESS_A, "customer": CUSTOMER_A},
        )
    try:
        with _client() as client:
            for headers in (_headers(ANALYST_A), _headers(REVIEWER_A)):
                ok = client.get(url, headers=headers)
                assert ok.status_code == 200, ok.text
            with migrator.connect() as connection:
                assert (
                    connection.execute(
                        text(
                            "SELECT count(*) FROM governance.audit_events "
                            "WHERE action = 'HARNESS_ACCESS_DENIED' "
                            "AND actor_id IN (:u1, :u2)"
                        ),
                        {"u1": ANALYST_A, "u2": REVIEWER_A},
                    ).scalar_one()
                    == 0
                )
            foreign = client.get(url, headers=_headers(ANALYST_B))
            assert foreign.status_code == 404, foreign.text
            roleless = client.get(url, headers=_headers(ROLELESS_A))
            assert roleless.status_code == 403, roleless.text
        with migrator.connect() as connection:
            rows = {
                row["actor_id"]: row
                for row in connection.execute(
                    text(
                        "SELECT actor_id, action, object_type, object_id, customer_id, "
                        "attempted_customer_id, correlation_id, payload "
                        "FROM governance.audit_events "
                        "WHERE action = 'HARNESS_ACCESS_DENIED' "
                        "AND actor_id IN (:analyst_b, :roleless)"
                    ),
                    {"analyst_b": ANALYST_B, "roleless": ROLELESS_A},
                ).mappings()
            }
        assert set(rows) == {ANALYST_B, ROLELESS_A}
        tenant = rows[ANALYST_B]
        assert tenant["action"] == "HARNESS_ACCESS_DENIED"
        assert tenant["object_type"] == "harness_runs"
        assert tenant["object_id"] == CUSTOMER_A
        assert tenant["customer_id"] is None
        assert tenant["attempted_customer_id"] == CUSTOMER_A
        assert tenant["payload"] == {
            "reason": "TENANT_SCOPE",
            "endpoint": endpoint,
            "method": "GET",
        }
        role = rows[ROLELESS_A]
        assert role["action"] == "HARNESS_ACCESS_DENIED"
        assert role["object_type"] == "harness_runs"
        assert role["object_id"] == CUSTOMER_A
        assert role["customer_id"] == CUSTOMER_A
        assert role["attempted_customer_id"] is None
        assert role["payload"] == {
            "reason": "ROLE_DENIED",
            "endpoint": endpoint,
            "method": "GET",
        }
        # RLS: the role denial belongs to tenant A and is visible only there;
        # the tenant-scope denial has no customer and stays hidden from runtime.
        role_visible = _runtime_access_denials(
            runtime, actor_id=ROLELESS_A, customer_ids=(CUSTOMER_A,)
        )
        assert len(role_visible) == 1
        assert role_visible[0]["payload"]["reason"] == "ROLE_DENIED"
        assert role_visible[0]["customer_id"] == CUSTOMER_A
        assert (
            _runtime_access_denials(
                runtime, actor_id=ROLELESS_A, customer_ids=(CUSTOMER_B,)
            )
            == []
        )
        assert (
            _runtime_access_denials(
                runtime, actor_id=ANALYST_B, customer_ids=(CUSTOMER_B,)
            )
            == []
        )
        with migrator.connect() as connection:
            counts = connection.execute(
                text(
                    "SELECT "
                    "(SELECT count(*) FROM harness.runs WHERE customer_id = :a) AS runs, "
                    "(SELECT count(*) FROM harness.artifacts WHERE customer_id = :a) AS artifacts, "
                    "(SELECT count(*) FROM hunting.hunt_hypotheses "
                    "WHERE customer_id = :a) AS hypotheses, "
                    "(SELECT count(*) FROM products.products WHERE customer_id = :a) AS products, "
                    "(SELECT count(*) FROM memory.records WHERE customer_id = :a) AS memory"
                ),
                {"a": CUSTOMER_A},
            ).mappings().one()
        assert dict(counts) == {
            "runs": 0,
            "artifacts": 0,
            "hypotheses": 0,
            "products": 0,
            "memory": 0,
        }
    finally:
        with migrator.begin() as connection:
            connection.execute(
                text("ALTER TABLE governance.audit_events DISABLE TRIGGER USER")
            )
            connection.execute(
                text(
                    "DELETE FROM governance.audit_events "
                    "WHERE action = 'HARNESS_ACCESS_DENIED' "
                    "AND actor_id IN (:analyst_b, :roleless)"
                ),
                {"analyst_b": ANALYST_B, "roleless": ROLELESS_A},
            )
            connection.execute(
                text("ALTER TABLE governance.audit_events ENABLE TRIGGER USER")
            )
            connection.execute(
                text("DELETE FROM identity.customer_access WHERE user_id = :id"),
                {"id": ROLELESS_A},
            )
            connection.execute(
                text("DELETE FROM identity.users WHERE id = :id"),
                {"id": ROLELESS_A},
            )
