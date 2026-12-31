"""All identifiers, quotes, inventory records and ledger rows are synthetic."""

from __future__ import annotations

import copy
import inspect
import json
import re
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.modules.harness import orchestrator
from app.modules.harness.artifact_store import seal_stage_artifact
from app.modules.harness.contracts import (
    ArtifactRef,
    H1DecisionRequest,
    HuntCardView,
    HuntCardViewV2,
    HuntPlanV2,
    HypothesisProposalBatch,
    HypothesisProposalV2,
    RunContext,
    StageArtifactInvalid,
    digest_body,
    seal_hypothesis_proposal_v2,
)
from app.modules.harness.gates import (
    evaluate_g4,
    evaluate_gate,
    parse_card_view,
    parse_card_view_v2,
    parse_hunt_plan,
    parse_hypothesis_batch,
)
from app.modules.harness.human_gates import decide_h1
from app.modules.harness.hypothesis_evaluation import compose_starter_hunt
from app.modules.harness.run_service import fetch_artifacts
from app.modules.harness.stages.card_composition import compose_hunt_card
from app.modules.harness.stages.planner import (
    build_hunt_plan_v2,
    inventory_field_schema,
    source_scoped_inventory_field_schema,
)
from app.modules.harness.stages.query import build_query_draft_batch
from app.modules.hunting.contracts import HuntAqlDraft, HuntFieldMapping
from app.modules.identity.scope import apply_identity_scope
from app.modules.intel.report_link import ReportQueryAttachment
from tests import test_m11_s3_s4_h1 as m11
from tests import test_m14_s2_g2 as s2
from tests import test_m14_s3_g3 as s3
from tests.m8_llm_spy import socket_guard

migrator_engine = pytest.fixture(name="migrator_engine")(s2.migrator_engine.__wrapped__)
m110 = s2.m11


def _clear_feed(engine: Engine) -> None:
    with engine.begin() as connection:
        for table in ("intel.feed_items", "intel.feed_sources", "intel.mcp_sources"):
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            connection.execute(text(f"DELETE FROM {table}"))
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


@pytest.fixture(name="m1405_seeded")
def _m1405_seeded(migrator_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    with contextmanager(s2.v2_seeded.__wrapped__)(migrator_engine) as seeded:
        with migrator_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO intel.mcp_sources "
                    "(id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
                    "tool_allowlist, sync_schedule, enabled, source_reliability, status) "
                    "VALUES (:id, :customer, :scope, 'https://intel.feed.example/mcp', "
                    "'token_header', 'vault://h05/synthetic/ref', ARRAY['get_report'], "
                    "'interval:15m', false, 'B', 'ACTIVE')"
                ),
                {"id": MCP_SOURCE_M14, "customer": CUSTOMER_A, "scope": f"customer:{CUSTOMER_A}"},
            )
            connection.execute(
                text(
                    "INSERT INTO intel.feed_sources "
                    "(id, customer_id, scope_key, mcp_source_id, channel_key, "
                    "source_reliability, status) VALUES "
                    "(:id, :customer, :scope, :mcp, 'm1405-synthetic', 'B', 'ACTIVE')"
                ),
                {
                    "id": FEED_SOURCE_M14,
                    "customer": CUSTOMER_A,
                    "scope": f"customer:{CUSTOMER_A}",
                    "mcp": MCP_SOURCE_M14,
                },
            )
        try:
            yield seeded
        finally:
            with migrator_engine.begin() as connection:
                for table in (
                    "hunting.hunt_hypotheses",
                    "hunting.hunt_hypothesis_evidence",
                    "hunting.hunt_hypothesis_feedback",
                ):
                    connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
                connection.execute(
                    text("UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL")
                )
                for table in (
                    "hunting.hunt_hypothesis_feedback",
                    "hunting.hunt_hypothesis_evidence",
                    "hunting.hunt_hypotheses",
                ):
                    connection.execute(text(f"DELETE FROM {table}"))
                for table in (
                    "hunting.hunt_hypotheses",
                    "hunting.hunt_hypothesis_evidence",
                    "hunting.hunt_hypothesis_feedback",
                ):
                    connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
            _clear_feed(migrator_engine)

CUSTOMER_A = s2.CUSTOMER_A
RUN_ID = s3.RUN_ID
NOW = s2.NOW
INTEL_QUESTION = m11.INTEL_QUESTION
INVENTORY_REV = uuid.UUID("00000000-0000-4000-8000-00000015a501")
INVENTORY_DIGEST = "65" * 32
INVENTORY_PARTIAL = uuid.UUID("00000000-0000-4000-8000-00000015a503")
INVENTORY_PARTIAL_DIGEST = "73" * 32
MCP_SOURCE_M14 = uuid.UUID("00000000-0000-4000-8000-00000015a510")
FEED_SOURCE_M14 = uuid.UUID("00000000-0000-4000-8000-00000015a511")
FEED_ITEM_M14 = uuid.UUID("00000000-0000-4000-8000-00000015a512")
SIGMA_OK = (
    "title: Synthetic Windows process hunt\n"
    "detection:\n"
    "  selection:\n"
    "    CommandLine|contains: powershell\n"
    "    Image|endswith: svchost\n"
    "  condition: selection\n"
)
SIGMA_FOREIGN = (
    "title: Synthetic field from another source\n"
    "detection:\n"
    "  selection:\n"
    "    SourceIP|contains: 10.\n"
    "    CommandLine|contains: powershell\n"
    "  condition: selection\n"
)
SIGMA_DECLARED = (
    "title: Synthetic declared-only field\n"
    "detection:\n"
    "  selection:\n"
    "    DeclaredOnly: value\n"
    "    CommandLine|contains: powershell\n"
    "  condition: selection\n"
)


