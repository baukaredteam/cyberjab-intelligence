"""M14-04 S3 + G3 v2: HuntPlanV2, coverage recomputation, UNKNOWN fallback.

All identifiers, quotes, inventory records and ledger rows are synthetic.
"""

from __future__ import annotations

import copy
import inspect
import json
import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.modules.harness import gates
from app.modules.harness.artifact_store import seal_stage_artifact
from app.modules.harness.contracts import (
    AdvanceArtifact,
    AdvanceRequest,
    HuntPlan,
    HuntPlanV2,
    HypothesisProposalBatch,
    HypothesisProposalV2,
    PlanRequirementV2,
    RunContext,
    Scope,
    StageArtifactInvalid,
    digest_body,
    seal_hypothesis_proposal_v2,
)
from app.modules.harness.gates import (
    evaluate_g3,
    evaluate_g5,
    evaluate_gate,
    parse_hunt_plan,
    parse_hunt_plan_v2,
)
from app.modules.harness.hypothesis_evaluation import (
    assess_coverage,
    plan_v2_requirements,
    score_assessment,
)
from app.modules.harness.hypothesis_ledger import LedgerRow
from app.modules.harness.orchestrator import Orchestrator
from app.modules.harness.run_service import fetch_artifacts, fetch_gate_results
from app.modules.harness.stages.planner import build_hunt_plan_v2
from app.modules.hunting.attack_telemetry import lookup_telemetry
from app.modules.hunting.hypothesis_assessment import (
    Novelty,
    TelemetryCoverage,
)
from app.modules.identity.scope import apply_identity_scope
from tests import test_m11_s3_s4_h1 as m11
from tests import test_m14_s2_g2 as s2
from tests.m8_llm_spy import socket_guard
from tests.test_m14_s2_g2 import v2_seeded as _m1404_base_seeded

migrator_engine = pytest.fixture(name="migrator_engine")(s2.migrator_engine.__wrapped__)
v2_seeded = pytest.fixture(name="v2_seeded")(_m1404_base_seeded.__wrapped__)
m110 = s2.m11
CUSTOMER_A = s2.CUSTOMER_A
RUN_ID = s2.m11.RUN_ID
NOW = s2.NOW
INTEL_QUESTION = m11.INTEL_QUESTION
V1_PLAN_DIGEST_BASE = "59adc1fd093407d66c18cd8b6a6fcc10fe347c31b54f556235cf32ba1d98b372"


def _context(*, full_inventory: bool = True) -> RunContext:
    return s2._context(full_inventory=full_inventory)


def _inventory(
    *, fields: Sequence[str] | None = None, empty: bool = False, declared: bool = False
) -> dict[str, Any]:
    if empty:
        return {"log_sources": [], "fields": []}
    status = "declared" if declared else "verified"
    names = (
        tuple(fields)
        if fields is not None
        else ("Image", "CommandLine", "ParentImage", "User")
    )
    return {
        "log_sources": [
            {
                "name": "Windows Sysmon",
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": status,
            }
        ],
        "fields": [
            {
                "name": name,
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": status,
            }
            for name in names
        ],
    }


def _proposal(
    technique_id: str,
    *,
    inventory_content: Mapping[str, Any] | None = None,
    context: RunContext | None = None,
    ledger_rows: tuple[LedgerRow, ...] = (),
) -> HypothesisProposalV2:
    return s2._composed(
        technique_id,
        inventory_content=_inventory() if inventory_content is None else inventory_content,
        context=context if context is not None else _context(),
        ledger_rows=ledger_rows,
    )


def _batch(
    proposals: Sequence[HypothesisProposalV2],
    *,
    customer_id: uuid.UUID = CUSTOMER_A,
    run_id: uuid.UUID = RUN_ID,
) -> HypothesisProposalBatch:
    return s2._batch_with(tuple(proposals), customer_id=customer_id, run_id=run_id)


def _artifact(model: Any, *, stage: str = "S3", artifact_type: str = "HUNT_PLAN") -> dict[str, Any]:
    body = model.model_dump(mode="json")
    return {
        "id": uuid.uuid4(),
        "revision_id": uuid.uuid4(),
        "customer_id": CUSTOMER_A,
        "run_id": RUN_ID,
        "stage": stage,
        "artifact_type": artifact_type,
        "body": body,
        "digest": digest_body(body),
    }


def _plan_v2(
    proposals: Sequence[HypothesisProposalV2],
    *,
    inventory_content: Mapping[str, Any] | None = None,
    context: RunContext | None = None,
    intel_question: str = INTEL_QUESTION,
    rework_round: int = 0,
    review_note: str | None = None,
) -> tuple[HypothesisProposalBatch, dict[str, Any], dict[str, Any], HuntPlanV2]:
    inventory = _inventory() if inventory_content is None else inventory_content
    batch = _batch(proposals)
    batch_artifact = _artifact(batch, stage="S2", artifact_type="HYPOTHESIS_PROPOSAL")
    plan = build_hunt_plan_v2(
        context if context is not None else _context(),
        batch_artifact,
        batch,
        inventory,
        intel_question=intel_question,
        clock=lambda: NOW,
        rework_round=rework_round,
        review_note=review_note,
    )
    return batch, batch_artifact, _artifact(plan), plan


