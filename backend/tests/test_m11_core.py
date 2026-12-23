"""M11 H-03 harness core: contracts, registry, policy gate, gates, store, service and routes.

Pure tests pin the immutable artifact contract, the pure state machine, the
default-deny policy gate and the G0 gate. Database/HTTP tests run against the
disposable test database (head 0045) and prove the vertical slice
"create run -> append S0 artifact -> G0 -> timeline", idempotent replay,
kill-switch, budget, tenant isolation, role rules, cancel and the audit mirror.
All data here is synthetic.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ForbiddenError, ValidationError
from app.main import create_app
from app.modules.harness.artifact_store import ArtifactStore, validate_artifact_input
from app.modules.harness.contracts import (
    STAGE_SET_VERSION,
    AdvanceArtifact,
    BudgetSpec,
    BudgetSpent,
    RunContext,
    RunCreateRequest,
    TriggerRef,
    assert_safe_value,
    canonical_body,
    digest_body,
    trigger_digest,
)
from app.modules.harness.gates import (
    GATE_ARTIFACT_TYPE,
    GATE_OUTCOMES,
    GateEvaluation,
    GateNotImplementedError,
    StageArtifactInvalid,
    evaluate_g0,
    evaluate_gate,
)
from app.modules.harness.policy_gate import (
    ALLOWED_CLIENTS_V1,
    EXTERNAL_EXECUTE_TOOLS_V1,
    HUMAN_ONLY_TOOLS_V1,
    ROLE_TOOLS_V1,
    TOOL_CLASSES_V1,
    PolicyGate,
    ToolRequest,
    kill_switch_active,
)
from app.modules.harness.registry import (
    GateResult,
    InvalidTransition,
    RunState,
    StageRegistry,
)
from app.modules.harness.run_service import (
    create_run,
    get_run,
    list_runs,
)
from app.modules.identity.scope import apply_identity_scope
from tests.conftest import build_settings
from tests.m8_llm_spy import socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0045"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-000000113a00")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-000000113b00")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-000000113a01")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-000000113a02")
STEWARD_A = uuid.UUID("00000000-0000-4000-8000-000000113a03")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-000000113b01")
REVIEWER_B = uuid.UUID("00000000-0000-4000-8000-000000113b02")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-000000113a11")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-000000113a12")
REPORT_B = uuid.UUID("00000000-0000-4000-8000-000000113b11")
REVISION_B = uuid.UUID("00000000-0000-4000-8000-000000113b12")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-000000113a21")
MATCH_B = uuid.UUID("00000000-0000-4000-8000-000000113b21")
PROFILE_A = uuid.UUID("00000000-0000-4000-8000-000000113a31")
PROFILE_B = uuid.UUID("00000000-0000-4000-8000-000000113b31")
INVENTORY_A = uuid.UUID("00000000-0000-4000-8000-000000113a41")
INVENTORY_B = uuid.UUID("00000000-0000-4000-8000-000000113b41")

DIGEST_A = "a1" * 32
DIGEST_B = "b1" * 32
PROFILE_DIGEST_A = "c1" * 32
PROFILE_DIGEST_B = "c2" * 32
INVENTORY_DIGEST_A = "d1" * 32
INVENTORY_DIGEST_B = "d2" * 32
QUESTION_DIGEST = "e1" * 32
FORBIDDEN_QUESTION_DIGEST = "e2" * 32
BUDGET = {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 8, "maxStages": 12}
REPORT_REF_A = {
    "reportId": str(REPORT_A),
    "reportRevisionId": str(REVISION_A),
    "reportDigest": DIGEST_A,
}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


# ---------------------------------------------------------------------------
# Pure contract tests
# ---------------------------------------------------------------------------


def _context_payload() -> dict[str, Any]:
    ref = TriggerRef.model_validate(REPORT_REF_A)
    return {
        "schemaVersion": 1,
        "customerId": str(CUSTOMER_A),
        "runId": str(uuid.UUID("00000000-0000-4000-8000-000000113f01")),
        "trigger": {
            "kind": "REPORT_REVISION",
            "ref": REPORT_REF_A,
            "triggerDigest": trigger_digest(ref),
        },
        "reportId": str(REPORT_A),
        "reportRevisionId": str(REVISION_A),
        "reportDigest": DIGEST_A,
        "profileRevisionId": str(PROFILE_A),
        "profileDigest": PROFILE_DIGEST_A,
        "inventoryRevisionId": str(INVENTORY_A),
        "inventoryDigest": INVENTORY_DIGEST_A,
        "relevance": {
            "outcome": "MATCH",
            "ruleVersion": "relevance-v1",
            "factors": ["geo:kz", "sector:aviation", "geo:kz"],
        },
        "scope": {
            "assets": ["asset-b", "asset-a", "asset-a"],
            "segments": ["segment-a"],
            "exclusions": [],
        },
        "budget": BUDGET,
        "stageSetVersion": STAGE_SET_VERSION,
    }


def test_contracts_are_frozen_strict_and_canonical_digest_is_stable() -> None:
    context = RunContext.model_validate(_context_payload())
    dumped = context.model_dump(mode="json")
    assert dumped["schemaVersion"] == 1
    assert dumped["relevance"]["factors"] == ["geo:kz", "sector:aviation"]
    assert dumped["scope"]["assets"] == ["asset-a", "asset-b"]

    canonical = canonical_body(dumped)
    assert canonical == json.dumps(
        json.loads(canonical), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert digest_body(dumped) == expected
    assert digest_body(context) == expected
    # Same content, different insertion order -> the same digest.
    reordered = {key: dumped[key] for key in reversed(list(dumped))}
    assert digest_body(reordered) == expected

    with pytest.raises(PydanticValidationError):
        context.relevance.outcome = "MATCH"  # type: ignore[misc]
    with pytest.raises(PydanticValidationError):
        RunContext.model_validate({**dumped, "extra": True})
    with pytest.raises(PydanticValidationError):
        RunContext.model_validate(
            {
                **dumped,
                "relevance": {
                    "outcome": "MATCH",
                    "ruleVersion": "relevance-v1",
                    "factors": [],
                    "token": "x",
                },
            }
        )
    with pytest.raises(PydanticValidationError):
        TriggerRef.model_validate({**REPORT_REF_A, "password": "x"})
    with pytest.raises(PydanticValidationError):
        BudgetSpec.model_validate({**BUDGET, "maxStages": -1})
    with pytest.raises(ValidationError):
        assert_safe_value({"outer": {"Token": "x"}})
    with pytest.raises(ValidationError):
        assert_safe_value({"ref": "vault://cyberjab/secret"})
    with pytest.raises(PydanticValidationError):
        RunContext.model_validate(
            {
                **dumped,
                "trigger": {
                    "kind": "REPORT_REVISION",
                    "ref": REPORT_REF_A,
                    "triggerDigest": "0" * 64,
                },
            }
        )
    with pytest.raises(PydanticValidationError):
        RunContext.model_validate(
            {
                **dumped,
                "trigger": {
                    "kind": "ANALYST_QUESTION",
                    "ref": {"analystQuestionDigest": QUESTION_DIGEST},
                    "triggerDigest": trigger_digest(
                        TriggerRef.model_validate(
                            {"analystQuestionDigest": QUESTION_DIGEST}
                        )
                    ),
                },
                "reportId": str(REPORT_A),
                "reportRevisionId": None,
                "reportDigest": None,
            }
        )
    with pytest.raises(PydanticValidationError):
        RunCreateRequest.model_validate(
            {
                "triggerKind": "REPORT_REVISION",
                "triggerRef": {"analystQuestionDigest": QUESTION_DIGEST},
                "budgetLimits": BUDGET,
            }
        )


def test_stage_registry_next_is_pure_and_covers_g0_branches() -> None:
    running_s0 = RunState(status="RUNNING", current_stage="S0")
    assert StageRegistry.next(running_s0, GateResult(gate="G0", outcome="PASS")) == (
        StageRegistry.next(running_s0, GateResult(gate="G0", outcome="PASS"))
    )
    assert StageRegistry.next(running_s0, GateResult("G0", "PASS")).status == "RUNNING"
    assert (
        StageRegistry.next(running_s0, GateResult("G0", "PASS")).current_stage == "S1"
    )
    parked = StageRegistry.next(running_s0, GateResult("G0", "NEEDS_CONTEXT"))
    assert (parked.status, parked.current_stage) == ("WAITING_HUMAN", "S0")
    skipped = StageRegistry.next(running_s0, GateResult("G0", "SKIP"))
    assert (skipped.status, skipped.current_stage) == ("COMPLETED", "DONE")

    terminal = RunState(status="COMPLETED", current_stage="DONE")
    with pytest.raises(InvalidTransition):
        StageRegistry.next(terminal, GateResult("G0", "PASS"))
    with pytest.raises(InvalidTransition):
        StageRegistry.next(
            RunState(status="WAITING_HUMAN", current_stage="S0"),
            GateResult("G0", "PASS"),
        )
    with pytest.raises(InvalidTransition):
        StageRegistry.next(running_s0, GateResult("G1", "PASS"))
    with pytest.raises(InvalidTransition):
        StageRegistry.next(RunState("RUNNING", "S0"), GateResult("G0", "FAIL"))

    h1 = StageRegistry.next(
        RunState("WAITING_HUMAN", "H1"), GateResult("H1", "ACCEPT")
    )
    assert (h1.status, h1.current_stage) == ("RUNNING", "S6")
    h1_changes = StageRegistry.next(
        RunState("WAITING_HUMAN", "H1"), GateResult("H1", "REQUEST_CHANGES")
    )
    assert (h1_changes.status, h1_changes.current_stage) == ("RUNNING", "S2")
    h1_reject = StageRegistry.next(
        RunState("WAITING_HUMAN", "H1"), GateResult("H1", "REJECT")
    )
    assert h1_reject.status == "COMPLETED"
    h3 = StageRegistry.next(
        RunState("WAITING_HUMAN", "H3"), GateResult("H3", "ACCEPT")
    )
    assert (h3.status, h3.current_stage) == ("COMPLETED", "DONE")
    g3 = StageRegistry.next(RunState("RUNNING", "S3"), GateResult("G3", "NO_GO"))
    assert (g3.status, g3.current_stage) == ("RUNNING", "S7")


def _tool_request(**overrides: Any) -> ToolRequest:
    values: dict[str, Any] = {
        "customer_id": CUSTOMER_A,
        "run_id": uuid.UUID("00000000-0000-4000-8000-000000113f02"),
        "role": "HYPOTHESIS",
        "client": "harness.hypothesis",
        "tool": "read_relevance",
        "actor_id": None,
        "actor_kind": "AGENT",
        "arg_digest": "f" * 64,
        "stage": "S2",
    }
    values.update(overrides)
    return ToolRequest(**values)


def test_policy_gate_default_deny_never_allows_external_execute_or_human_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budget = BudgetSpec.model_validate(BUDGET)
    spent = BudgetSpent()
    allowed = (CUSTOMER_A,)
    gate = PolicyGate(session=None)

    with socket_guard():
        assert gate.evaluate(
            _tool_request(), allowed_customer_ids=allowed, budget=budget, spent=spent
        ).verdict == "ALLOW"
        assert gate.evaluate(
            _tool_request(tool="execute_shell"),
            allowed_customer_ids=allowed,
        ).verdict == "DENY"
        assert gate.evaluate(
            _tool_request(tool="execute_shell"),
            allowed_customer_ids=allowed,
        ).reason_code == "UNKNOWN_TOOL"
        assert gate.evaluate(
            _tool_request(role="EVIL"), allowed_customer_ids=allowed
        ).reason_code == "UNKNOWN_ROLE"
        assert gate.evaluate(
            _tool_request(client="rogue-client"), allowed_customer_ids=allowed
        ).reason_code == "UNKNOWN_CLIENT"
        assert gate.evaluate(
            _tool_request(actor_kind="ROOT"), allowed_customer_ids=allowed
        ).reason_code == "UNKNOWN_ACTOR_KIND"
        assert gate.evaluate(
            _tool_request(tool="memory.accept"),
            allowed_customer_ids=allowed,
        ).reason_code == "HUMAN_ONLY_TOOL"
        assert gate.evaluate(
            _tool_request(role="REPORTER", tool="publish_report"),
            allowed_customer_ids=allowed,
        ).reason_code == "HUMAN_ONLY_TOOL"
        assert gate.evaluate(
            _tool_request(tool="propose_intel_brief"),
            allowed_customer_ids=allowed,
        ).reason_code == "TOOL_OUTSIDE_ROLE"
        assert gate.evaluate(
            _tool_request(customer_id=CUSTOMER_B),
            allowed_customer_ids=allowed,
            run_customer_id=CUSTOMER_A,
        ).reason_code == "TENANT_SCOPE"
        assert gate.evaluate(
            _tool_request(tool="read_relevance"),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=BudgetSpent(maxToolCalls=budget.maxToolCalls),
        ).reason_code == "budget_stopped"

        for role in ROLE_TOOLS_V1:
            for tool in EXTERNAL_EXECUTE_TOOLS_V1:
                decision = gate.evaluate(
                    _tool_request(role=role, tool=tool),
                    allowed_customer_ids=allowed,
                )
                assert decision.verdict == "DENY"
                assert decision.reason_code == "EXTERNAL_EXECUTE_DENIED"
            for tool in HUMAN_ONLY_TOOLS_V1:
                decision = gate.evaluate(
                    _tool_request(role=role, tool=tool),
                    allowed_customer_ids=allowed,
                )
                assert decision.verdict == "DENY"
                assert decision.reason_code == "HUMAN_ONLY_TOOL"
            assert not ROLE_TOOLS_V1[role] & HUMAN_ONLY_TOOLS_V1
            assert not ROLE_TOOLS_V1[role] & EXTERNAL_EXECUTE_TOOLS_V1

        assert TOOL_CLASSES_V1["siem.execute_query"] == "EXTERNAL_EXECUTE"
        assert "harness.hypothesis" in ALLOWED_CLIENTS_V1

    monkeypatch.setenv("HARNESS_KILL_SWITCH", "true")
    assert kill_switch_active() is True
    killed = gate.evaluate(_tool_request(), allowed_customer_ids=allowed)
    assert (killed.verdict, killed.reason_code) == ("DENY", "KILL_SWITCH")
    monkeypatch.delenv("HARNESS_KILL_SWITCH")
    assert kill_switch_active() is False
    assert gate.evaluate(_tool_request(), allowed_customer_ids=allowed).verdict == "ALLOW"
    monkeypatch.setenv("MODEL_EGRESS_KILL_SWITCH", "1")
    assert gate.evaluate(_tool_request(), allowed_customer_ids=allowed).reason_code == (
        "KILL_SWITCH"
    )


def test_gates_g0_rules_and_g1_g5_skeleton() -> None:
    run = {
        "id": uuid.UUID("00000000-0000-4000-8000-000000113f01"),
        "customer_id": CUSTOMER_A,
        "trigger_kind": "REPORT_REVISION",
        "trigger_ref": dict(REPORT_REF_A),
        "budget": BUDGET,
    }
    context = RunContext.model_validate(_context_payload())
    body = context.model_dump(mode="json")
    artifact = {
        "id": uuid.UUID("00000000-0000-4000-8000-000000113f03"),
        "run_id": run["id"],
        "stage": "S0",
        "artifact_type": "RUN_CONTEXT",
        "body": body,
        "digest": digest_body(body),
        "report_id": REPORT_A,
        "report_revision_id": REVISION_A,
        "report_digest": DIGEST_A,
        "profile_revision_id": PROFILE_A,
        "inventory_revision_id": INVENTORY_A,
    }
    matched = evaluate_g0(run, artifact)
    assert isinstance(matched, GateEvaluation)
    assert (matched.gate, matched.outcome, matched.reason_code) == (
        "G0",
        "PASS",
        "RELEVANCE_MATCH",
    )
    for outcome, expected in (
        ("UNKNOWN", ("NEEDS_CONTEXT", "RELEVANCE_UNKNOWN")),
        ("NO_MATCH", ("SKIP", "RELEVANCE_NO_MATCH")),
    ):
        unknown_ctx = context.model_copy(
            update={
                "relevance": context.relevance.model_copy(update={"outcome": outcome})
            }
        )
        unknown_body = unknown_ctx.model_dump(mode="json")
        evaluated = evaluate_g0(
            run,
            {
                **artifact,
                "body": unknown_body,
                "digest": digest_body(unknown_body),
            },
        )
        assert (evaluated.outcome, evaluated.reason_code) == expected

    with pytest.raises(StageArtifactInvalid):
        evaluate_g0(run, {**artifact, "digest": "0" * 64})
    with pytest.raises(StageArtifactInvalid):
        evaluate_g0(
            {**run, "budget": {**BUDGET, "maxStages": 99}},
            artifact,
        )
    with pytest.raises(StageArtifactInvalid):
        evaluate_g0({**run, "trigger_kind": "ANALYST_QUESTION"}, artifact)
    with pytest.raises(StageArtifactInvalid):
        evaluate_g0(run, {**artifact, "artifact_type": "INTEL_BRIEF"})

    assert GATE_OUTCOMES["G0"] == ("PASS", "NEEDS_CONTEXT", "SKIP")
    assert GATE_OUTCOMES["G5"] == ("PASS", "INCONCLUSIVE", "ESCALATE")
    assert GATE_ARTIFACT_TYPE["G0"] == "RUN_CONTEXT"
    assert GATE_ARTIFACT_TYPE["G4"] == "QUERY_DRAFT"
    for gate in ("G1", "G2", "G3", "G4", "G5"):
        with pytest.raises(GateNotImplementedError):
            evaluate_gate(gate, run, artifact)


# ---------------------------------------------------------------------------
# Database / HTTP fixtures
# ---------------------------------------------------------------------------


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
    return f"h03-{user_id.hex[-8:]}@test.local"


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'h03 tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'h03 tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        for user_id, roles, customer in (
            (ANALYST_A, ("ANALYST",), CUSTOMER_A),
            (REVIEWER_A, ("REVIEWER",), CUSTOMER_A),
            (STEWARD_A, ("CUSTOMER_STEWARD",), CUSTOMER_A),
            (ANALYST_B, ("ANALYST",), CUSTOMER_B),
            (REVIEWER_B, ("REVIEWER",), CUSTOMER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true) ON CONFLICT DO NOTHING"
                ),
                {"id": user_id, "email": _user_email(user_id), "name": str(user_id)[-8:]},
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
                    "(user_id, customer_id, access_level) "
                    "VALUES (:id, :customer, 'write') ON CONFLICT DO NOTHING"
                ),
                {"id": user_id, "customer": customer},
            )
        for profile, customer, no, digest in (
            (PROFILE_A, CUSTOMER_A, 1, PROFILE_DIGEST_A),
            (PROFILE_B, CUSTOMER_B, 1, PROFILE_DIGEST_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.profile_revisions "
                    "(id, customer_id, revision_no, content, content_digest) "
                    "VALUES (:id, :c, :no, CAST(:content AS jsonb), :digest) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": profile,
                    "c": customer,
                    "no": no,
                    "content": json.dumps({"name": f"h03 profile {no}"}),
                    "digest": digest,
                },
            )
        for inventory, customer, no, digest, creator in (
            (INVENTORY_A, CUSTOMER_A, 1, INVENTORY_DIGEST_A, ANALYST_A),
            (INVENTORY_B, CUSTOMER_B, 1, INVENTORY_DIGEST_B, ANALYST_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.inventory_revisions "
                    "(id, customer_id, revision_no, content, content_digest, "
                    "schema_marker, created_by) VALUES "
                    "(:id, :c, :no, CAST(:content AS jsonb), :digest, 'h03-v1', :by) "
                    "ON CONFLICT DO NOTHING"
                ),
                {
                    "id": inventory,
                    "c": customer,
                    "no": no,
                    "content": json.dumps({"fields": []}),
                    "digest": digest,
                    "by": creator,
                },
            )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:a, 'feed:h03-report-a'), (:b, 'feed:h03-report-b') "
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
                "(:ra, :a, 1, 'h03 report A', 'Synthetic report A body.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :da), "
                "(:rb, :b, 1, 'h03 report B', 'Synthetic report B body.', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :db) ON CONFLICT DO NOTHING"
            ),
            {"ra": REVISION_A, "rb": REVISION_B, "a": REPORT_A, "b": REPORT_B,
             "da": DIGEST_A, "db": DIGEST_B},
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
            {"ma": MATCH_A, "ca": CUSTOMER_A, "ra": REPORT_A,
             "mb": MATCH_B, "cb": CUSTOMER_B, "rb": REPORT_B},
        )


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE harness.runs DISABLE TRIGGER USER")
        )
        connection.execute(
            text("ALTER TABLE harness.artifacts DISABLE TRIGGER USER")
        )
        connection.execute(
            text("ALTER TABLE harness.run_events DISABLE TRIGGER USER")
        )
        connection.execute(
            text("ALTER TABLE harness.gate_results DISABLE TRIGGER USER")
        )
        connection.execute(
            text(
                "ALTER TABLE governance.audit_events DISABLE TRIGGER "
                "trg_governance_audit_events_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR attempted_customer_id IN (:a, :b) "
                "OR actor_id IN (:u1, :u2, :u3, :u4, :u5)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B, "u1": ANALYST_A, "u2": REVIEWER_A,
             "u3": STEWARD_A, "u4": ANALYST_B, "u5": REVIEWER_B},
        )
        connection.execute(
            text(
                "ALTER TABLE governance.audit_events ENABLE TRIGGER "
                "trg_governance_audit_events_immutable"
            )
        )
        for table in (
            "harness.gate_results",
            "harness.run_events",
            "harness.artifacts",
            "harness.runs",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        for table in (
            "harness.runs",
            "harness.artifacts",
            "harness.run_events",
            "harness.gate_results",
        ):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM relevance.matches WHERE customer_id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions DISABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE id IN (:ra, :rb)"
            ),
            {"ra": REVISION_A, "rb": REVISION_B},
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions ENABLE TRIGGER "
                "trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id IN (:a, :b)"),
            {"a": REPORT_A, "b": REPORT_B},
        )
        connection.execute(
            text("ALTER TABLE customers.profile_revisions DISABLE TRIGGER USER")
        )
        connection.execute(
            text("ALTER TABLE customers.inventory_revisions DISABLE TRIGGER USER")
        )
        connection.execute(
            text(
                "DELETE FROM customers.profile_revisions WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM customers.inventory_revisions WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text("ALTER TABLE customers.profile_revisions ENABLE TRIGGER USER")
        )
        connection.execute(
            text("ALTER TABLE customers.inventory_revisions ENABLE TRIGGER USER")
        )
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles WHERE user_id IN "
                "(:u1, :u2, :u3, :u4, :u5)"
            ),
            {"u1": ANALYST_A, "u2": REVIEWER_A, "u3": STEWARD_A,
             "u4": ANALYST_B, "u5": REVIEWER_B},
        )
        connection.execute(
            text(
                "DELETE FROM identity.users WHERE id IN "
                "(:u1, :u2, :u3, :u4, :u5)"
            ),
            {"u1": ANALYST_A, "u2": REVIEWER_A, "u3": STEWARD_A,
             "u4": ANALYST_B, "u5": REVIEWER_B},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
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


def _create(
    client: TestClient,
    headers: Mapping[str, str],
    *,
    customer: uuid.UUID = CUSTOMER_A,
    trigger_kind: str = "REPORT_REVISION",
    trigger_ref: Mapping[str, Any] | None = None,
    budget: Mapping[str, Any] | None = None,
) -> Any:
    ref: Mapping[str, Any] = trigger_ref or dict(REPORT_REF_A)
    return client.post(
        _runs_url(customer),
        headers=dict(headers),
        json={
            "triggerKind": trigger_kind,
            "triggerRef": dict(ref),
            "budgetLimits": dict(budget or BUDGET),
        },
    )


def _context_body(
    run: Mapping[str, Any],
    *,
    outcome: str = "MATCH",
    report_ref: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    ref_values: Mapping[str, Any] = report_ref or dict(run["triggerRef"])
    ref = TriggerRef.model_validate(ref_values)
    customer = str(run["customerId"])
    is_a = customer == str(CUSTOMER_A)
    trigger_kind = str(run["triggerKind"])
    body: dict[str, Any] = {
        "schemaVersion": 1,
        "customerId": customer,
        "runId": str(run["id"]),
        "trigger": {
            "kind": trigger_kind,
            "ref": dict(ref_values),
            "triggerDigest": trigger_digest(ref),
        },
        "reportId": str(REPORT_A) if is_a else str(REPORT_B),
        "reportRevisionId": str(REVISION_A) if is_a else str(REVISION_B),
        "reportDigest": DIGEST_A if is_a else DIGEST_B,
        "profileRevisionId": str(PROFILE_A) if is_a else str(PROFILE_B),
        "profileDigest": PROFILE_DIGEST_A if is_a else PROFILE_DIGEST_B,
        "inventoryRevisionId": str(INVENTORY_A) if is_a else str(INVENTORY_B),
        "inventoryDigest": INVENTORY_DIGEST_A if is_a else INVENTORY_DIGEST_B,
        "relevance": {
            "outcome": outcome,
            "ruleVersion": "relevance-v1",
            "factors": ["sector:aviation"],
        },
        "scope": {
            "assets": ["asset-a"],
            "segments": ["segment-a"],
            "exclusions": [],
        },
        "budget": dict(run["budgetLimits"]),
        "stageSetVersion": STAGE_SET_VERSION,
    }
    if trigger_kind != "REPORT_REVISION":
        body["reportId"] = None
        body["reportRevisionId"] = None
        body["reportDigest"] = None
    return body


def _advance(
    client: TestClient,
    headers: Mapping[str, str],
    run: Mapping[str, Any],
    *,
    customer: uuid.UUID = CUSTOMER_A,
    body: Mapping[str, Any] | None = None,
    key: str | None = "advance-key-1",
    expected_revision: str | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "expectedRevisionId": expected_revision or str(run["revisionId"]),
    }
    if key is not None:
        payload["idempotencyKey"] = key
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
    run: Mapping[str, Any],
    *,
    customer: uuid.UUID = CUSTOMER_A,
) -> Any:
    return client.get(
        f"{_runs_url(customer)}/{run['id']}/timeline",
        headers=dict(headers),
    )


def _audits(
    migrator: Engine,
    *,
    run_id: uuid.UUID | str | None = None,
    action: str | None = None,
    attempted_customer_id: uuid.UUID | None = None,
) -> list[Mapping[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if run_id is not None:
        clauses.append("correlation_id = :corr")
        params["corr"] = str(run_id)
    if action is not None:
        clauses.append("action = :action")
        params["action"] = action
    if attempted_customer_id is not None:
        clauses.append("attempted_customer_id = :attempted")
        params["attempted"] = attempted_customer_id
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with migrator.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT action, object_type, object_id, customer_id, "
                    "attempted_customer_id, correlation_id, payload "
                    f"FROM governance.audit_events {where} ORDER BY occurred_at, id"
                ),
                params,
            ).mappings()
        )


# ---------------------------------------------------------------------------
# Database / HTTP tests
# ---------------------------------------------------------------------------


@db
def test_vertical_slice_create_append_g0_pass_timeline_and_idempotent_replay(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        created = _create(client, analyst)
        assert created.status_code == 201, created.text
        run = created.json()
        assert run["status"] == "RUNNING"
        assert run["currentStage"] == "S0"
        assert run["customerId"] == str(CUSTOMER_A)
        assert run["budgetLimits"] == BUDGET
        assert run["budgetSpent"] == {
            "maxTokens": 0,
            "maxCost": 0,
            "maxToolCalls": 0,
            "maxStages": 0,
        }
        assert run["idempotencyKey"] == hashlib.sha256(
            f"REPORT_REVISION|{trigger_digest(TriggerRef.model_validate(REPORT_REF_A))}"
            f"|{CUSTOMER_A}|{STAGE_SET_VERSION}".encode()
        ).hexdigest()

        again = _create(client, analyst)
        assert again.status_code == 200, again.text
        assert again.json()["id"] == run["id"]
        with migrator.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM harness.runs WHERE customer_id = :c"),
                {"c": CUSTOMER_A},
            ).scalar_one() == 1

        body = _context_body(run)
        context = RunContext.model_validate(body)
        expected_digest = digest_body(context)
        first = _advance(client, analyst, run, body=body, key="advance-key-1")
        assert first.status_code == 200, first.text
        advanced = first.json()
        assert advanced["replayed"] is False
        assert advanced["run"]["status"] == "RUNNING"
        assert advanced["run"]["currentStage"] == "S1"
        assert advanced["run"]["revisionId"] != run["revisionId"]
        assert advanced["run"]["budgetSpent"] == {
            "maxTokens": 0,
            "maxCost": 0,
            "maxToolCalls": 0,
            "maxStages": 1,
        }
        artifact = advanced["artifact"]
        assert artifact["id"]
        assert artifact["digest"] == expected_digest
        assert artifact["digest"] == digest_body(artifact["body"])
        assert artifact["status"] == "PROPOSED"
        assert artifact["createdBy"] == str(ANALYST_A)
        assert artifact["reportId"] == str(REPORT_A)
        assert artifact["reportRevisionId"] == str(REVISION_A)
        assert artifact["reportDigest"] == DIGEST_A
        assert advanced["gateResult"]["gate"] == "G0"
        assert advanced["gateResult"]["outcome"] == "PASS"
        assert advanced["gateResult"]["reasonCode"] == "RELEVANCE_MATCH"
        gate_result_id = advanced["gateResult"]["id"]

        # Identical repeat (same body, old revision) is an idempotent replay.
        replay = _advance(client, analyst, run, body=body, key="advance-key-1")
        assert replay.status_code == 200, replay.text
        replayed = replay.json()
        assert replayed["replayed"] is True
        assert replayed["run"]["currentStage"] == "S1"
        assert replayed["artifact"]["id"] == artifact["id"]
        assert replayed["gateResult"]["id"] == gate_result_id

        # Same key with different payload is a conflict, not a replay.
        changed = _context_body(run, outcome="UNKNOWN")
        reused = _advance(client, analyst, run, body=changed, key="advance-key-1")
        assert reused.status_code == 409, reused.text

        # A second new request at S1 (unimplemented stage) is blocked.
        second = _advance(client, analyst, advanced["run"], body=None, key="advance-2")
        assert second.status_code == 409, second.text

        with migrator.connect() as connection:
            counts = connection.execute(
                text(
                    "SELECT "
                    "(SELECT count(*) FROM harness.runs WHERE customer_id = :c), "
                    "(SELECT count(*) FROM harness.artifacts WHERE customer_id = :c), "
                    "(SELECT count(*) FROM harness.gate_results WHERE customer_id = :c), "
                    "(SELECT count(*) FROM harness.run_events WHERE customer_id = :c)"
                ),
                {"c": CUSTOMER_A},
            ).one()
        assert tuple(counts) == (1, 1, 1, 3)

        timeline_response = _timeline(client, analyst, run)
        assert timeline_response.status_code == 200, timeline_response.text
        timeline = timeline_response.json()
        assert timeline["run"]["id"] == run["id"]
        assert [event["seq"] for event in timeline["events"]] == [1, 2, 3]
        assert [event["eventType"] for event in timeline["events"]] == [
            "RUN_CREATED",
            "ARTIFACT_APPENDED",
            "GATE_RESULT",
        ]
        assert timeline["events"][1]["payload"]["artifactId"] == artifact["id"]
        assert timeline["events"][1]["payload"]["digest"] == expected_digest
        assert timeline["events"][2]["payload"]["gate"] == "G0"
        assert timeline["events"][2]["payload"]["outcome"] == "PASS"
        assert timeline["events"][2]["payload"]["gateResultId"] == gate_result_id
        assert len(timeline["artifacts"]) == 1
        assert timeline["artifacts"][0]["digest"] == digest_body(
            timeline["artifacts"][0]["body"]
        )
        assert len(timeline["gateResults"]) == 1
        assert timeline["gateResults"][0]["outcome"] == "PASS"

        gate_audits = _audits(
            migrator, run_id=run["id"], action="HARNESS_GATE_RESULT"
        )
        assert len(gate_audits) == 1
        assert gate_audits[0]["object_type"] == "harness_gate_result"
        assert gate_audits[0]["customer_id"] == CUSTOMER_A
        assert gate_audits[0]["payload"]["gate"] == "G0"
        assert gate_audits[0]["payload"]["outcome"] == "PASS"

        fetched = client.get(
            f"{_runs_url()}/{run['id']}", headers=analyst
        )
        assert fetched.status_code == 200
        assert fetched.json()["currentStage"] == "S1"
        listed = client.get(_runs_url(), headers=analyst)
        assert listed.status_code == 200
        assert [row["id"] for row in listed.json()] == [run["id"]]


@db
def test_g0_needs_context_parks_run_and_blocks_further_advance(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _create(client, analyst).json()
        body = _context_body(run, outcome="UNKNOWN")
        advanced = _advance(client, analyst, run, body=body, key="needs-context")
        assert advanced.status_code == 200, advanced.text
        out = advanced.json()
        assert out["run"]["status"] == "WAITING_HUMAN"
        assert out["run"]["currentStage"] == "S0"
        assert out["gateResult"]["outcome"] == "NEEDS_CONTEXT"
        assert out["gateResult"]["reasonCode"] == "RELEVANCE_UNKNOWN"

        blocked = _advance(client, analyst, out["run"], body=None, key="after-park")
        assert blocked.status_code == 409, blocked.text
        blocked_audits = _audits(migrator, action="HARNESS_ADVANCE_BLOCKED")
        assert any(
            row["payload"]["reason"] == "RUN_AWAITING_HUMAN" for row in blocked_audits
        )
        with migrator.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM harness.gate_results "
                    "WHERE customer_id = :c AND run_id = :r"
                ),
                {"c": CUSTOMER_A, "r": run["id"]},
            ).scalar_one() == 1


@db
def test_g0_no_match_skip_completes_run_as_terminal(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _create(client, analyst).json()
        out = _advance(
            client, analyst, run, body=_context_body(run, outcome="NO_MATCH")
        ).json()
        assert out["run"]["status"] == "COMPLETED"
        assert out["run"]["currentStage"] == "DONE"
        assert out["gateResult"]["outcome"] == "SKIP"
        assert out["gateResult"]["reasonCode"] == "RELEVANCE_NO_MATCH"
        timeline = _timeline(client, analyst, run).json()
        assert [event["eventType"] for event in timeline["events"]] == [
            "RUN_CREATED",
            "ARTIFACT_APPENDED",
            "GATE_RESULT",
            "RUN_FINISHED",
        ]
        assert timeline["events"][-1]["payload"]["status"] == "COMPLETED"

        again = _advance(client, analyst, run, body=None, key="after-skip")
        assert again.status_code == 409, again.text
        audits = _audits(migrator, action="HARNESS_ADVANCE_BLOCKED")
        assert any(row["payload"]["reason"] == "RUN_TERMINAL" for row in audits)


@db
def test_advance_without_stage_artifact_is_blocked_and_audited(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _create(client, analyst).json()
        blocked = _advance(client, analyst, run, body=None, key="no-artifact")
        assert blocked.status_code == 409, blocked.text
        audits = _audits(migrator, run_id=run["id"], action="HARNESS_ADVANCE_BLOCKED")
        assert len(audits) == 1
        assert audits[0]["payload"]["reason"] == "STAGE_ARTIFACT_MISSING"
        assert audits[0]["customer_id"] == CUSTOMER_A

        stale = _advance(
            client, analyst, run, body=_context_body(run), key="stale",
            expected_revision=str(uuid.uuid4()),
        )
        assert stale.status_code == 409, stale.text
        stale_audits = _audits(
            migrator, run_id=run["id"], action="HARNESS_ADVANCE_BLOCKED"
        )
        assert any(row["payload"]["reason"] == "STALE_RUN_REVISION" for row in stale_audits)
        with migrator.connect() as connection:
            counts = connection.execute(
                text(
                    "SELECT (SELECT count(*) FROM harness.artifacts WHERE run_id = :r), "
                    "(SELECT count(*) FROM harness.gate_results WHERE run_id = :r), "
                    "(SELECT count(*) FROM harness.run_events WHERE run_id = :r)"
                ),
                {"r": run["id"]},
            ).one()
        assert tuple(counts) == (0, 0, 1)


@db
def test_invalid_artifact_and_trigger_ref_are_rejected_without_writes(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        bad_trigger = _create(
            client,
            analyst,
            trigger_ref={**REPORT_REF_A, "apiKey": "synthetic-key"},
        )
        assert bad_trigger.status_code == 422, bad_trigger.text
        run = _create(client, analyst).json()
        bad_body = {**_context_body(run), "token": "synthetic-token"}
        refused = _advance(client, analyst, run, body=bad_body, key="bad-body")
        assert refused.status_code == 422, refused.text
        nested = _context_body(run)
        nested["relevance"] = {
            **nested["relevance"],
            "secret": "synthetic-secret",
        }
        refused_nested = _advance(client, analyst, run, body=nested, key="bad-nested")
        assert refused_nested.status_code == 422, refused_nested.text
        with migrator.connect() as connection:
            counts = connection.execute(
                text(
                    "SELECT (SELECT count(*) FROM harness.runs WHERE customer_id = :c), "
                    "(SELECT count(*) FROM harness.artifacts WHERE customer_id = :c), "
                    "(SELECT count(*) FROM harness.run_events WHERE customer_id = :c)"
                ),
                {"c": CUSTOMER_A},
            ).one()
        assert tuple(counts) == (1, 0, 1)


@db
def test_foreign_tenant_gets_404_and_denial_audit(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst_a = _headers(ANALYST_A)
        analyst_b = _headers(ANALYST_B)
        run_a = _create(client, analyst_a).json()
        advanced = _advance(
            client, analyst_a, run_a, body=_context_body(run_a), key="a-advance"
        )
        assert advanced.status_code == 200, advanced.text
        advanced_run = advanced.json()["run"]

        # B reads A's run under B's own customer path -> 404.
        assert (
            client.get(f"{_runs_url(CUSTOMER_B)}/{run_a['id']}", headers=analyst_b)
            .status_code
            == 404
        )
        assert (
            _timeline(client, analyst_b, run_a, customer=CUSTOMER_B).status_code
            == 404
        )
        # B tries to reach customer A's path -> 404 before any read.
        assert client.get(_runs_url(CUSTOMER_A), headers=analyst_b).status_code == 404
        assert (
            _create(client, analyst_b, customer=CUSTOMER_A).status_code == 404
        )
        assert (
            _advance(
                client,
                analyst_b,
                advanced_run,
                customer=CUSTOMER_A,
                body=None,
                key="b-advance",
            ).status_code
            == 404
        )
        # B's list never shows A's run.
        listed_b = client.get(_runs_url(CUSTOMER_B), headers=analyst_b)
        assert listed_b.status_code == 200
        assert listed_b.json() == []

        tenant_audits = _audits(
            migrator, action="HARNESS_ACCESS_DENIED",
            attempted_customer_id=CUSTOMER_A,
        )
        assert tenant_audits
        assert all(row["customer_id"] is None for row in tenant_audits)
        assert all(row["payload"]["reason"] == "TENANT_SCOPE" for row in tenant_audits)

        with migrator.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM harness.run_events WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one() == 3


@db
def test_foreign_report_revision_pin_is_refused_by_definer_and_audited(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst_a = _headers(ANALYST_A)
        question_ref = {"analystQuestionDigest": QUESTION_DIGEST}
        created = _create(
            client,
            analyst_a,
            trigger_kind="ANALYST_QUESTION",
            trigger_ref=question_ref,
        )
        assert created.status_code == 201, created.text
        run = created.json()
        body = _context_body(run)
        # Report pins deliberately point at tenant B's revision.
        body["reportId"] = str(REPORT_B)
        body["reportRevisionId"] = str(REVISION_B)
        body["reportDigest"] = DIGEST_B
        refused = _advance(client, analyst_a, run, body=body, key="foreign-pin")
        assert refused.status_code == 403, refused.text
        audits = _audits(migrator, run_id=run["id"], action="HARNESS_ADVANCE_BLOCKED")
        assert any(
            row["payload"]["reason"] == "ARTIFACT_PIN_FORBIDDEN" for row in audits
        )
        with migrator.connect() as connection:
            assert connection.execute(
                text(
                    "SELECT count(*) FROM harness.artifacts WHERE customer_id = :c"
                ),
                {"c": CUSTOMER_A},
            ).scalar_one() == 0


@db
def test_role_rules_analyst_starts_reviewer_reads_but_cannot_start_or_advance(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        steward = _headers(STEWARD_A)

        refused_create = _create(client, reviewer)
        assert refused_create.status_code == 403, refused_create.text
        assert _create(client, steward).status_code == 403
        assert client.get(_runs_url(), headers=reviewer).status_code == 200
        assert client.get(_runs_url(), headers=steward).status_code == 403
        assert client.post(_runs_url()).status_code == 401

        run = _create(client, analyst).json()
        assert client.get(f"{_runs_url()}/{run['id']}", headers=reviewer).status_code == 200
        assert _timeline(client, reviewer, run).status_code == 200
        assert _advance(
            client, reviewer, run, body=_context_body(run), key="reviewer-advance"
        ).status_code == 403
        assert client.post(
            f"{_runs_url()}/{run['id']}/cancel",
            headers=reviewer,
            json={"reasonCode": "REVIEWER_CANCEL"},
        ).status_code == 403

        denied = _audits(migrator, action="HARNESS_ACCESS_DENIED")
        reasons = [row["payload"]["reason"] for row in denied]
        assert reasons.count("ROLE_DENIED") >= 5
        assert all(row["customer_id"] == CUSTOMER_A for row in denied)
        with migrator.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM harness.runs WHERE customer_id = :c"),
                {"c": CUSTOMER_A},
            ).scalar_one() == 1


@db
def test_cancel_run_is_terminal_and_audited(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        reviewer = _headers(REVIEWER_A)
        run = _create(client, analyst).json()
        cancelled = client.post(
            f"{_runs_url()}/{run['id']}/cancel",
            headers=analyst,
            json={"reasonCode": "ANALYST_CANCELLED"},
        )
        assert cancelled.status_code == 200, cancelled.text
        out = cancelled.json()
        assert out["status"] == "CANCELLED"
        assert out["currentStage"] == "DONE"
        assert out["revisionId"] != run["revisionId"]
        timeline = _timeline(client, reviewer, run).json()
        assert [event["eventType"] for event in timeline["events"]] == [
            "RUN_CREATED",
            "CANCELLED",
        ]
        assert timeline["events"][-1]["payload"]["reasonCode"] == "ANALYST_CANCELLED"
        audit_rows = _audits(
            migrator, run_id=run["id"], action="HARNESS_RUN_CANCELLED"
        )
        assert len(audit_rows) == 1
        assert audit_rows[0]["payload"]["reasonCode"] == "ANALYST_CANCELLED"

        assert _advance(
            client, analyst, out, body=None, key="after-cancel"
        ).status_code == 409
        again = client.post(
            f"{_runs_url()}/{run['id']}/cancel",
            headers=analyst,
            json={"reasonCode": "ANALYST_CANCELLED"},
        )
        assert again.status_code == 409, again.text
        blocked = _audits(migrator, action="HARNESS_ADVANCE_BLOCKED")
        assert any(row["payload"]["reason"] == "RUN_TERMINAL" for row in blocked)


@db
def test_kill_switch_fails_run_before_any_stage_write_and_is_audited(
    seeded: tuple[Engine, Engine],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        run = _create(client, analyst).json()
        monkeypatch.setenv("HARNESS_KILL_SWITCH", "true")
        killed = _advance(
            client, analyst, run, body=_context_body(run), key="killed-advance"
        )
        assert killed.status_code == 200, killed.text
        out = killed.json()
        assert out["run"]["status"] == "FAILED"
        assert out["run"]["currentStage"] == "S0"
        assert out["artifact"] is None
        assert out["gateResult"] is None
        timeline = _timeline(client, analyst, run).json()
        assert [event["eventType"] for event in timeline["events"]] == [
            "RUN_CREATED",
            "KILLED",
        ]
        assert timeline["events"][-1]["payload"]["reasonCode"] == "KILL_SWITCH"
        assert timeline["artifacts"] == []
        assert timeline["gateResults"] == []
        killed_audits = _audits(
            migrator, run_id=run["id"], action="HARNESS_RUN_KILLED"
        )
        assert len(killed_audits) == 1
        assert killed_audits[0]["payload"]["reason"] == "KILL_SWITCH"

        monkeypatch.delenv("HARNESS_KILL_SWITCH")
        after = _advance(client, analyst, out["run"], body=None, key="after-kill")
        assert after.status_code == 409, after.text


@db
def test_budget_exhaustion_stops_run_before_gate(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    with _client() as client:
        analyst = _headers(ANALYST_A)
        zero_budget = {"maxTokens": 0, "maxCost": 0, "maxToolCalls": 2, "maxStages": 0}
        run = _create(client, analyst, budget=zero_budget).json()
        out = _advance(
            client, analyst, run, body=_context_body(run), key="budget-stop"
        )
        assert out.status_code == 200, out.text
        payload = out.json()
        assert payload["run"]["status"] == "FAILED"
        assert payload["artifact"] is None
        timeline = _timeline(client, analyst, run).json()
        assert timeline["events"][-1]["eventType"] == "STAGE_FAILED"
        assert timeline["events"][-1]["payload"]["reasonCode"] == "budget_stopped"
        audits = _audits(
            migrator, run_id=run["id"], action="HARNESS_RUN_BUDGET_STOPPED"
        )
        assert len(audits) == 1
        with migrator.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM harness.artifacts WHERE run_id = :r"),
                {"r": run["id"]},
            ).scalar_one() == 0


@db
def test_policy_gate_records_tool_decisions_and_denies_external_execute(
    seeded: tuple[Engine, Engine],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migrator, runtime = seeded
    for name in ("HARNESS_KILL_SWITCH", "MODEL_EGRESS_KILL_SWITCH"):
        monkeypatch.delenv(name, raising=False)
    analyst_identity = Identity(
        user_id=ANALYST_A,
        email=_user_email(ANALYST_A),
        display_name="h03 analyst A",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, analyst_identity)
        created = create_run(
            session,
            analyst_identity,
            customer_id=CUSTOMER_A,
            request=RunCreateRequest.model_validate(
                {
                    "triggerKind": "REPORT_REVISION",
                    "triggerRef": REPORT_REF_A,
                    "budgetLimits": BUDGET,
                }
            ),
        )
    run_id = created.run.id
    assert created.created is True

    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, analyst_identity)
        gate = PolicyGate(session)
        allowed = (CUSTOMER_A,)
        budget = BudgetSpec.model_validate(BUDGET)
        spent = BudgetSpent()
        session_ok = session.execute(
            text(
                "SELECT 1 FROM harness.authorized_run(:r, :ids)"
            ),
            {"r": run_id, "ids": [CUSTOMER_A]},
        ).scalar_one()
        assert session_ok == 1
        allowed_decision = gate.authorize(
            _tool_request(run_id=run_id),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=spent,
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert allowed_decision.verdict == "ALLOW"
        assert allowed_decision.event_id is not None
        assert allowed_decision.audit_id is not None

        external = gate.authorize(
            _tool_request(
                run_id=run_id, role="QUERY_BUILDER", client="harness.query_builder",
                tool="siem.execute_query", stage="S4",
            ),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=spent,
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert (external.verdict, external.reason_code) == (
            "DENY",
            "EXTERNAL_EXECUTE_DENIED",
        )
        human = gate.authorize(
            _tool_request(
                run_id=run_id, role="REPORTER", client="harness.reporter",
                tool="memory.accept", stage="H3",
            ),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=spent,
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert (human.verdict, human.reason_code) == ("DENY", "HUMAN_ONLY_TOOL")
        unknown_tool = gate.authorize(
            _tool_request(run_id=run_id, tool="execute_shell"),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=spent,
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert unknown_tool.reason_code == "UNKNOWN_TOOL"
        unknown_role = gate.authorize(
            _tool_request(run_id=run_id, role="EVIL"),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=spent,
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert unknown_role.reason_code == "UNKNOWN_ROLE"
        unknown_client = gate.authorize(
            _tool_request(run_id=run_id, client="rogue-client"),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=spent,
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert unknown_client.reason_code == "UNKNOWN_CLIENT"
        exhausted = gate.authorize(
            _tool_request(run_id=run_id),
            allowed_customer_ids=allowed,
            budget=budget,
            spent=BudgetSpent(maxToolCalls=budget.maxToolCalls),
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert (exhausted.verdict, exhausted.reason_code) == (
            "STOP",
            "budget_stopped",
        )
        foreign = gate.authorize(
            _tool_request(
                run_id=run_id, customer_id=CUSTOMER_B, actor_id=None
            ),
            allowed_customer_ids=(CUSTOMER_B,),
            budget=budget,
            spent=spent,
            run_customer_id=CUSTOMER_A,
            run_status="RUNNING",
        )
        assert (foreign.verdict, foreign.reason_code) == ("DENY", "TENANT_SCOPE")
        assert foreign.audit_id is not None
        assert foreign.event_id is None

        with socket_guard():
            killed_eval = PolicyGate(session=session, env={"HARNESS_KILL_SWITCH": "1"})
            assert killed_eval.authorize(
                _tool_request(run_id=run_id),
                allowed_customer_ids=allowed,
                budget=budget,
                spent=spent,
                run_customer_id=CUSTOMER_A,
                run_status="RUNNING",
            ).reason_code == "KILL_SWITCH"

    with migrator.connect() as connection:
        events = list(
            connection.execute(
                text(
                    "SELECT seq, event_type, stage, actor_kind, payload "
                    "FROM harness.run_events WHERE run_id = :r ORDER BY seq"
                ),
                {"r": run_id},
            ).mappings()
        )
        audits = list(
            connection.execute(
                text(
                    "SELECT action, actor_id, customer_id, attempted_customer_id, "
                    "correlation_id, payload FROM governance.audit_events "
                    "WHERE correlation_id = :corr AND action = 'HARNESS_TOOL_DECISION' "
                    "ORDER BY occurred_at, id"
                ),
                {"corr": str(run_id)},
            ).mappings()
        )
    tool_events = [row for row in events if row["event_type"] == "TOOL_DECISION"]
    # The foreign-tenant probe cannot write into tenant A's run timeline.
    assert len(tool_events) == 8
    assert all(row["stage"] == "POLICY" for row in tool_events)
    assert [row["payload"]["verdict"] for row in tool_events] == [
        "ALLOW",
        "DENY",
        "DENY",
        "DENY",
        "DENY",
        "DENY",
        "STOP",
        "DENY",
    ]
    assert all("argDigest" in row["payload"] for row in tool_events)
    assert all("rawArgs" not in row["payload"] for row in tool_events)
    assert len(audits) == 9
    assert all(row["action"] == "HARNESS_TOOL_DECISION" for row in audits)
    assert sorted(row["payload"]["verdict"] for row in audits) == [
        "ALLOW",
        "DENY",
        "DENY",
        "DENY",
        "DENY",
        "DENY",
        "DENY",
        "DENY",
        "STOP",
    ]
    reasons = sorted(row["payload"]["reasonCode"] for row in audits)
    assert reasons == [
        "ALLOWED",
        "EXTERNAL_EXECUTE_DENIED",
        "HUMAN_ONLY_TOOL",
        "KILL_SWITCH",
        "TENANT_SCOPE",
        "UNKNOWN_CLIENT",
        "UNKNOWN_ROLE",
        "UNKNOWN_TOOL",
        "budget_stopped",
    ]
    external_audit = [row for row in audits if row["payload"]["tool"] == "siem.execute_query"]
    assert len(external_audit) == 1
    assert external_audit[0]["payload"]["reasonCode"] == "EXTERNAL_EXECUTE_DENIED"
    foreign_audit = [
        row for row in audits if row["payload"]["reasonCode"] == "TENANT_SCOPE"
    ]
    assert len(foreign_audit) == 1
    assert foreign_audit[0]["customer_id"] is None
    assert foreign_audit[0]["attempted_customer_id"] == CUSTOMER_B
    assert "synthetic" not in json.dumps([dict(row["payload"]) for row in audits])

    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, analyst_identity)
        view = get_run(session, analyst_identity, customer_id=CUSTOMER_A, run_id=run_id)
    assert view.budgetSpent.maxToolCalls == 8
    assert view.budgetSpent.maxStages == 0


@db
def test_artifact_store_append_is_idempotent_and_reads_only_projections(
    seeded: tuple[Engine, Engine],
) -> None:
    _, runtime = seeded
    analyst_identity = Identity(
        user_id=ANALYST_A,
        email=_user_email(ANALYST_A),
        display_name="h03 analyst A",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, analyst_identity)
        created = create_run(
            session,
            analyst_identity,
            customer_id=CUSTOMER_A,
            request=RunCreateRequest.model_validate(
                {
                    "triggerKind": "REPORT_REVISION",
                    "triggerRef": REPORT_REF_A,
                    "budgetLimits": BUDGET,
                }
            ),
        )
        run = created.run
        artifact_input = AdvanceArtifact.model_validate(
            {
                "stage": "S0",
                "artifactType": "RUN_CONTEXT",
                "schemaVersion": 1,
                "body": _context_body(run.model_dump(mode="json")),
            }
        )
        validated = validate_artifact_input(artifact_input)
        assert validated.digest == digest_body(validated.body)
        store = ArtifactStore(session)
        first_id, first_created = store.append(
            customer_id=CUSTOMER_A,
            run_id=run.id,
            artifact=validated,
            created_by=ANALYST_A,
        )
        second_id, second_created = store.append(
            customer_id=CUSTOMER_A,
            run_id=run.id,
            artifact=validated,
            created_by=ANALYST_A,
        )
        assert (first_id, first_created) == (second_id, True)
        assert second_created is False
        rows = store.list_for_run(CUSTOMER_A, run.id)
        assert len(rows) == 1
        assert rows[0]["digest"] == validated.digest
        assert rows[0]["body"] == validated.body
        assert store.get(CUSTOMER_A, first_id) is not None
        with pytest.raises(ValidationError):
            validate_artifact_input(
                AdvanceArtifact.model_validate(
                    {
                        "stage": "S0",
                        "artifactType": "RUN_CONTEXT",
                        "schemaVersion": 1,
                        "body": {**_context_body(run.model_dump(mode="json")), "api_key": "x"},
                    }
                )
            )
        with pytest.raises(ValidationError):
            validate_artifact_input(
                AdvanceArtifact.model_validate(
                    {
                        "stage": "S0",
                        "artifactType": "INTEL_BRIEF",
                        "schemaVersion": 1,
                        "body": {},
                    }
                )
            )
        listed = list_runs(session, analyst_identity, customer_id=CUSTOMER_A)
        assert [row.id for row in listed] == [run.id]
        with pytest.raises(ForbiddenError):
            # The session is scoped to tenant A; a tenant B read stays denied.
            ArtifactStore(session).append(
                customer_id=CUSTOMER_B,
                run_id=run.id,
                artifact=validated,
                created_by=ANALYST_A,
            )