def _inventory() -> dict[str, Any]:
    return {
        "log_sources": [
            {
                "name": "Windows Sysmon",
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": "verified",
            },
            {
                "name": "Synthetic VPN",
                "scope": "customer",
                "source": "synthetic_vpn",
                "status_code": "verified",
            },
            {
                "name": "Proxy",
                "scope": "customer",
                "source": "proxy",
                "status_code": "verified",
            },
        ],
        "fields": [
            *(
                {
                    "name": name,
                    "scope": "customer",
                    "source": "windows_sysmon",
                    "status_code": "verified",
                }
                for name in ("Image", "CommandLine", "ParentImage", "User")
            ),
            {
                "name": "DeclaredOnly",
                "scope": "customer",
                "source": "windows_sysmon",
                "status_code": "declared",
            },
            *(
                {
                    "name": name,
                    "scope": "customer",
                    "source": "synthetic_vpn",
                    "status_code": "source_sampled",
                }
                for name in ("Image", "CommandLine")
            ),
            {
                "name": "SourceIP",
                "scope": "customer",
                "source": "proxy",
                "status_code": "verified",
            },
        ],
    }


def _inventory_partial() -> dict[str, Any]:
    content = _inventory()
    content["fields"] = [
        item for item in content["fields"] if item["name"] != "User"
    ]
    return content


def _context() -> RunContext:
    return s2._context(full_inventory=True).model_copy(
        update={"inventoryRevisionId": INVENTORY_REV, "inventoryDigest": INVENTORY_DIGEST}
    )


def _proposal(technique_id: str) -> HypothesisProposalV2:
    return s2._composed(
        technique_id, inventory_content=_inventory(), context=_context()
    )


def _batch(proposals: Sequence[HypothesisProposalV2]) -> HypothesisProposalBatch:
    return s2._batch_with(tuple(proposals), customer_id=CUSTOMER_A, run_id=RUN_ID)


def _artifact(model: Any, *, stage: str, artifact_type: str) -> dict[str, Any]:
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


def _run_row() -> dict[str, Any]:
    return {"id": RUN_ID, "customer_id": CUSTOMER_A, "status": "RUNNING"}


def _v2_plan_and_batch() -> tuple[HypothesisProposalBatch, dict[str, Any], HuntPlanV2]:
    batch = _batch([_proposal("T1059.001"), _proposal("T1053.005"), _proposal("T1105")])
    batch_artifact = _artifact(batch, stage="S2", artifact_type="HYPOTHESIS_PROPOSAL")
    plan = build_hunt_plan_v2(
        _context(), batch_artifact, batch, _inventory(), intel_question=INTEL_QUESTION
    )
    return batch, batch_artifact, plan


def test_source_scoped_schema_excludes_other_source_and_declared() -> None:
    inventory = _inventory()
    schema = source_scoped_inventory_field_schema(
        inventory,
        source="windows_sysmon",
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_REV,
        inventory_digest=INVENTORY_DIGEST,
    )
    assert schema is not None
    assert {field.name for field in schema.structure.fields} == {
        "Image",
        "CommandLine",
        "ParentImage",
        "User",
    }
    assert set(schema.closed.names) == {"Image", "CommandLine", "ParentImage", "User"}
    assert schema.structure.logSourceType == "windows_sysmon"[:120]
    assert schema.structure.product == "windows_sysmon"[:120]
    assert all(
        field.examples == ["***"] and field.pii is False
        for field in schema.structure.fields
    )
    assert "DeclaredOnly" not in schema.closed.names
    assert "SourceIP" not in schema.closed.names
    v1 = inventory_field_schema(
        inventory,
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_REV,
        inventory_digest=INVENTORY_DIGEST,
    )
    assert v1 is not None
    assert "DeclaredOnly" in v1.closed.names
    assert "SourceIP" in v1.closed.names


def test_source_scoped_schema_aliases_case_underscore_dedup_and_order() -> None:
    inventory = {
        "fields": [
            {
                "name": "alpha",
                "scope": "SYSMON",
                "source": "other",
                "status_code": "verified",
            },
            {
                "name": "Alpha",
                "scope": "other",
                "source": "microsoft_sysmon",
                "status_code": "source_sampled",
            },
            {
                "name": "beta",
                "scope": "other",
                "source": "Windows_Sysmon",
                "status_code": "verified",
            },
            {
                "name": "gamma",
                "scope": "other",
                "source": "sysmon",
                "status_code": "declared",
            },
            {"name": "bad name", "scope": "sysmon", "source": "sysmon", "status_code": "verified"},
        ]
    }
    schema = source_scoped_inventory_field_schema(
        inventory,
        source="Windows Sysmon",
        aliases=("sysmon", "microsoft_sysmon"),
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_REV,
        inventory_digest=INVENTORY_DIGEST,
    )
    assert schema is not None
    assert [field.name for field in schema.structure.fields] == ["Alpha", "beta"]