def _g3(
    plan_artifact: Mapping[str, Any],
    *,
    inventory_content: Mapping[str, Any] | None = None,
    proposal_batch: HypothesisProposalBatch | None = None,
    inventory_revision_id: uuid.UUID | None = None,
    customer_scope: Scope | None = None,
) -> Any:
    context = _context()
    return evaluate_g3(
        s2._run_row(),
        plan_artifact,
        inventory_content=_inventory() if inventory_content is None else inventory_content,
        inventory_revision_id=inventory_revision_id
        if inventory_revision_id is not None
        else context.inventoryRevisionId,
        customer_scope=customer_scope if customer_scope is not None else context.scope,
        proposal_batch=proposal_batch,
    )


def _res(
    proposal: HypothesisProposalV2,
    *,
    data_required: Sequence[Any] | None = None,
    inventory_content: Mapping[str, Any] | None = None,
    coverage: Any = None,
) -> HypothesisProposalV2:
    """Rebuild one v2 proposal with consistent assessment/coverage/score/digest."""
    values = proposal.model_dump(mode="json")
    assessment = dict(values["assessment"])
    if data_required is not None:
        assessment["dataRequired"] = [
            item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
            for item in data_required
        ]
    if coverage is not None:
        new_coverage = (
            coverage if hasattr(coverage, "status") else TelemetryCoverage.model_validate(coverage)
        )
        assessment["coverage"] = new_coverage.model_dump(mode="json")
    else:
        new_coverage = assess_coverage(
            assessment["dataRequired"],
            _inventory() if inventory_content is None else inventory_content,
            inventory_revision_id=assessment["coverage"]["inventoryRevisionId"],
            inventory_digest=assessment["coverage"]["inventoryDigest"],
        )
        assessment["coverage"] = new_coverage.model_dump(mode="json")
    assessment["tenantFeasibility"] = new_coverage.status
    assessment["score"] = score_assessment(
        new_coverage, Novelty.model_validate(assessment["novelty"])
    ).model_dump(mode="json")
    values["assessment"] = assessment
    return seal_hypothesis_proposal_v2(values)


def _v2_plan_artifact(plan: HuntPlanV2) -> dict[str, Any]:
    sealed = seal_stage_artifact(
        "HUNT_PLAN",
        "S3",
        plan,
        report_id=s2.REPORT_V2,
        report_revision_id=s2.REVISION_V2,
        report_digest=s2.V2_DIGEST,
        profile_revision_id=m11.PROFILE_A,
        inventory_revision_id=plan.inventoryRevisionId,
    )
    return {
        "id": uuid.uuid4(),
        "revision_id": uuid.uuid4(),
        "customer_id": CUSTOMER_A,
        "run_id": RUN_ID,
        "stage": "S3",
        "artifact_type": "HUNT_PLAN",
        "body": sealed.body,
        "digest": sealed.digest,
    }


# --- AC1: v1 byte compatibility ------------------------------------------------


def test_v1_plan_and_g3_remain_byte_compatible() -> None:
    batch, _batch_artifact, plan, plan_artifact = m11._plan_inputs()
    assert plan.schemaVersion == 1
    assert plan_artifact["digest"] == V1_PLAN_DIGEST_BASE
    assert parse_hunt_plan(plan_artifact) == plan
    evaluation = evaluate_g3(
        m11._run(),
        plan_artifact,
        inventory_content=m11._inventory(),
        inventory_revision_id=m11._context().inventoryRevisionId,
        customer_scope=m11._context().scope,
    )
    assert (evaluation.outcome, evaluation.reason_code) == ("GO", "FEASIBILITY_OK")
    assert evaluation.details["visibilityGap"] is False
    assert evaluation.details["typedOutcome"] is None
    assert "schemaVersion" not in evaluation.details
    assert isinstance(batch, HypothesisProposalBatch) and batch.schemaVersion == 1


# --- AC2: v2 plan structure, order, fields, stories, GO -------------------------


def test_v2_plan_ready_order_fields_stories_and_go() -> None:
    context = _context()
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory, context=context)
    batch, batch_artifact, plan_artifact, plan = _plan_v2(
        [proposal],
        inventory_content=inventory,
        context=context,
        rework_round=2,
        review_note="recheck pinned coverage",
    )
    spec = plan_v2_requirements(
        batch.proposals, [p.assessment for p in batch.proposals], inventory
    )
    assert plan.schemaVersion == 2
    assert isinstance(parse_hunt_plan(plan_artifact), HuntPlanV2)
    assert isinstance(parse_hunt_plan_v2(plan_artifact), HuntPlanV2)
    assert plan.hypothesisRef.artifactId == uuid.UUID(str(batch_artifact["id"]))
    assert plan.hypothesisRef.digest == batch_artifact["digest"]
    assert plan.inventoryRevisionId == context.inventoryRevisionId
    assert plan.reworkRound == 2
    assert plan.reviewNote == "recheck pinned coverage"
    assert plan.window.start == NOW.replace(tzinfo=UTC) - timedelta(days=7)
    assert plan.window.end == NOW.replace(tzinfo=UTC)
    assert tuple(plan.requirements) == spec.requirements
    assert len(plan.requirements) == 1
    assert isinstance(plan.requirements[0], PlanRequirementV2)
    assert plan.requirements[0].available is True
    assert plan.requirements[0].dataComponent == "windows_sysmon"
    assert plan.requirements[0].source == "Windows Sysmon"
    assert set(plan.requirements[0].fields) == set(
        lookup_telemetry("T1059.001").requirements[0].fields
    )
    assert plan.telemetryGaps == ()
    assert plan.conditions == ()
    assert plan.feasibility == "GO"
    assert len(plan.stories) == 1
    assert plan.stories[0].id == "story-1"
    assert plan.stories[0].techniqueId == "T1059.001"
    assert plan.stories[0].proposalContentDigest == proposal.contentDigest
    assert plan.stories[0].expectedMalicious == proposal.expectedMalicious
    assert plan.stories[0].expectedBenign == proposal.expectedBenign

    evaluation = _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch)
    assert (evaluation.outcome, evaluation.reason_code) == ("GO", "FEASIBILITY_OK")
    assert evaluation.details["visibilityGap"] is False
    assert evaluation.details["typedOutcome"] is None
    assert evaluation.details["schemaVersion"] == 2
    assert evaluation.details["coverageStatuses"] == ["READY"]
    assert plan_artifact["digest"] == digest_body(plan_artifact["body"])


def test_v2_plan_requirements_preserve_proposals_times_requirements_order() -> None:
    inventory = _inventory()
    first = _proposal("T1059.001", inventory_content=inventory)
    second = _proposal("T1053.005", inventory_content=inventory)
    batch, _, _, plan = _plan_v2([first, second], inventory_content=inventory)
    expected = plan_v2_requirements(
        batch.proposals, [p.assessment for p in batch.proposals], inventory
    )
    assert len(plan.requirements) == 2
    assert tuple(plan.requirements) == expected.requirements
    assert [story.proposalContentDigest for story in plan.stories] == [
        first.contentDigest,
        second.contentDigest,
    ]


# --- AC3: PARTIAL ---------------------------------------------------------------


def test_partial_emits_source_field_gaps_and_conditional_outcome() -> None:
    inventory = _inventory(fields=("Image",))
    proposal = _proposal("T1059.001", inventory_content=inventory)
    batch, _, plan_artifact, plan = _plan_v2([proposal], inventory_content=inventory)
    expected_gaps = tuple(sorted("windows_sysmon:CommandLine" for _ in range(1)))
    assert proposal.assessment.coverage.status == "PARTIAL"
    assert plan.feasibility == "CONDITIONAL"
    assert plan.telemetryGaps == (
        "windows_sysmon:CommandLine",
        "windows_sysmon:ParentImage",
        "windows_sysmon:User",
    )
    assert plan.conditions == tuple(
        sorted(f"PROVIDE_TELEMETRY:{gap}" for gap in plan.telemetryGaps)
    )
    assert all(len(condition) <= 200 for condition in plan.conditions)
    evaluation = _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch)
    assert (evaluation.outcome, evaluation.reason_code) == ("CONDITIONAL", "TELEMETRY_GAP")
    assert evaluation.details["visibilityGap"] is False
    assert evaluation.details["coverageStatuses"] == ["PARTIAL"]
    assert set(expected_gaps) <= set(plan.telemetryGaps)


# --- AC4: BLOCKED ---------------------------------------------------------------


def test_blocked_empty_inventory_is_no_go_visibility_gap() -> None:
    inventory = _inventory(empty=True)
    proposal = _proposal("T1059.001", inventory_content=inventory)
    batch, _, plan_artifact, plan = _plan_v2([proposal], inventory_content=inventory)
    assert proposal.assessment.coverage.status == "BLOCKED"
    assert plan.feasibility == "NO-GO"
    assert plan.telemetryGaps == ("windows_sysmon",)
    assert plan.conditions == ()
    evaluation = _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch)
    assert (evaluation.outcome, evaluation.reason_code) == ("NO_GO", "TELEMETRY_GAP")
    assert evaluation.details["visibilityGap"] is True
    assert evaluation.details["typedOutcome"] == "VISIBILITY_GAP"
    assert evaluation.details["coverageStatuses"] == ["BLOCKED"]


# --- AC5: UNKNOWN legacy source-only --------------------------------------------