def test_source_scoped_schema_empty_returns_none() -> None:
    assert (
        source_scoped_inventory_field_schema(
            _inventory(),
            source="unknown_source",
            customer_id=CUSTOMER_A,
            inventory_revision_id=INVENTORY_REV,
            inventory_digest=INVENTORY_DIGEST,
        )
        is None
    )
    assert (
        source_scoped_inventory_field_schema(
            {"fields": []},
            source="windows_sysmon",
            customer_id=CUSTOMER_A,
            inventory_revision_id=INVENTORY_REV,
            inventory_digest=INVENTORY_DIGEST,
        )
        is None
    )


def test_build_query_draft_batch_per_story_and_missing_schema_fail_closed() -> None:
    _batch, _batch_artifact, plan = _v2_plan_and_batch()
    sysmon = source_scoped_inventory_field_schema(
        _inventory(),
        source="windows_sysmon",
        aliases=("sysmon", "microsoft_sysmon"),
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_REV,
        inventory_digest=INVENTORY_DIGEST,
    )
    vpn = source_scoped_inventory_field_schema(
        _inventory(),
        source="synthetic_vpn",
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_REV,
        inventory_digest=INVENTORY_DIGEST,
    )
    assert sysmon is not None and vpn is not None
    schemas = {
        story.id: (sysmon if index < 2 else None)
        for index, story in enumerate(plan.stories)
    }
    built = build_query_draft_batch(
        _context(),
        plan,
        plan_artifact={"id": uuid.uuid4(), "digest": "66" * 32},
        attachments=ReportQueryAttachment(sigma=(SIGMA_OK,)),
        field_schema=None,
        field_schemas=schemas,
    )
    statuses = {draft.storyId: draft.staticCheck for draft in built.drafts}
    assert statuses[plan.stories[0].id] == "PASS"
    assert statuses[plan.stories[1].id] == "PASS"
    assert statuses[plan.stories[2].id] == "FAIL"
    assert "NO_APPROVED_INVENTORY_FIELDS" in built.drafts[2].checkDetails
    legacy = build_query_draft_batch(
        _context(),
        plan,
        plan_artifact={"id": uuid.uuid4(), "digest": "66" * 32},
        attachments=ReportQueryAttachment(sigma=(SIGMA_OK,)),
        field_schema=sysmon,
    )
    assert all(draft.staticCheck == "PASS" for draft in legacy.drafts)


def test_evaluate_g4_v2_rejects_foreign_source_and_v1_call_is_unchanged() -> None:
    _batch, _batch_artifact, plan = _v2_plan_and_batch()
    sysmon = source_scoped_inventory_field_schema(
        _inventory(),
        source="windows_sysmon",
        aliases=("sysmon", "microsoft_sysmon"),
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_REV,
        inventory_digest=INVENTORY_DIGEST,
    )
    v1 = inventory_field_schema(
        _inventory(),
        customer_id=CUSTOMER_A,
        inventory_revision_id=INVENTORY_REV,
        inventory_digest=INVENTORY_DIGEST,
    )
    assert sysmon is not None and v1 is not None
    good = build_query_draft_batch(
        _context(),
        plan,
        plan_artifact={"id": uuid.uuid4(), "digest": "66" * 32},
        attachments=ReportQueryAttachment(sigma=(SIGMA_OK,)),
        field_schema=None,
        field_schemas={story.id: sysmon for story in plan.stories},
    )
    foreign = build_query_draft_batch(
        _context(),
        plan,
        plan_artifact={"id": uuid.uuid4(), "digest": "66" * 32},
        attachments=ReportQueryAttachment(sigma=(SIGMA_FOREIGN,)),
        field_schema=v1,
    )
    good_art = _artifact(good, stage="S4", artifact_type="QUERY_DRAFT")
    foreign_art = _artifact(foreign, stage="S4", artifact_type="QUERY_DRAFT")
    by_story = {story.id: sysmon.closed for story in plan.stories}
    ok = evaluate_g4(
        _run_row(),
        good_art,
        field_schema=None,
        inventory_revision_id=INVENTORY_REV,
        expected_story_ids=tuple(story.id for story in plan.stories),
        field_schemas_by_story=by_story,
    )
    assert (ok.outcome, ok.reason_code) == ("PASS", "QUERY_SAFETY_OK")
    bad = evaluate_g4(
        _run_row(),
        foreign_art,
        field_schema=None,
        inventory_revision_id=INVENTORY_REV,
        expected_story_ids=tuple(story.id for story in plan.stories),
        field_schemas_by_story=by_story,
    )
    assert bad.outcome == "FAIL"
    assert "UNKNOWN_FIELD" in bad.details["failures"]
    assert "STATIC_CHECK_FAILED" in bad.details["failures"]
    v1_only = evaluate_g4(
        _run_row(),
        foreign_art,
        field_schema=v1.closed,
        inventory_revision_id=INVENTORY_REV,
        expected_story_ids=tuple(story.id for story in plan.stories),
    )
    assert (v1_only.outcome, v1_only.reason_code) == ("PASS", "QUERY_SAFETY_OK")
    missing = evaluate_g4(
        _run_row(),
        good_art,
        field_schema=None,
        inventory_revision_id=INVENTORY_REV,
        field_schemas_by_story={},
    )
    assert missing.outcome == "FAIL"
    assert "STATIC_CHECK_FAILED" in missing.details["failures"]
    dispatched = evaluate_gate(
        "G4",
        _run_row(),
        foreign_art,
        field_schema=None,
        inventory_revision_id=INVENTORY_REV,
        field_schemas_by_story=by_story,
    )
    assert dispatched.outcome == "FAIL"


def test_parse_card_view_union_and_compose_hunt_card_accepts_v2() -> None:
    batch, _batch_artifact, plan = _v2_plan_and_batch()
    proposal = batch.proposals[0]
    aql = HuntAqlDraft(
        query="SELECT * FROM events WHERE CommandLine CONTAINS 'powershell'",
        mapping=(
            HuntFieldMapping(
                sigmaField="CommandLine",
                qradarField="CommandLine",
                source="DETERMINISTIC",
            ),
        ),
        staticCheck="PASS",
        note="synthetic",
    )
    card = compose_hunt_card(proposal, context=_context(), aql_draft=aql)
    assert card.status == "PROPOSED"
    starter = compose_starter_hunt(
        plan.stories[0].techniqueId,
        plan.stories[0].methodology,
        proposal.assessment.evidenceAtoms,
    )
    view = HuntCardViewV2(
        schemaVersion=2,
        customerId=CUSTOMER_A,
        runId=RUN_ID,
        card=card,
        assessment=proposal.assessment,
        starterHunt=starter,
        planRef=ArtifactRef(artifactId=uuid.uuid4(), digest="67" * 32),
        queryRef=ArtifactRef(artifactId=uuid.uuid4(), digest="68" * 32),
        reworkRound=1,
        reviewNote="synthetic note",
    )
    sealed = seal_stage_artifact(
        "HUNT_HYPOTHESIS_CARD_VIEW", "S4_VIEW", view, report_id=None
    )
    art = {
        "id": uuid.uuid4(),
        "digest": sealed.digest,
        "body": sealed.body,
        "artifact_type": "HUNT_HYPOTHESIS_CARD_VIEW",
        "stage": "S4_VIEW",
        "customer_id": CUSTOMER_A,
        "run_id": RUN_ID,
    }
    parsed = parse_card_view(art)
    assert isinstance(parsed, HuntCardViewV2)
    assert parsed.assessment == proposal.assessment
    assert parsed.starterHunt.summary == starter.summary
    assert isinstance(parse_card_view_v2(art), HuntCardViewV2)
    with pytest.raises(PydanticValidationError):
        HuntCardView.model_validate(view.model_dump(mode="json"))
    v1_view = HuntCardView(
        customerId=CUSTOMER_A,
        runId=RUN_ID,
        card=card,
        planRef=parsed.planRef,
        queryRef=parsed.queryRef,
    )
    v1_art = _artifact(v1_view, stage="S4_VIEW", artifact_type="HUNT_HYPOTHESIS_CARD_VIEW")
    assert type(parse_card_view(v1_art)) is HuntCardView
    with pytest.raises(StageArtifactInvalid):
        parse_card_view_v2(v1_art)
    assert 1 <= len(starter.summary) <= 800
    assert "Precedent:" not in starter.summary
    assert "http" not in starter.summary


def test_v2_inheritance_hazard_is_documented_for_m14_03_and_m14_05() -> None:
    _batch, batch_artifact, plan = _v2_plan_and_batch()
    plan_art = _artifact(plan, stage="S3", artifact_type="HUNT_PLAN")
    assert isinstance(parse_hunt_plan(plan_art), HuntPlanV2)
    assert batch_artifact["body"]["schemaVersion"] == 2
    assert parse_card_view.__annotations__["return"] == "HuntCardView | HuntCardViewV2"
    proposal = parse_hypothesis_batch(batch_artifact).proposals[0]
    assert isinstance(proposal, HypothesisProposalV2)
    v2_view = HuntCardViewV2(
        customerId=CUSTOMER_A,
        runId=RUN_ID,
        card=compose_hunt_card(proposal, context=_context()),
        assessment=proposal.assessment,
        starterHunt=compose_starter_hunt(
            "T1059.001",
            "Synthetic methodology for v2 hazard.",
            proposal.assessment.evidenceAtoms,
        ),
        planRef=ArtifactRef(artifactId=uuid.uuid4(), digest="67" * 32),
        queryRef=ArtifactRef(artifactId=uuid.uuid4(), digest="68" * 32),
    )
    v2_body = v2_view.model_dump(mode="json")
    v2_art = _artifact(v2_view, stage="S4_VIEW", artifact_type="HUNT_HYPOTHESIS_CARD_VIEW")
    assert isinstance(parse_card_view(v2_art), HuntCardViewV2)
    with pytest.raises(PydanticValidationError):
        HuntCardView.model_validate(v2_body)
    sig = inspect.signature(evaluate_g4)
    assert "field_schemas_by_story" in sig.parameters
    assert sig.parameters["field_schemas_by_story"].kind == inspect.Parameter.KEYWORD_ONLY
    sig_batch = inspect.signature(build_query_draft_batch)
    assert "field_schemas" in sig_batch.parameters
    sig_card = inspect.signature(compose_hunt_card)
    assert "HypothesisProposalV2" in str(sig_card.parameters["proposal"].annotation)
    from app.modules.harness.stages.intel import build_intel_brief

    brief = build_intel_brief(_context(), s2._report())
    allowed = tuple(item.id for item in brief.techniques)
    g2_kwargs = {
        "report_text": s2.V2_REPORT_BODY,
        "report_revision_id": s2.REVISION_V2,
        "report_digest": s2.V2_DIGEST,
        "report_id": s2.REPORT_V2,
        "allowed_techniques": allowed,
        "report_platforms": ("synthetic_vpn",),
        "context": _context(),
        "inventory_content": _inventory(),
        "now": NOW,
    }
    valid = evaluate_gate("G2", _run_row(), batch_artifact, **g2_kwargs)
    assert (valid.outcome, valid.reason_code) == ("PASS", "HYPOTHESIS_QUALITY_OK")
    tampered = copy.deepcopy(batch_artifact)
    tampered["body"]["proposals"][0]["assessment"]["why"] = (
        "Tampered synthetic assessment text for v2 inheritance hazard. " * 2
    )
    tampered["body"]["proposals"][0]["contentDigest"] = seal_hypothesis_proposal_v2(
        tampered["body"]["proposals"][0]
    ).contentDigest
    tampered["digest"] = digest_body(tampered["body"])
    assert isinstance(parse_hypothesis_batch(tampered), HypothesisProposalBatch)
    failed = evaluate_gate("G2", _run_row(), tampered, **g2_kwargs)
    assert failed.outcome == "FAIL"
    assert "ASSESSMENT_MISMATCH" in failed.details["failures"]