def test_unknown_uses_legacy_source_only_and_keeps_unknown_label() -> None:
    for _status, inventory, expected_go, expected_source in (
        (
            "GO",
            {
                "log_sources": [
                    {
                        "name": "synthetic_vpn",
                        "scope": "customer",
                        "source": "synthetic_vpn",
                        "status_code": "verified",
                    }
                ],
                "fields": [],
            },
            True,
            "synthetic_vpn",
        ),
        (
            "NO_GO",
            _inventory(empty=True),
            False,
            "NONE",
        ),
        (
            "NO_GO",
            _inventory(declared=True)
            | {
                "log_sources": [
                    {
                        "name": "synthetic_vpn",
                        "scope": "customer",
                        "source": "synthetic_vpn",
                        "status_code": "declared",
                    }
                ]
            },
            False,
            "NONE",
        ),
    ):
        proposal = _proposal("T1105", inventory_content=inventory)
        assert proposal.assessment.coverage.status == "UNKNOWN"
        assert proposal.assessment.dataRequired == ()
        assert proposal.assessment.score.components.coverage == 0
        batch, _, plan_artifact, plan = _plan_v2([proposal], inventory_content=inventory)
        assert len(plan.requirements) == 1
        assert plan.requirements[0].dataComponent == proposal.logSourceType
        assert plan.requirements[0].fields == ()
        assert plan.requirements[0].available is expected_go
        assert plan.requirements[0].source == expected_source
        evaluation = _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch)
        assert evaluation.details["coverageStatuses"] == ["UNKNOWN"]
        if expected_go:
            assert plan.feasibility == "GO"
            assert (evaluation.outcome, evaluation.reason_code) == ("GO", "FEASIBILITY_OK")
        else:
            assert plan.feasibility == "NO-GO"
            assert (evaluation.outcome, evaluation.reason_code) == (
                "NO_GO",
                "TELEMETRY_GAP",
            )
            assert evaluation.details["visibilityGap"] is True
            assert evaluation.details["typedOutcome"] == "VISIBILITY_GAP"


# --- AC6: mixed batches ---------------------------------------------------------


def test_mixed_batches_are_order_independent_fail_closed_consistent() -> None:
    full = _inventory()
    partial = _inventory(fields=("Image",))
    unknown_available_inventory = {
        "log_sources": [
            {
                "name": "Windows Sysmon",
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": "verified",
            },
            {
                "name": "synthetic_vpn",
                "scope": "customer",
                "source": "synthetic_vpn",
                "status_code": "verified",
            },
        ],
        "fields": [
            {
                "name": "Image",
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": "verified",
            }
        ],
    }
    # READY + UNKNOWN unavailable -> CONDITIONAL with legacy gap only
    ready = _proposal("T1059.001", inventory_content=full)
    unknown_blocked = _proposal("T1105", inventory_content=_inventory(empty=True))
    for ordered in ([ready, unknown_blocked], [unknown_blocked, ready]):
        _, _, plan_artifact, plan = _plan_v2(ordered, inventory_content=full)
        assert plan.feasibility == "CONDITIONAL"
        assert plan.telemetryGaps == ("synthetic_vpn",)
        evaluation = _g3(plan_artifact, inventory_content=full, proposal_batch=_batch(ordered))
        assert (evaluation.outcome, evaluation.reason_code) == (
            "CONDITIONAL",
            "TELEMETRY_GAP",
        )
        assert evaluation.details["visibilityGap"] is False
        assert sorted(evaluation.details["coverageStatuses"]) == ["READY", "UNKNOWN"]

    # PARTIAL + UNKNOWN available -> CONDITIONAL with field gaps only
    part = _proposal("T1059.001", inventory_content=partial)
    unknown_ok = _proposal("T1105", inventory_content=unknown_available_inventory)
    for ordered in ([part, unknown_ok], [unknown_ok, part]):
        _, _, plan_artifact, plan = _plan_v2(
            ordered, inventory_content=unknown_available_inventory
        )
        assert plan.feasibility == "CONDITIONAL"
        assert all(gap.startswith("windows_sysmon:") for gap in plan.telemetryGaps)
        evaluation = _g3(
            plan_artifact,
            inventory_content=unknown_available_inventory,
            proposal_batch=_batch(ordered),
        )
        assert evaluation.outcome == "CONDITIONAL"
        assert sorted(evaluation.details["coverageStatuses"]) == ["PARTIAL", "UNKNOWN"]

    # all BLOCKED -> NO_GO regardless of order
    blocked_a = _proposal("T1059.001", inventory_content=_inventory(empty=True))
    blocked_b = _proposal("T1053.005", inventory_content=_inventory(empty=True))
    for ordered in ([blocked_a, blocked_b], [blocked_b, blocked_a]):
        _, _, plan_artifact, plan = _plan_v2(
            ordered, inventory_content=_inventory(empty=True)
        )
        assert plan.feasibility == "NO-GO"
        evaluation = _g3(
            plan_artifact,
            inventory_content=_inventory(empty=True),
            proposal_batch=_batch(ordered),
        )
        assert (evaluation.outcome, evaluation.reason_code) == ("NO_GO", "TELEMETRY_GAP")
        assert evaluation.details["visibilityGap"] is True


# --- AC7: fail-closed COVERAGE_MISMATCH -----------------------------------------