def test_source_scoped_and_g4_v2_are_socket_free_and_pure() -> None:
    root = Path(__file__).resolve().parents[1] / "app" / "modules" / "harness"
    for name in ("stages/planner.py", "gates.py", "stages/query.py", "stages/card_composition.py"):
        source = (root / name).read_text(encoding="utf-8")
        assert "memory." not in source
        assert "FROM hunting.hunt_hypotheses" not in source
        assert not re.search(r"\b(httpx|requests|urllib|aiohttp|socket)\b", source)
    assert "execute_query" not in (root / "orchestrator.py").read_text(encoding="utf-8")
    with socket_guard():
        schema = source_scoped_inventory_field_schema(
            _inventory(),
            source="windows_sysmon",
            aliases=("sysmon", "microsoft_sysmon"),
            customer_id=CUSTOMER_A,
            inventory_revision_id=INVENTORY_REV,
            inventory_digest=INVENTORY_DIGEST,
        )
        assert schema is not None


def _insert_inventory(
    migrator: Engine,
    *,
    revision_id: uuid.UUID = INVENTORY_REV,
    revision_no: int = 5,
    content: Mapping[str, Any] | None = None,
    digest: str = INVENTORY_DIGEST,
) -> None:
    inventory = _inventory() if content is None else content
    s3._insert_inventory_revision(
        migrator,
        revision_id=revision_id,
        revision_no=revision_no,
        content=inventory,
        digest=digest,
        field_entries=[
            *(
                (item["name"], str(item["source"]), str(item["status_code"]))
                for item in inventory["fields"]
            )
        ],
    )


def _set_v2_sigma(
    engine: Engine,
    sigma: str,
    *,
    report: uuid.UUID = s2.REPORT_V2,
    digest: str = s2.V2_DIGEST,
) -> None:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE intel.feed_items DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "INSERT INTO intel.feed_items "
                "(id, customer_id, scope_key, source_id, external_id, content_digest, "
                "raw, tlp, report_id) VALUES "
                "(:id, :customer, :scope, :source, 'm1405-report', :digest, "
                "CAST(:raw AS jsonb), 'CLEAR', :report) "
                "ON CONFLICT (id) DO UPDATE SET content_digest = EXCLUDED.content_digest, "
                "report_id = EXCLUDED.report_id, raw = EXCLUDED.raw"
            ),
            {
                "id": FEED_ITEM_M14,
                "customer": CUSTOMER_A,
                "scope": f"customer:{CUSTOMER_A}",
                "source": FEED_SOURCE_M14,
                "digest": digest,
                "report": report,
                "raw": json.dumps(
                    {
                        "title": "M14-05 synthetic report",
                        "summary": s2.V2_REPORT_BODY,
                        "sigma": [sigma],
                    }
                ),
            },
        )
        connection.execute(text("ALTER TABLE intel.feed_items ENABLE TRIGGER USER"))