def _assert_coverage_mismatch(evaluation: Any) -> None:
    assert evaluation.outcome == "NO_GO"
    assert evaluation.reason_code == "COVERAGE_MISMATCH"
    assert evaluation.details["visibilityGap"] is True
    assert evaluation.details["typedOutcome"] == "VISIBILITY_GAP"


@pytest.mark.parametrize(
    "mutation",
    (
        "fields",
        "available",
        "source",
        "telemetryGaps",
        "conditions",
        "feasibility",
    ),
)
def test_g3_v2_rejects_tampered_plan_fields(mutation: str) -> None:
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    batch, _, _plan_artifact, plan = _plan_v2([proposal], inventory_content=inventory)
    update: dict[str, Any] = {}
    if mutation == "fields":
        requirements = tuple(
            req.model_copy(update={"fields": ("ForgedField",)}) for req in plan.requirements
        )
        update["requirements"] = requirements
    elif mutation == "available":
        update["requirements"] = tuple(
            req.model_copy(update={"available": False}) for req in plan.requirements
        )
    elif mutation == "source":
        update["requirements"] = tuple(
            req.model_copy(update={"source": "forged_source"}) for req in plan.requirements
        )
    elif mutation == "telemetryGaps":
        update["telemetryGaps"] = ("forged_gap",)
    elif mutation == "conditions":
        update["conditions"] = ("PROVIDE_TELEMETRY:forged_gap",)
    elif mutation == "feasibility":
        update["feasibility"] = "NO-GO"
    tampered = _v2_plan_artifact(plan.model_copy(update=update))
    evaluation = _g3(tampered, inventory_content=inventory, proposal_batch=batch)
    _assert_coverage_mismatch(evaluation)
    assert evaluation.details["schemaVersion"] == 2


def test_g3_v2_rejects_missing_or_wrong_proposal_batch() -> None:
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    _, _, plan_artifact, _ = _plan_v2([proposal], inventory_content=inventory)
    assert _g3(plan_artifact, inventory_content=inventory).reason_code == "COVERAGE_MISMATCH"
    good_batch = _batch([proposal])
    wrong = good_batch.model_copy(update={"customerId": m11.CUSTOMER_B})
    assert (
        _g3(plan_artifact, inventory_content=inventory, proposal_batch=wrong).reason_code
        == "COVERAGE_MISMATCH"
    )
    v1_batch = m11._batch()
    assert (
        _g3(
            plan_artifact, inventory_content=inventory, proposal_batch=v1_batch
        ).reason_code
        == "COVERAGE_MISMATCH"
    )


@pytest.mark.parametrize("field", ("status", "requirements", "counts", "gapCodes"))
def test_g3_v2_rejects_tampered_stored_coverage(field: str) -> None:
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    stored = proposal.assessment.coverage
    stored_dump = stored.model_dump(mode="json")
    if field == "status":
        stored_dump["status"] = "PARTIAL"
    elif field == "requirements":
        req = dict(stored_dump["requirements"][0])
        req["matchedSource"] = "Forged Sysmon"
        stored_dump["requirements"] = [req]
    elif field == "counts":
        req = dict(stored_dump["requirements"][0])
        req["matchedFields"] = req["matchedFields"][:-1]
        stored_dump["requirements"] = [req]
        stored_dump["matchedFieldCount"] -= 1
    elif field == "gapCodes":
        stored_dump["gapCodes"] = ["FORGED_GAP"]
    tampered = _res(proposal, coverage=stored_dump)
    batch = _batch([tampered])
    _, _, plan_artifact, _ = _plan_v2([tampered], inventory_content=inventory)
    evaluation = _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch)
    _assert_coverage_mismatch(evaluation)


def test_g3_v2_uses_recomputed_coverage_when_plan_matches_stored_tamper() -> None:
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    tampered_coverage = proposal.assessment.coverage.model_dump(mode="json")
    req = dict(tampered_coverage["requirements"][0])
    req["matchedFields"] = req["matchedFields"][:-1]
    tampered_coverage["requirements"] = [req]
    tampered_coverage["matchedFieldCount"] -= 1
    tampered = _res(proposal, coverage=tampered_coverage)
    batch, _, plan_artifact, _ = _plan_v2([tampered], inventory_content=inventory)
    evaluation = _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch)
    _assert_coverage_mismatch(evaluation)


# --- AC8: pin and base failures for v2 ------------------------------------------


def test_g3_v2_preserves_pin_window_scope_story_failures() -> None:
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    batch, _, plan_artifact, plan = _plan_v2([proposal], inventory_content=inventory)
    context = _context()

    def run(**kwargs: Any) -> Any:
        return _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch, **kwargs)

    assert run(inventory_revision_id=uuid.uuid4()).reason_code == "INVENTORY_PIN_MISMATCH"
    assert run(customer_scope=Scope(assets=("other",), segments=(), exclusions=())).reason_code == (
        "SCOPE_OUTSIDE_CUSTOMER"
    )
    bad_window = plan.model_copy(
        update={
            "window": plan.window.model_copy(
                update={"start": plan.window.retentionBound - timedelta(days=1)}
            )
        }
    )
    bad_eval = _g3(
        _v2_plan_artifact(bad_window), inventory_content=inventory, proposal_batch=batch
    )
    assert bad_eval.reason_code == "WINDOW_EXCEEDS_RETENTION"
    no_stories = _v2_plan_artifact(plan.model_copy(update={"stories": ()}))
    assert _g3(no_stories, inventory_content=inventory, proposal_batch=batch).reason_code == (
        "MISSING_STORIES"
    )
    empty_benign = plan.model_copy(
        update={"stories": tuple(s.model_copy(update={"expectedBenign": ""}) for s in plan.stories)}
    )
    assert _g3(
        _v2_plan_artifact(empty_benign), inventory_content=inventory, proposal_batch=batch
    ).reason_code == "MISSING_EXPECTED_BENIGN"
    empty_malicious = plan.model_copy(
        update={
            "stories": tuple(s.model_copy(update={"expectedMalicious": ""}) for s in plan.stories)
        }
    )
    assert _g3(
        _v2_plan_artifact(empty_malicious), inventory_content=inventory, proposal_batch=batch
    ).reason_code == "MISSING_EXPECTED_MALICIOUS"
    assert context.inventoryRevisionId == plan.inventoryRevisionId


# --- AC9: union parser ----------------------------------------------------------


def test_parse_hunt_plan_union_and_strict_version_fields() -> None:
    _, _, _, v1_artifact = m11._plan_inputs()
    assert isinstance(parse_hunt_plan(v1_artifact), HuntPlan)
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    _, _, v2_artifact, _ = _plan_v2([proposal], inventory_content=inventory)
    assert isinstance(parse_hunt_plan(v2_artifact), HuntPlanV2)
    assert isinstance(parse_hunt_plan_v2(v2_artifact), HuntPlanV2)

    v1_with_fields = copy.deepcopy(v1_artifact)
    v1_with_fields["body"]["requirements"][0]["fields"] = ["CommandLine"]
    v1_with_fields["digest"] = digest_body(v1_with_fields["body"])
    with pytest.raises(StageArtifactInvalid):
        parse_hunt_plan(v1_with_fields)

    v2_without_fields = copy.deepcopy(v2_artifact)
    del v2_without_fields["body"]["requirements"][0]["fields"]
    v2_without_fields["digest"] = digest_body(v2_without_fields["body"])
    with pytest.raises(StageArtifactInvalid):
        parse_hunt_plan(v2_without_fields)
    with pytest.raises(StageArtifactInvalid):
        parse_hunt_plan_v2(v2_without_fields)

    bad_version = copy.deepcopy(v2_artifact)
    bad_version["body"]["schemaVersion"] = 3
    bad_version["digest"] = digest_body(bad_version["body"])
    with pytest.raises(StageArtifactInvalid):
        parse_hunt_plan(bad_version)
    with pytest.raises(StageArtifactInvalid):
        parse_hunt_plan_v2(v1_artifact)

    bad_digest = copy.deepcopy(v2_artifact)
    bad_digest["digest"] = "00" * 32
    with pytest.raises(StageArtifactInvalid):
        parse_hunt_plan(bad_digest)


# --- AC10/11: dispatch, G5 union, socket/purity ---------------------------------


def test_evaluate_gate_branches_g3_and_g5_accepts_union() -> None:
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    batch, _, plan_artifact, _plan = _plan_v2([proposal], inventory_content=inventory)
    context = _context()
    evaluation = evaluate_gate(
        "G3",
        s2._run_row(),
        plan_artifact,
        inventory_content=inventory,
        inventory_revision_id=context.inventoryRevisionId,
        customer_scope=context.scope,
        proposal_batch=batch,
    )
    assert (evaluation.outcome, evaluation.reason_code) == ("GO", "FEASIBILITY_OK")
    assert "HuntPlan | HuntPlanV2" in str(
        inspect.signature(evaluate_g5).parameters["plan"].annotation
    )
    _, _, v1_plan, v1_artifact = m11._plan_inputs()
    v1_eval = evaluate_gate(
        "G3",
        m11._run(),
        v1_artifact,
        inventory_content=m11._inventory(),
        inventory_revision_id=m11._context().inventoryRevisionId,
        customer_scope=m11._context().scope,
    )
    assert (v1_eval.outcome, v1_eval.reason_code) == ("GO", "FEASIBILITY_OK")
    assert isinstance(v1_plan, HuntPlan)