def _start_v2_run(
    runtime: Engine,
    *,
    key_prefix: str = "m1405",
    inventory_id: uuid.UUID = INVENTORY_REV,
    inventory_digest: str = INVENTORY_DIGEST,
    env: Mapping[str, str] | None = None,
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
        budget={"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 60, "maxStages": 20},
    )
    out = _advance(
        runtime,
        run.id,
        run.revisionId,
        f"{key_prefix}-s0",
        env=env,
        body=s3._v2_context_body(run, inventory_id, inventory_digest),
    )
    out = _advance(runtime, run.id, out.run.revisionId, f"{key_prefix}-s1", env=env)
    out = _advance(runtime, run.id, out.run.revisionId, f"{key_prefix}-s2", env=env)
    return run, out


def _advance(
    runtime: Engine,
    run_id: uuid.UUID,
    expected: uuid.UUID,
    key: str,
    *,
    env: Mapping[str, str] | None = None,
    body: Mapping[str, Any] | None = None,
) -> Any:
    identity = m110._analyst_identity()
    with Session(runtime) as session, session.begin():
        return s3._advance_service(
            session,
            identity=identity,
            run_id=run_id,
            expected=expected,
            key=key,
            env=env,
            body=body,
        )


def _artifacts(runtime: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, m110._analyst_identity())
        return fetch_artifacts(session, CUSTOMER_A, run_id)


def _cards(runtime: Engine, run_id: uuid.UUID) -> list[dict[str, Any]]:
    return [
        row
        for row in _artifacts(runtime, run_id)
        if row["artifact_type"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        and row["stage"] == "S4_VIEW"
        and row["status"] == "PROPOSED"
    ]


def _reviewer_identity() -> Identity:
    return Identity(
        user_id=m110.REVIEWER_A,
        email=m110._user_email(m110.REVIEWER_A),
        display_name="m14-05 reviewer",
        roles=("REVIEWER",),
        customer_ids=(CUSTOMER_A,),
    )


def _hypothesis_revision(migrator: Engine, hypothesis_id: uuid.UUID) -> uuid.UUID:
    with migrator.connect() as connection:
        value = connection.execute(
            text("SELECT revision_id FROM hunting.hunt_hypotheses WHERE id = :id"),
            {"id": hypothesis_id},
        ).scalar_one()
    return uuid.UUID(str(value))


def _decide_h1(
    migrator: Engine,
    runtime: Engine,
    *,
    run_id: uuid.UUID,
    card: Mapping[str, Any],
    decision: str,
    identity: Identity | None = None,
    digest: str | None = None,
    note: str | None = None,
) -> Any:
    reviewer = identity if identity is not None else _reviewer_identity()
    view = parse_card_view(card)
    request = H1DecisionRequest.model_validate(
        {
            "artifactId": str(card["id"]),
            "expectedArtifactDigest": digest if digest is not None else str(card["digest"]),
            "hypothesisId": str(view.card.id),
            "expectedRevisionId": str(_hypothesis_revision(migrator, view.card.id)),
            "decision": decision,
            "note": note,
        }
    )
    with Session(runtime) as session, session.begin():
        return decide_h1(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            run_id=run_id,
            request=request,
        )


def _count(engine: Engine, query: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(query)).scalar_one())


@m11.db
def test_db_v2_happy_path_s0_to_h1_card_and_accept(
    m1405_seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(migrator)
    _set_v2_sigma(migrator, SIGMA_OK)
    run, out = _start_v2_run(runtime, key_prefix="m1405-happy")
    assert out.gateResult.outcome == "PASS"
    assert out.run.currentStage == "S3"
    out_s3 = _advance(runtime, run.id, out.run.revisionId, "m1405-happy-s3")
    assert (out_s3.gateResult.outcome, out_s3.run.currentStage) == ("GO", "S4")
    with socket_guard():
        out_s4 = _advance(runtime, run.id, out_s3.run.revisionId, "m1405-happy-s4")
    assert (out_s4.gateResult.outcome, out_s4.gateResult.reasonCode) == ("PASS", "QUERY_SAFETY_OK")
    assert (out_s4.run.status, out_s4.run.currentStage) == ("WAITING_HUMAN", "H1")
    cards = _cards(runtime, run.id)
    assert len(cards) == 3
    s2_row = [
        row
        for row in _artifacts(runtime, run.id)
        if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"
    ][-1]
    batch = parse_hypothesis_batch(s2_row)
    assessments = {p.techniqueId: p.assessment for p in batch.proposals}
    for card in cards:
        view = parse_card_view(card)
        assert type(view) is HuntCardViewV2
        assert view.schemaVersion == 2
        assert view.card.status == "PROPOSED"
        assert view.card.aqlDraft.staticCheck == "PASS"
        assert view.assessment == assessments[view.card.techniqueId]
        assert 1 <= len(view.starterHunt.summary) <= 800
        assert "Precedent:" not in view.starterHunt.summary
        assert "http" not in view.starterHunt.summary
        assert len(card["body"]) < 262144
    assert _count(migrator, "SELECT count(*) FROM hunting.hunt_hypothesis_feedback") == 0
    assert (
        _count(
            migrator,
            "SELECT count(*) FROM governance.audit_events WHERE action IN "
            "('HUNT_HYPOTHESIS_ACCEPTED', 'HUNT_HYPOTHESIS_REJECTED', "
            "'HUNT_HYPOTHESIS_REVIEW_DENIED')",
        )
        == 0
    )
    assert _count(migrator, "SELECT count(*) FROM hunting.hunt_hypotheses") == 3
    first = cards[0]
    accepted = _decide_h1(
        migrator,
        runtime,
        run_id=run.id,
        card=first,
        decision="ACCEPT",
    )
    assert accepted.decision == "ACCEPT"
    assert accepted.hypothesisStatus == "ACCEPTED"
    assert (accepted.run.status, accepted.run.currentStage) == ("WAITING_HUMAN", "H1")
    assert accepted.feedbackId is not None and accepted.auditId is not None
    assert _count(migrator, "SELECT count(*) FROM hunting.hunt_hypothesis_feedback") == 1
    for remaining in _cards(runtime, run.id):
        accepted = _decide_h1(
            migrator,
            runtime,
            run_id=run.id,
            card=remaining,
            decision="ACCEPT",
        )
    assert (accepted.run.status, accepted.run.currentStage) == ("RUNNING", "S6")
    assert _count(migrator, "SELECT count(*) FROM hunting.hunt_hypothesis_feedback") == 3


@m11.db
def test_db_v2_partial_and_declared_field_fail(m1405_seeded: tuple[Engine, Engine]) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(
        migrator,
        revision_id=INVENTORY_PARTIAL,
        revision_no=7,
        content=_inventory_partial(),
        digest=INVENTORY_PARTIAL_DIGEST,
    )
    _set_v2_sigma(migrator, SIGMA_OK)
    run, out = _start_v2_run(
        runtime,
        key_prefix="m1405-partial-ok",
        inventory_id=INVENTORY_PARTIAL,
        inventory_digest=INVENTORY_PARTIAL_DIGEST,
    )
    out_s3 = _advance(runtime, run.id, out.run.revisionId, "m1405-partial-ok-s3")
    assert out_s3.gateResult.outcome == "CONDITIONAL"
    assert out_s3.run.currentStage == "S4"
    out_s4 = _advance(runtime, run.id, out_s3.run.revisionId, "m1405-partial-ok-s4")
    assert out_s4.gateResult.outcome == "PASS"
    cards = _cards(runtime, run.id)
    assert len(cards) == 3
    partial = [
        parse_card_view(row)
        for row in cards
        if parse_card_view(row).card.techniqueId == "T1059.001"
    ]
    assert len(partial) == 1
    assert partial[0].assessment.coverage.status == "PARTIAL"
    assert "User" in partial[0].assessment.coverage.requirements[0].missingFields


@m11.db
def test_db_v2_declared_field_aql_fails_g4(m1405_seeded: tuple[Engine, Engine]) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(migrator)
    _set_v2_sigma(migrator, SIGMA_DECLARED)
    run, out = _start_v2_run(runtime, key_prefix="m1405-declared")
    s3 = _advance(runtime, run.id, out.run.revisionId, "m1405-declared-s3")
    s4 = _advance(runtime, run.id, s3.run.revisionId, "m1405-declared-s4")
    assert s4.gateResult.outcome == "FAIL"
    assert "UNKNOWN_FIELD" in s4.gateResult.details["failures"]
    assert not _cards(runtime, run.id)
    s4_retry = _advance(runtime, run.id, s4.run.revisionId, "m1405-declared-s4b")
    assert s4_retry.gateResult.outcome == "FAIL"
    assert (s4_retry.run.status, s4_retry.run.currentStage) == ("NO_GO", "DONE")
    assert not _cards(runtime, run.id)


@m11.db
def test_db_v2_blocked_goes_to_s7_without_card(m1405_seeded: tuple[Engine, Engine]) -> None:
    migrator, runtime = m1405_seeded
    declared = _inventory()
    for item in declared["fields"]:
        item["status_code"] = "declared"
    for item in declared["log_sources"]:
        item["status_code"] = "declared"
    rev = uuid.UUID("00000000-0000-4000-8000-00000015a502")
    digest = "75" * 32
    s3._insert_inventory_revision(
        migrator,
        revision_id=rev,
        revision_no=6,
        content=declared,
        digest=digest,
        field_entries=[
            ("Image", "windows_sysmon", "declared"),
            ("CommandLine", "windows_sysmon", "declared"),
        ],
    )
    _set_v2_sigma(migrator, SIGMA_OK)
    run, out = _start_v2_run(
        runtime,
        key_prefix="m1405-blocked",
        inventory_id=rev,
        inventory_digest=digest,
    )
    s3_out = _advance(runtime, run.id, out.run.revisionId, "m1405-blocked-s3")
    assert s3_out.gateResult.outcome == "NO_GO"
    assert s3_out.run.currentStage == "S7"
    assert not _cards(runtime, run.id)


@m11.db
def test_db_v2_unknown_uses_log_source_type_scoped_schema(
    m1405_seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(migrator)
    _set_v2_sigma(migrator, SIGMA_OK)
    run, out = _start_v2_run(runtime, key_prefix="m1405-unknown")
    s3_out = _advance(runtime, run.id, out.run.revisionId, "m1405-unknown-s3")
    assert s3_out.gateResult.outcome == "GO"
    s4_out = _advance(runtime, run.id, s3_out.run.revisionId, "m1405-unknown-s4")
    assert s4_out.gateResult.outcome == "PASS"
    cards = _cards(runtime, run.id)
    unknown = [
        parse_card_view(row)
        for row in cards
        if parse_card_view(row).card.techniqueId == "T1105"
    ]
    assert len(unknown) == 1
    assert unknown[0].assessment.coverage.status == "UNKNOWN"
    assert unknown[0].assessment.score.components.coverage == 0
    assert unknown[0].card.aqlDraft.staticCheck == "PASS"


@m11.db
def test_db_v2_g4_spy_and_foreign_source_fail(
    m1405_seeded: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(migrator)
    run, out = _start_v2_run(runtime, key_prefix="m1405-spy")
    _set_v2_sigma(migrator, SIGMA_OK)
    seen: list[dict[str, Any]] = []
    real_g4 = orchestrator.evaluate_g4

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.append(kwargs)
        return real_g4(*args, **kwargs)

    monkeypatch.setattr(orchestrator, "evaluate_g4", spy)
    s3_out = _advance(runtime, run.id, out.run.revisionId, "m1405-spy-s3")
    s4_out = _advance(runtime, run.id, s3_out.run.revisionId, "m1405-spy-s4")
    assert s4_out.gateResult.outcome == "PASS"
    assert len(seen) == 1
    assert seen[0]["field_schema"] is None
    assert isinstance(seen[0]["field_schemas_by_story"], dict)
    assert len(seen[0]["field_schemas_by_story"]) == 3


@m11.db
def test_db_v2_foreign_source_field_fails_g4(m1405_seeded: tuple[Engine, Engine]) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(migrator)
    _set_v2_sigma(migrator, SIGMA_FOREIGN)
    run, out = _start_v2_run(runtime, key_prefix="m1405-foreign")
    s3 = _advance(runtime, run.id, out.run.revisionId, "m1405-foreign-s3")
    s4 = _advance(runtime, run.id, s3.run.revisionId, "m1405-foreign-s4")
    assert s4.gateResult.outcome == "FAIL"
    assert "UNKNOWN_FIELD" in s4.gateResult.details["failures"]
    assert not _cards(runtime, run.id)
    s4_retry = _advance(runtime, run.id, s4.run.revisionId, "m1405-foreign-s4b")
    assert s4_retry.gateResult.outcome == "FAIL"
    assert (s4_retry.run.status, s4_retry.run.currentStage) == ("NO_GO", "DONE")
    assert not _cards(runtime, run.id)


@m11.db
def test_db_v2_h1_reject_self_review_stale_and_already_decided(
    m1405_seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(migrator)
    _set_v2_sigma(migrator, SIGMA_OK)
    run, out = _start_v2_run(runtime, key_prefix="m1405-reject")
    s3 = _advance(runtime, run.id, out.run.revisionId, "m1405-reject-s3")
    _advance(runtime, run.id, s3.run.revisionId, "m1405-reject-s4")
    card = _cards(runtime, run.id)[0]
    author = m110._analyst_identity()
    with pytest.raises(Exception) as denied:
        _decide_h1(
            migrator,
            runtime,
            run_id=run.id,
            card=card,
            decision="ACCEPT",
            identity=author,
        )
    assert getattr(denied.value, "status_code", None) == 403
    with pytest.raises(Exception) as stale:
        _decide_h1(
            migrator,
            runtime,
            run_id=run.id,
            card=card,
            decision="ACCEPT",
            digest="00" * 32,
        )
    assert getattr(stale.value, "reason_code", None) == "STALE_ARTIFACT_DIGEST"
    rejected = _decide_h1(
        migrator,
        runtime,
        run_id=run.id,
        card=card,
        decision="REJECT",
    )
    assert rejected.hypothesisStatus == "REJECTED"
    assert rejected.artifactDigest == card["digest"]
    assert (rejected.run.status, rejected.run.currentStage) == ("WAITING_HUMAN", "H1")
    with pytest.raises(Exception) as again:
        _decide_h1(
            migrator,
            runtime,
            run_id=run.id,
            card=card,
            decision="ACCEPT",
        )
    assert getattr(again.value, "reason_code", None) == "H1_ALREADY_DECIDED"
    for remaining in _cards(runtime, run.id):
        rejected = _decide_h1(
            migrator,
            runtime,
            run_id=run.id,
            card=remaining,
            decision="REJECT",
        )
    assert (rejected.run.status, rejected.run.currentStage) == ("COMPLETED", "DONE")


@m11.db
def test_db_v2_h1_request_changes_rework_and_accept(
    m1405_seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = m1405_seeded
    _insert_inventory(migrator)
    _set_v2_sigma(migrator, SIGMA_OK)
    run, out = _start_v2_run(runtime, key_prefix="m1405-rework")
    s3 = _advance(runtime, run.id, out.run.revisionId, "m1405-rework-s3")
    _advance(runtime, run.id, s3.run.revisionId, "m1405-rework-s4")
    card = _cards(runtime, run.id)[0]
    changes = _decide_h1(
        migrator,
        runtime,
        run_id=run.id,
        card=card,
        decision="REQUEST_CHANGES",
        note="Please tighten the benign baseline",
    )
    assert changes.decision == "REQUEST_CHANGES"
    assert (changes.run.status, changes.run.currentStage) == ("RUNNING", "S2")
    s2_again = _advance(runtime, run.id, changes.run.revisionId, "m1405-rework-s2b")
    assert s2_again.gateResult.outcome == "PASS"
    s3_again = _advance(runtime, run.id, s2_again.run.revisionId, "m1405-rework-s3b")
    assert s3_again.run.currentStage == "S4"
    s4_again = _advance(runtime, run.id, s3_again.run.revisionId, "m1405-rework-s4b")
    assert s4_again.gateResult.outcome == "PASS"
    new_cards = _cards(runtime, run.id)
    reworked = [
        row for row in new_cards if parse_card_view(row).reworkRound == 1
    ]
    assert len(reworked) == 1
    reworked_view = parse_card_view(reworked[0])
    assert type(reworked_view) is HuntCardViewV2
    assert reworked_view.card.techniqueId == parse_card_view(card).card.techniqueId
    assert reworked_view.reviewNote == "Please tighten the benign baseline"
    s2_reworked = [
        row
        for row in _artifacts(runtime, run.id)
        if row["artifact_type"] == "HYPOTHESIS_PROPOSAL"
    ][-1]
    reworked_assessment = next(
        p.assessment
        for p in parse_hypothesis_batch(s2_reworked).proposals
        if p.techniqueId == reworked_view.card.techniqueId
    )
    assert reworked_view.assessment == reworked_assessment
    accepted = _decide_h1(
        migrator,
        runtime,
        run_id=run.id,
        card=reworked[0],
        decision="ACCEPT",
    )
    assert accepted.hypothesisStatus == "ACCEPTED"
    for remaining in _cards(runtime, run.id):
        accepted = _decide_h1(
            migrator,
            runtime,
            run_id=run.id,
            card=remaining,
            decision="ACCEPT",
        )
    assert (accepted.run.status, accepted.run.currentStage) == ("RUNNING", "S6")