def test_v2_planner_and_g3_are_socket_free_and_pure() -> None:
    inventory = _inventory()
    proposal = _proposal("T1059.001", inventory_content=inventory)
    with socket_guard():
        batch, _, plan_artifact, _plan = _plan_v2([proposal], inventory_content=inventory)
        evaluation = _g3(plan_artifact, inventory_content=inventory, proposal_batch=batch)
    assert evaluation.outcome == "GO"
    root = Path(__file__).resolve().parents[1] / "app" / "modules" / "harness"
    for name in ("stages/planner.py", "gates.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert not re.search(r"\b(httpx|requests|urllib|aiohttp|psycopg|sqlalchemy)\b", source)
        assert "memory." not in source
    assert gates.GATE_ARTIFACT_TYPE["G3"] == "HUNT_PLAN"


# --- DB tests ------------------------------------------------------------------


@pytest.fixture
def m1404_seeded(request: pytest.FixtureRequest) -> tuple[Engine, Engine]:
    seeded: tuple[Engine, Engine] = request.getfixturevalue("v2_seeded")
    return seeded


def _v2_context_body(
    run: Mapping[str, Any], inventory_id: uuid.UUID, digest: str
) -> dict[str, Any]:
    body = s2._v2_context_body(run)
    body["inventoryRevisionId"] = str(inventory_id)
    body["inventoryDigest"] = digest
    return body


def _advance_service(
    session: Session,
    *,
    identity: Any,
    run_id: uuid.UUID,
    expected: uuid.UUID,
    key: str,
    env: Mapping[str, str] | None = None,
    body: Mapping[str, Any] | None = None,
) -> Any:
    artifact = None
    if body is not None:
        artifact = AdvanceArtifact.model_validate(
            {"stage": "S0", "artifactType": "RUN_CONTEXT", "body": dict(body)}
        )
    return Orchestrator(
        session, env=env if env is not None else {"HARNESS_HYPOTHESIS_V2": "1"}
    ).advance(
        identity,
        customer_id=CUSTOMER_A,
        run_id=run_id,
        request=AdvanceRequest(
            expectedRevisionId=expected, idempotencyKey=key, artifact=artifact
        ),
    )


def _start_v2_run(
    runtime: Engine,
    *,
    inventory_id: uuid.UUID = s2.INVENTORY_FULL,
    inventory_digest: str = s2.INVENTORY_FULL_DIGEST,
    key_prefix: str = "m1404",
) -> tuple[Any, Any]:
    identity = m110._analyst_identity()
    run = m110._service_run(
        runtime,
        identity,
        trigger_ref={
            "reportId": str(s2.REPORT_V2),
            "reportRevisionId": str(s2.REVISION_V2),
            "reportDigest": s2.V2_DIGEST,
        },
    )
    out: Any = None
    with Session(runtime) as session, session.begin():
        out = _advance_service(
            session,
            identity=identity,
            run_id=run.id,
            expected=run.revisionId,
            key=f"{key_prefix}-s0",
            body=_v2_context_body(run, inventory_id, inventory_digest),
        )
    with Session(runtime) as session, session.begin():
        out = _advance_service(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key=f"{key_prefix}-s1",
        )
    with Session(runtime) as session, session.begin():
        out = _advance_service(
            session,
            identity=identity,
            run_id=run.id,
            expected=out.run.revisionId,
            key=f"{key_prefix}-s2",
        )
    return run, out


def _advance_once(runtime: Engine, run_id: uuid.UUID, expected: uuid.UUID, key: str) -> Any:
    identity = m110._analyst_identity()
    with Session(runtime) as session, session.begin():
        return _advance_service(
            session,
            identity=identity,
            run_id=run_id,
            expected=expected,
            key=key,
        )


def _insert_inventory_revision(
    migrator: Engine,
    *,
    revision_id: uuid.UUID,
    revision_no: int,
    content: Mapping[str, Any],
    digest: str,
    field_entries: Sequence[tuple[str, str, str]] = (),
) -> None:
    with migrator.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.inventory_revisions "
                "(id, customer_id, revision_no, content, content_digest, "
                "schema_marker, created_by) VALUES "
                "(:id, :c, :no, CAST(:content AS jsonb), :digest, 'h04-v1', :by) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": revision_id,
                "c": CUSTOMER_A,
                "no": revision_no,
                "content": json.dumps(dict(content)),
                "digest": digest,
                "by": s2.ANALYST_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO customers.revision_approvals ("
                "id, customer_id, entity_type, revision_id, revision_no, "
                "content_digest, decision, approver_id, rationale, correlation_id"
                ") VALUES (:id, :c, 'inventory', :rev, :no, :digest, 'APPROVED', "
                ":approver, 'm14-04 synthetic approval', 'm14-04-seed') "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": uuid.uuid4(),
                "c": CUSTOMER_A,
                "rev": revision_id,
                "no": revision_no,
                "digest": digest,
                "approver": m110.REVIEWER_A,
            },
        )
        for name, source, status in field_entries:
            connection.execute(
                text(
                    "INSERT INTO customers.field_catalog_entries "
                    "(id, customer_id, inventory_revision_id, name, scope, "
                    "source, status_code) VALUES "
                    "(:id, :c, :rev, :name, 'customers', :source, :status) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": CUSTOMER_A,
                    "rev": revision_id,
                    "name": name,
                    "source": source,
                    "status": status,
                },
            )


@m11.db
def test_db_v2_s3_g3_go_reaches_s4_and_pinned_inventory_wins(
    m1404_seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = m1404_seeded
    go_inventory = _inventory() | {
        "log_sources": _inventory()["log_sources"]
        + [
            {
                "name": "synthetic_vpn",
                "scope": "customer",
                "source": "synthetic_vpn",
                "status_code": "verified",
            }
        ]
    }
    go_rev = uuid.UUID("00000000-0000-4000-8000-00000014a202")
    go_digest = "5e" * 32
    _insert_inventory_revision(
        migrator,
        revision_id=go_rev,
        revision_no=3,
        content=go_inventory,
        digest=go_digest,
        field_entries=[
            (name, "windows_sysmon", "verified")
            for name in ("Image", "CommandLine", "ParentImage", "User")
        ],
    )
    run, out = _start_v2_run(
        runtime, inventory_id=go_rev, inventory_digest=go_digest, key_prefix="m1404-go"
    )
    assert out.gateResult.outcome == "PASS"
    assert out.run.currentStage == "S3"

    # A newer approved current revision must not affect this run's pinned plan/G3.
    newer = uuid.UUID("00000000-0000-4000-8000-00000014a201")
    _insert_inventory_revision(
        migrator,
        revision_id=newer,
        revision_no=4,
        content=_inventory(empty=True),
        digest="5c" * 32,
    )
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
    s2_row = [row for row in artifacts if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"][-1]
    assert s2_row["body"]["schemaVersion"] == 2
    assert all(
        proposal["assessment"]["coverage"]["inventoryRevisionId"] == str(go_rev)
        for proposal in s2_row["body"]["proposals"]
    )

    out_s3 = _advance_once(runtime, run.id, out.run.revisionId, "m1404-go-s3")
    assert (out_s3.gateResult.outcome, out_s3.gateResult.reasonCode) == (
        "GO",
        "FEASIBILITY_OK",
    )
    assert out_s3.run.currentStage == "S4"
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
        gates_rows = fetch_gate_results(session, CUSTOMER_A, run.id)
    plan_row = [row for row in artifacts if row["artifact_type"] == "HUNT_PLAN"][-1]
    assert plan_row["body"]["schemaVersion"] == 2
    assert plan_row["inventory_revision_id"] == go_rev
    assert all("fields" in req for req in plan_row["body"]["requirements"])
    assert gates_rows[-1]["details"]["schemaVersion"] == 2
    assert gates_rows[-1]["details"]["visibilityGap"] is False


@m11.db
def test_db_v2_mixed_conditional_continues_to_s4(
    m1404_seeded: tuple[Engine, Engine],
) -> None:
    _, runtime = m1404_seeded
    run, out = _start_v2_run(runtime, key_prefix="m1404-cond")
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
    s2_row = [row for row in artifacts if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"][-1]
    statuses = {
        p["techniqueId"]: p["assessment"]["coverage"]["status"]
        for p in s2_row["body"]["proposals"]
    }
    assert statuses["T1105"] == "UNKNOWN"
    assert statuses["T1059.001"] == "READY"
    out_s3 = _advance_once(runtime, run.id, out.run.revisionId, "m1404-cond-s3")
    assert out_s3.gateResult.outcome == "CONDITIONAL"
    assert out_s3.gateResult.reasonCode == "TELEMETRY_GAP"
    assert out_s3.run.currentStage == "S4"


@m11.db
def test_db_v2_blocked_goes_to_s7_without_card(
    m1404_seeded: tuple[Engine, Engine],
) -> None:
    _, runtime = m1404_seeded
    declared = uuid.UUID("00000000-0000-4000-8000-00000014a301")
    declared_digest = "5d" * 32
    declared_content = _inventory(declared=True)
    _insert_inventory_revision(
        m1404_seeded[0],
        revision_id=declared,
        revision_no=3,
        content=declared_content,
        digest=declared_digest,
        field_entries=[
            (name, "windows_sysmon", "declared")
            for name in ("Image", "CommandLine", "ParentImage", "User")
        ],
    )
    run, out = _start_v2_run(
        runtime,
        inventory_id=declared,
        inventory_digest=declared_digest,
        key_prefix="m1404-blocked",
    )
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
    s2_row = [row for row in artifacts if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"][-1]
    statuses = {
        p["techniqueId"]: p["assessment"]["coverage"]["status"]
        for p in s2_row["body"]["proposals"]
    }
    assert statuses["T1059.001"] == "BLOCKED"
    assert statuses["T1053.005"] == "BLOCKED"
    assert statuses["T1105"] == "UNKNOWN"
    out_s3 = _advance_once(runtime, run.id, out.run.revisionId, "m1404-blocked-s3")
    assert out_s3.gateResult.outcome == "NO_GO"
    assert out_s3.gateResult.reasonCode == "TELEMETRY_GAP"
    assert out_s3.gateResult.details["visibilityGap"] is True
    assert out_s3.gateResult.details["typedOutcome"] == "VISIBILITY_GAP"
    assert out_s3.run.currentStage == "S7"
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        artifacts = fetch_artifacts(session, CUSTOMER_A, run.id)
    assert not [row for row in artifacts if row["artifact_type"] == "HUNT_HYPOTHESIS_CARD_VIEW"]
