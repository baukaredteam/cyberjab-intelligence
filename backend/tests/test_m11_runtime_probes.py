"""M11-H-09 final runtime probes over real HTTP (FastAPI/TestClient) and SQL.

Each probe asserts one contract of Rules §0 at runtime against the disposable
PostgreSQL test database at head 0046: tenant 404 + denial audit + RLS,
self-review 403 without writes, gate-skip 409 and replay idempotency, egress
spy (exactly four fields + per-call vault ref + zero sockets), pinned G4
static check, coverage-bounded verdict/escalation, memory only after H3,
HUNT_REPORT DRAFT with zero deliveries/legacy routes, and the 0046->0045->0044
downgrade guards.
"""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudHypothesisRequest,
    canonical_body,
)
from app.modules.harness.contracts import (
    ESCALATION_HEADING,
    REPORT_DISCLAIMER,
    AdvanceArtifact,
    AdvanceRequest,
    RunCreateRequest,
)
from app.modules.harness.gates import parse_card_view, parse_query_draft_batch
from app.modules.harness.orchestrator import Orchestrator
from app.modules.harness.run_service import create_run, get_run
from app.modules.identity.scope import apply_identity_scope
from tests.m8_llm_spy import detect_forbidden, socket_guard
from tests.test_m11_outcome import (
    _accept_all_cards,
    _accept_existing_run,
    _h2,
    _outcome_payload,
    _post_outcome,
)
from tests.test_m11_report_memory import (
    _PROMOTED,
    _cleanup_extras,
    _deliveries,
    _exports,
    _feedback_rows,
    _h3,
    _memory_rows,
    _product_rows,
    _seed_promoted_a,
    _to_h3,
)
from tests.test_m11_s0_s2 import (
    _cloud_model,
    _spy,
)
from tests.test_m11_s3_s4_h1 import (
    ANALYST_A,
    ANALYST_B,
    BUDGET,
    CUSTOMER_A,
    CUSTOMER_B,
    HEAD_REVISION,
    MIGRATOR_URL,
    PINNED_SIGMA_RULE,
    REPORT_A,
    REPORT_REF,
    REVIEWER_A,
    ROLELESS_A,
    RUNTIME_URL,
    SELF_A,
    _advance,
    _alembic_upgrade,
    _audits,
    _client,
    _context_body,
    _create,
    _gate_rows,
    _h1,
    _headers,
    _hypotheses,
    _insert_inventory_v2,
    _reset,
    _runs_url,
    _seed,
    _set_sigma_attachment,
    _timeline,
    _to_h1,
    _to_s2,
    _user_email,
    _version,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]

db = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATOR_URL),
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

REV_0043 = "0043"
REV_0044 = "0044"
REV_0045 = "0045"

_DOMAIN_TABLES = (
    "harness.runs",
    "harness.artifacts",
    "harness.run_events",
    "harness.gate_results",
    "products.products",
    "products.product_revisions",
    "products.deliveries",
    "products.export_artifacts",
    "memory.records",
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_feedback",
)


def _domain_counts(engine: Engine, customer: uuid.UUID = CUSTOMER_A) -> dict[str, int]:
    columns = ", ".join(
        f"(SELECT count(*) FROM {table} WHERE customer_id = :c) AS c{index}"
        for index, table in enumerate(_DOMAIN_TABLES)
    )
    with engine.connect() as connection:
        row = connection.execute(text(f"SELECT {columns}"), {"c": customer}).one()
    return {table: int(row[index]) for index, table in enumerate(_DOMAIN_TABLES)}


def _seed_roleless(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                "VALUES (:id, :email, 'm11-09 roleless', true) ON CONFLICT DO NOTHING"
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


def _cleanup_roleless(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE governance.audit_events DISABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM governance.audit_events WHERE actor_id = :id"),
            {"id": ROLELESS_A},
        )
        connection.execute(text("ALTER TABLE governance.audit_events ENABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE user_id = :id"),
            {"id": ROLELESS_A},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = :id"), {"id": ROLELESS_A}
        )


@pytest.fixture(scope="module")
def probe_migrator() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    engine = create_engine(MIGRATOR_URL)
    if _version(engine) != HEAD_REVISION:
        _alembic_upgrade()
    assert _version(engine) == HEAD_REVISION
    yield engine
    engine.dispose()


@pytest.fixture
def seeded(probe_migrator: Engine) -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    _cleanup_roleless(probe_migrator)
    _cleanup_extras(probe_migrator)
    _reset(probe_migrator)
    _seed(probe_migrator)
    _seed_roleless(probe_migrator)
    try:
        yield probe_migrator, runtime
    finally:
        _cleanup_roleless(probe_migrator)
        _cleanup_extras(probe_migrator)
        _reset(probe_migrator)
        runtime.dispose()


def _author_to_h1(
    client: TestClient,
    actor: Mapping[str, str],
    run: Mapping[str, Any],
    *,
    prefix: str,
) -> dict[str, Any]:
    s0 = _advance(client, actor, run, key=f"{prefix}-s0", body=_context_body(run))
    assert s0.status_code == 200, s0.text
    current = s0.json()["run"]
    for stage in ("s1", "s2", "s3", "s4"):
        response = _advance(client, actor, current, key=f"{prefix}-{stage}")
        assert response.status_code == 200, response.text
        current = response.json()["run"]
    assert (current["status"], current["currentStage"]) == ("WAITING_HUMAN", "H1")
    return current


def _author_to_s7(
    client: TestClient,
    migrator: Engine,
    *,
    requester: Mapping[str, str],
    analyst: Mapping[str, str],
    reviewer: Mapping[str, str],
    outcome_actor: Mapping[str, str],
    s7_actor: Mapping[str, str],
    prefix: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    created = _create(client, requester)
    assert created.status_code == 201, created.text
    run = _author_to_h1(client, analyst, created.json(), prefix=prefix)
    run, card, plan, _queries = _accept_existing_run(
        client, migrator, run, analyst=analyst, reviewer=reviewer
    )
    outcome = _post_outcome(
        client,
        outcome_actor,
        run["id"],
        _outcome_payload(
            card,
            plan,
            hits=[{"queryId": "story-1", "disposition": "FP"}],
            typed_outcomes=["DETECTION_OPPORTUNITY"],
        ),
    )
    assert outcome.status_code == 200, outcome.text
    outcome_json = outcome.json()
    h2 = _h2(client, reviewer, run["id"], outcome_json["artifact"], "ACCEPT")
    assert h2.status_code == 200, h2.text
    h2_json = h2.json()
    assert (h2_json["run"]["status"], h2_json["run"]["currentStage"]) == ("RUNNING", "S7")
    advanced = _advance(client, s7_actor, h2_json["run"], key=f"{prefix}-s7")
    assert advanced.status_code == 200, advanced.text
    s7 = advanced.json()
    assert s7["artifact"]["artifactType"] == "HUNT_REPORT_DRAFT"
    assert (s7["run"]["status"], s7["run"]["currentStage"]) == ("WAITING_HUMAN", "H3")
    timeline = _timeline(client, analyst, run["id"])
    report = next(
        artifact
        for artifact in timeline["artifacts"]
        if artifact["artifactType"] == "HUNT_REPORT_DRAFT"
    )
    candidates = next(
        artifact
        for artifact in timeline["artifacts"]
        if artifact["artifactType"] == "MEMORY_CANDIDATE"
    )
    return s7["run"], report, candidates


def _rls_counts(
    engine: Engine,
    *,
    app_customer: uuid.UUID,
    requested_customer: uuid.UUID,
    run_id: uuid.UUID | str,
) -> dict[str, int]:
    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(app_customer)},
        )
        connection.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(ANALYST_A)},
        )
        row = connection.execute(
            text(
                "SELECT "
                "(SELECT count(*) FROM harness.authorized_run("
                "CAST(:run AS uuid), ARRAY[CAST(:scope AS uuid)])) AS runs, "
                "(SELECT count(*) FROM harness.authorized_artifacts("
                "CAST(:run AS uuid), ARRAY[CAST(:scope AS uuid)])) AS artifacts, "
                "(SELECT count(*) FROM harness.authorized_gate_results("
                "CAST(:run AS uuid), ARRAY[CAST(:scope AS uuid)])) AS gates, "
                "(SELECT count(*) FROM harness.authorized_run_events("
                "CAST(:run AS uuid), ARRAY[CAST(:scope AS uuid)])) AS events"
            ),
            {"run": str(run_id), "scope": str(requested_customer)},
        ).mappings().one()
    return {key: int(row[key]) for key in ("runs", "artifacts", "gates", "events")}


def _runtime_audit_actions(
    engine: Engine, *, actor_id: uuid.UUID, customer_ids: tuple[uuid.UUID, ...]
) -> list[dict[str, Any]]:
    identity = Identity(
        user_id=actor_id,
        email=_user_email(actor_id),
        display_name="m11-09 rls probe",
        roles=(),
        customer_ids=customer_ids,
    )
    with Session(engine) as session, session.begin():
        apply_identity_scope(session, identity)
        rows = session.execute(
            text(
                "SELECT actor_id, action, customer_id, object_id, attempted_customer_id, "
                "payload FROM governance.audit_events "
                "WHERE action = 'HARNESS_ACCESS_DENIED' AND actor_id = :actor"
            ),
            {"actor": actor_id},
        ).mappings()
        return [dict(row) for row in rows]


def _alembic(*arguments: str, pgoptions: str | None = None) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    if pgoptions is not None:
        environment["PGOPTIONS"] = pgoptions
    environment["PGOPTIONS"] = (
        (environment.get("PGOPTIONS", "") + " -c app.allow_m15_drop=true").strip()
    )
    return subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _outcome_http(
    client: TestClient,
    migrator: Engine,
    *,
    analyst: Mapping[str, str],
    reviewer: Mapping[str, str],
    **kwargs: Any,
) -> dict[str, Any]:
    run, card, plan, _ = _accept_all_cards(
        client, migrator, analyst=analyst, reviewer=reviewer
    )
    response = _post_outcome(
        client, analyst, run["id"], _outcome_payload(card, plan, **kwargs)
    )
    assert response.status_code == 200, response.text
    return response.json()


@db
def test_probe_tenant_404_denial_audit_and_rls_ab(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    with _client() as client:
        analyst_a = _headers(ANALYST_A)
        analyst_b = _headers(ANALYST_B)
        roleless = _headers(ROLELESS_A)
        run, _ = _to_h1(client, analyst_a)
        timeline = _timeline(client, analyst_a, run["id"])
        card = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        plan = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_PLAN"
        )
        view = parse_card_view(card)
        hypothesis = next(
            row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
        )
        base = _runs_url(CUSTOMER_A)
        run_id = run["id"]
        outcome_body = _outcome_payload(card, plan)
        h1_body = {
            "artifactId": card["id"],
            "expectedArtifactDigest": card["digest"],
            "hypothesisId": str(view.card.id),
            "expectedRevisionId": str(hypothesis["revision_id"]),
            "decision": "ACCEPT",
        }
        decision_body = {
            "artifactId": str(uuid.uuid4()),
            "expectedArtifactDigest": "a" * 64,
            "decision": "ACCEPT",
        }
        context_path = (
            f"/api/analyst/v1/customers/{CUSTOMER_A}/harness/"
            f"report-run-context?report_id={REPORT_A}"
        )
        denied_requests: list[tuple[str, str, dict[str, Any] | None]] = [
            (
                "POST",
                base,
                {
                    "triggerKind": "REPORT_REVISION",
                    "triggerRef": REPORT_REF,
                    "budgetLimits": BUDGET,
                },
            ),
            ("GET", base, None),
            ("GET", f"{base}/{run_id}", None),
            ("GET", f"{base}/{run_id}/timeline", None),
            (
                "POST",
                f"{base}/{run_id}/advance",
                {"expectedRevisionId": run["revisionId"], "idempotencyKey": "foreign-advance"},
            ),
            ("POST", f"{base}/{run_id}/cancel", {"reasonCode": "FOREIGN"}),
            ("POST", f"{base}/{run_id}/outcome", outcome_body),
            ("POST", f"{base}/{run_id}/h1/decisions", h1_body),
            ("POST", f"{base}/{run_id}/h2/decisions", decision_body),
            ("POST", f"{base}/{run_id}/h3/decisions", decision_body),
            ("GET", context_path, None),
        ]
        before = _domain_counts(migrator)
        for method, path, body in denied_requests:
            response = client.request(method, path, headers=analyst_b, json=body)
            assert response.status_code == 404, f"{method} {path}: {response.text}"
            assert response.json()["code"] == "NOT_FOUND", response.text
        assert _domain_counts(migrator) == before

        roleless_response = client.get(base, headers=roleless)
        assert roleless_response.status_code == 403, roleless_response.text
        assert _domain_counts(migrator) == before

    expected_endpoints = {path.split("?")[0] for _method, path, _body in denied_requests}
    with migrator.connect() as connection:
        denial_rows = [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT actor_id, action, object_type, object_id, customer_id, "
                    "attempted_customer_id, correlation_id, payload "
                    "FROM governance.audit_events "
                    "WHERE action = 'HARNESS_ACCESS_DENIED' AND actor_id = :actor "
                    "ORDER BY occurred_at, id"
                ),
                {"actor": ANALYST_B},
            ).mappings()
        ]
        role_rows = [
            dict(row)
            for row in connection.execute(
                text(
                    "SELECT actor_id, action, object_type, object_id, customer_id, "
                    "attempted_customer_id, correlation_id, payload "
                    "FROM governance.audit_events "
                    "WHERE action = 'HARNESS_ACCESS_DENIED' AND actor_id = :actor "
                    "ORDER BY occurred_at, id"
                ),
                {"actor": ROLELESS_A},
            ).mappings()
        ]
    assert len(denial_rows) == len(denied_requests)
    assert {row["payload"]["endpoint"] for row in denial_rows} == expected_endpoints
    for row in denial_rows:
        assert row["payload"]["reason"] == "TENANT_SCOPE"
        assert row["payload"]["method"] in {"GET", "POST"}
        assert row["object_type"] == "harness_runs"
        assert row["object_id"] == CUSTOMER_A
        assert row["customer_id"] is None
        assert row["attempted_customer_id"] == CUSTOMER_A
        assert row["correlation_id"]
    assert len(role_rows) == 1
    assert role_rows[0]["payload"] == {
        "reason": "ROLE_DENIED",
        "endpoint": _runs_url(CUSTOMER_A),
        "method": "GET",
    }
    assert role_rows[0]["customer_id"] == CUSTOMER_A
    assert role_rows[0]["attempted_customer_id"] is None

    # RLS A/B through the tenant-scoped definers: the app scope and the caller's
    # customer list must both match the row owner.
    own_a = _rls_counts(
        runtime, app_customer=CUSTOMER_A, requested_customer=CUSTOMER_A, run_id=run_id
    )
    assert own_a["runs"] == 1
    assert own_a["artifacts"] == len(timeline["artifacts"])
    assert own_a["gates"] == len(timeline["gateResults"])
    assert own_a["events"] == len(timeline["events"])
    assert own_a["artifacts"] >= 1 and own_a["gates"] >= 1 and own_a["events"] >= 1
    for app_customer, requested in (
        (CUSTOMER_B, CUSTOMER_B),
        (CUSTOMER_B, CUSTOMER_A),
        (CUSTOMER_A, CUSTOMER_B),
    ):
        assert _rls_counts(
            runtime, app_customer=app_customer, requested_customer=requested, run_id=run_id
        ) == {"runs": 0, "artifacts": 0, "gates": 0, "events": 0}

    # Runtime RLS on the audit mirror: the tenant-A role denial is visible only
    # in A; tenant-scope denials (customer_id NULL) stay hidden from runtime.
    assert (
        len(_runtime_audit_actions(runtime, actor_id=ROLELESS_A, customer_ids=(CUSTOMER_A,)))
        == 1
    )
    assert (
        _runtime_audit_actions(runtime, actor_id=ROLELESS_A, customer_ids=(CUSTOMER_B,)) == []
    )
    assert (
        _runtime_audit_actions(runtime, actor_id=ANALYST_B, customer_ids=(CUSTOMER_A,)) == []
    )


def _card_and_hypothesis(
    client: TestClient,
    migrator: Engine,
    *,
    reader: Mapping[str, str],
    run_id: str,
) -> tuple[dict[str, Any], Any, Any]:
    timeline = _timeline(client, reader, run_id)
    card = next(
        artifact
        for artifact in timeline["artifacts"]
        if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
    )
    view = parse_card_view(card)
    hypothesis = next(
        row for row in _hypotheses(migrator) if str(row["id"]) == str(view.card.id)
    )
    return card, view, hypothesis


@db
def test_probe_self_review_h1_author_403_without_writes(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    self_user = _headers(SELF_A)
    with _client() as client:
        # Author self-review: SELF_A requests and advances the run.
        run_author = _author_to_h1(
            client, self_user, _create(client, self_user).json(), prefix="sr-h1-author"
        )
        card, view, hypothesis = _card_and_hypothesis(
            client, migrator, reader=self_user, run_id=run_author["id"]
        )
        before = _domain_counts(migrator)
        denied = _h1(
            client,
            self_user,
            run_author["id"],
            card,
            view.card.id,
            hypothesis["revision_id"],
            "ACCEPT",
        )
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "FORBIDDEN"
        assert _domain_counts(migrator) == before
        assert all(row["status"] == "PROPOSED" for row in _hypotheses(migrator))
        assert _feedback_rows(migrator, CUSTOMER_A) == []
        assert [g for g in _gate_rows(migrator, run_author["id"]) if g["gate"] == "H1"] == []
        assert _audits(
            migrator, run_id=run_author["id"], action="HARNESS_SELF_REVIEW_DENIED"
        )
        # A human gate cannot be skipped by advancing while waiting for H1.
        skip_advance = _advance(client, self_user, run_author, key="sr-h1-skip")
        assert skip_advance.status_code == 409, skip_advance.text
        assert _audits(migrator, run_id=run_author["id"], action="HARNESS_ADVANCE_BLOCKED")


@db
def test_probe_self_review_h1_requester_403_without_writes(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    self_user = _headers(SELF_A)
    with _client() as client:
        # Requester-only self-review: SELF_A requested the run, ANALYST_A authored.
        run_requester = _author_to_h1(
            client, analyst, _create(client, self_user).json(), prefix="sr-h1-requester"
        )
        card, view, hypothesis = _card_and_hypothesis(
            client, migrator, reader=analyst, run_id=run_requester["id"]
        )
        before = _domain_counts(migrator)
        denied_requester = _h1(
            client,
            self_user,
            run_requester["id"],
            card,
            view.card.id,
            hypothesis["revision_id"],
            "ACCEPT",
        )
        assert denied_requester.status_code == 403, denied_requester.text
        assert denied_requester.json()["code"] == "FORBIDDEN"
        assert _domain_counts(migrator) == before
        assert all(row["status"] == "PROPOSED" for row in _hypotheses(migrator))
        assert [g for g in _gate_rows(migrator, run_requester["id"]) if g["gate"] == "H1"] == []
        assert _audits(
            migrator, run_id=run_requester["id"], action="HARNESS_SELF_REVIEW_DENIED"
        )
        allowed = _h1(
            client,
            reviewer,
            run_requester["id"],
            card,
            view.card.id,
            hypothesis["revision_id"],
            "ACCEPT",
        )
        assert allowed.status_code == 200, allowed.text


@db
def test_probe_self_review_h2_author_403_without_writes(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    self_user = _headers(SELF_A)
    with _client() as client:
        run = _author_to_h1(
            client, analyst, _create(client, analyst).json(), prefix="sr-h2-author"
        )
        run, card, plan, _ = _accept_existing_run(
            client, migrator, run, analyst=analyst, reviewer=reviewer
        )
        outcome = _post_outcome(
            client,
            self_user,
            run["id"],
            _outcome_payload(
                card,
                plan,
                hits=[{"queryId": "story-1", "disposition": "FP"}],
                typed_outcomes=["DETECTION_OPPORTUNITY"],
            ),
        )
        assert outcome.status_code == 200, outcome.text
        outcome_json = outcome.json()
        before = _domain_counts(migrator)
        denied = _h2(client, self_user, run["id"], outcome_json["artifact"], "ACCEPT")
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "FORBIDDEN"
        assert _domain_counts(migrator) == before
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H2"] == []
        assert _audits(migrator, run_id=run["id"], action="HARNESS_SELF_REVIEW_DENIED")
        timeline = _timeline(client, analyst, run["id"])
        assert (timeline["run"]["status"], timeline["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H2",
        )
        allowed = _h2(client, reviewer, run["id"], outcome_json["artifact"], "ACCEPT")
        assert allowed.status_code == 200, allowed.text


@db
def test_probe_self_review_h2_requester_403_without_writes(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    self_user = _headers(SELF_A)
    with _client() as client:
        run = _author_to_h1(
            client, analyst, _create(client, self_user).json(), prefix="sr-h2-requester"
        )
        run, card, plan, _ = _accept_existing_run(
            client, migrator, run, analyst=analyst, reviewer=reviewer
        )
        outcome = _post_outcome(
            client,
            analyst,
            run["id"],
            _outcome_payload(
                card,
                plan,
                hits=[{"queryId": "story-1", "disposition": "FP"}],
                typed_outcomes=["DETECTION_OPPORTUNITY"],
            ),
        )
        assert outcome.status_code == 200, outcome.text
        before = _domain_counts(migrator)
        denied = _h2(client, self_user, run["id"], outcome.json()["artifact"], "ACCEPT")
        assert denied.status_code == 403, denied.text
        assert _domain_counts(migrator) == before
        assert [g for g in _gate_rows(migrator, run["id"]) if g["gate"] == "H2"] == []
        assert _audits(migrator, run_id=run["id"], action="HARNESS_SELF_REVIEW_DENIED")
        allowed = _h2(client, reviewer, run["id"], outcome.json()["artifact"], "ACCEPT")
        assert allowed.status_code == 200, allowed.text


@db
def test_probe_self_review_h3_requester_403_without_writes(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    self_user = _headers(SELF_A)
    with _client() as client:
        run, report, _candidates = _author_to_s7(
            client,
            migrator,
            requester=self_user,
            analyst=analyst,
            reviewer=reviewer,
            outcome_actor=analyst,
            s7_actor=analyst,
            prefix="sr-h3-requester",
        )
        assert report["createdBy"] == str(ANALYST_A)
        before = _domain_counts(migrator)
        denied = _h3(client, self_user, run["id"], report, "ACCEPT")
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "FORBIDDEN"
        assert _domain_counts(migrator) == before
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0
        assert _audits(migrator, run_id=run["id"], action="HARNESS_SELF_REVIEW_DENIED")
        allowed = _h3(client, reviewer, run["id"], report, "ACCEPT")
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["memoryDeferred"] is True


@db
def test_probe_self_review_h3_author_403_without_writes(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    self_user = _headers(SELF_A)
    with _client() as client:
        run, report, _candidates = _author_to_s7(
            client,
            migrator,
            requester=analyst,
            analyst=analyst,
            reviewer=reviewer,
            outcome_actor=analyst,
            s7_actor=self_user,
            prefix="sr-h3-author",
        )
        assert report["createdBy"] == str(SELF_A)
        before = _domain_counts(migrator)
        denied = _h3(client, self_user, run["id"], report, "ACCEPT")
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "FORBIDDEN"
        assert _domain_counts(migrator) == before
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _audits(migrator, run_id=run["id"], action="HARNESS_SELF_REVIEW_DENIED")
        allowed = _h3(client, reviewer, run["id"], report, "ACCEPT")
        assert allowed.status_code == 200, allowed.text


@db
def test_probe_gate_skip_409_replay_idempotency_and_no_duplicates(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    decision_body = {
        "artifactId": str(uuid.uuid4()),
        "expectedArtifactDigest": "b" * 64,
        "decision": "ACCEPT",
    }
    with _client() as client:
        created = _create(client, analyst)
        assert created.status_code == 201, created.text
        run = created.json()
        replay_create = _create(client, analyst)
        assert replay_create.status_code == 200, replay_create.text
        assert replay_create.json()["id"] == run["id"]
        with migrator.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT count(*) FROM harness.runs WHERE customer_id = :c"),
                    {"c": CUSTOMER_A},
                ).scalar_one()
                == 1
            )

        blocked = _advance(client, analyst, run, body=None, key="gate-skip-1")
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["code"] == "CONFLICT"
        audits = _audits(migrator, run_id=run["id"], action="HARNESS_ADVANCE_BLOCKED")
        assert len(audits) == 1
        assert audits[0]["payload"]["reason"] == "STAGE_ARTIFACT_MISSING"
        h1_body = {
            **decision_body,
            "hypothesisId": str(uuid.uuid4()),
            "expectedRevisionId": str(uuid.uuid4()),
        }
        for suffix, payload in (
            ("h1", h1_body),
            ("h2", decision_body),
            ("h3", decision_body),
        ):
            response = client.post(
                f"{_runs_url(CUSTOMER_A)}/{run['id']}/{suffix}/decisions",
                headers=reviewer,
                json=payload,
            )
            assert response.status_code == 409, f"{suffix}: {response.text}"
            assert response.json()["code"] == "CONFLICT"
        reasons = [
            row["payload"]["reason"]
            for row in _audits(migrator, run_id=run["id"], action="HARNESS_ADVANCE_BLOCKED")
            if row["payload"]["reason"] != "STAGE_ARTIFACT_MISSING"
        ]
        assert reasons == ["RUN_NOT_AT_H1", "RUN_NOT_AT_H2", "RUN_NOT_AT_H3"]

        body = _context_body(run)
        first = _advance(client, analyst, run, body=body, key="replay-s0")
        assert first.status_code == 200, first.text
        first_json = first.json()
        assert first_json["replayed"] is False
        assert (first_json["run"]["status"], first_json["run"]["currentStage"]) == (
            "RUNNING",
            "S1",
        )
        after_first = _domain_counts(migrator)
        assert after_first["harness.artifacts"] == 1
        assert after_first["harness.gate_results"] == 1

        replay = _advance(client, analyst, run, body=body, key="replay-s0")
        assert replay.status_code == 200, replay.text
        replay_json = replay.json()
        assert replay_json["replayed"] is True
        assert replay_json["artifact"]["id"] == first_json["artifact"]["id"]
        assert replay_json["gateResult"]["id"] == first_json["gateResult"]["id"]
        assert replay_json["run"]["revisionId"] == first_json["run"]["revisionId"]
        assert _domain_counts(migrator) == after_first

        # Reusing the key with a different body is refused and writes nothing.
        changed = _context_body(run)
        changed["scope"] = {
            "assets": ["asset-other"],
            "segments": ["segment-a"],
            "exclusions": [],
        }
        reused = _advance(client, analyst, run, body=changed, key="replay-s0")
        assert reused.status_code == 409, reused.text
        assert _domain_counts(migrator) == after_first

        s1 = _advance(client, analyst, first_json["run"], key="replay-s1")
        assert s1.status_code == 200, s1.text
        assert s1.json()["artifact"]["artifactType"] == "INTEL_BRIEF"
        after_s1 = _domain_counts(migrator)
        s1_replay = _advance(client, analyst, first_json["run"], key="replay-s1")
        assert s1_replay.status_code == 200, s1_replay.text
        assert s1_replay.json()["replayed"] is True
        assert s1_replay.json()["artifact"]["id"] == s1.json()["artifact"]["id"]
        assert _domain_counts(migrator) == after_s1
        with migrator.connect() as connection:
            seqs = [
                row[0]
                for row in connection.execute(
                    text("SELECT seq FROM harness.run_events WHERE run_id = :r ORDER BY seq"),
                    {"r": run["id"]},
                ).all()
            ]
            duplicates = connection.execute(
                text(
                    "SELECT count(*) - count(DISTINCT seq) FROM harness.run_events "
                    "WHERE run_id = :r"
                ),
                {"r": run["id"]},
            ).scalar_one()
        assert seqs == sorted(set(seqs))
        assert duplicates == 0


def _egress_identity() -> Identity:
    return Identity(
        user_id=ANALYST_A,
        email=_user_email(ANALYST_A),
        display_name="m11-09 egress analyst",
        roles=("ANALYST",),
        customer_ids=(CUSTOMER_A,),
    )


def _service_run_for(runtime: Engine, identity: Identity) -> Any:
    with Session(runtime) as session, session.begin():
        apply_identity_scope(session, identity)
        created = create_run(
            session,
            identity,
            customer_id=CUSTOMER_A,
            request=RunCreateRequest.model_validate(
                {
                    "triggerKind": "REPORT_REVISION",
                    "triggerRef": dict(REPORT_REF),
                    "budgetLimits": dict(BUDGET),
                }
            ),
        )
        return created.run


@db
def test_probe_egress_spy_four_fields_vault_per_call(
    seeded: tuple[Engine, Engine],
) -> None:
    _, runtime = seeded
    expected_keys = {"organizationName", "logSourceTypes", "fieldNames", "techniqueId"}
    assert set(CLOUD_REQUEST_KEYS) == expected_keys

    identity = _egress_identity()
    run = _service_run_for(runtime, identity)
    spy = _spy()
    model = _cloud_model(spy)

    def advance(
        session: Session,
        *,
        expected: uuid.UUID,
        key: str,
        body: Mapping[str, Any] | None = None,
    ) -> Any:
        artifact = None
        if body is not None:
            artifact = AdvanceArtifact.model_validate(
                {"stage": "S0", "artifactType": "RUN_CONTEXT", "body": dict(body)}
            )
        return Orchestrator(session, model=model).advance(
            identity,
            customer_id=CUSTOMER_A,
            run_id=run.id,
            request=AdvanceRequest(
                expectedRevisionId=expected, idempotencyKey=key, artifact=artifact
            ),
        )

    with Session(runtime) as session, session.begin():
        out = advance(
            session,
            expected=run.revisionId,
            key="egress-s0",
            body=_context_body(run.model_dump(mode="json")),
        )
    with Session(runtime) as session, session.begin():
        out = advance(session, expected=out.run.revisionId, key="egress-s1")
    with Session(runtime) as session, session.begin():
        out = advance(session, expected=out.run.revisionId, key="egress-s2")

    assert out.run.currentStage == "S3"
    assert spy.attempts == 2
    assert len(spy.captured) == 2
    assert spy.resolves == spy.attempts == 2
    assert model.api_key_ref.startswith("vault://")
    sent = spy.sent_text()
    assert detect_forbidden(sent) == {}
    assert "SYNTHETIC_REPORT_BODY_" not in sent
    for call in spy.captured:
        assert set(call.body) == expected_keys
        assert set(canonical_body(CloudHypothesisRequest.model_validate(call.body))) == (
            expected_keys
        )
        text_body = call.body_bytes.decode("utf-8")
        assert "SYNTHETIC_REPORT_BODY_" not in text_body
        assert detect_forbidden(text_body) == {}
        assert call.headers["Authorization"] == "<MASKED>"
    with Session(runtime) as session:
        view = get_run(session, identity, customer_id=CUSTOMER_A, run_id=run.id)
    assert view.budgetSpent.maxTokens == 70


@db
def test_probe_socket_guard_in_contour_pipeline(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, runtime = seeded
    identity = _egress_identity()
    run = _service_run_for(runtime, identity)
    with socket_guard():
        with Session(runtime) as session, session.begin():
            body = _context_body(run.model_dump(mode="json"))
            step = Orchestrator(session).advance(
                identity,
                customer_id=CUSTOMER_A,
                run_id=run.id,
                request=AdvanceRequest(
                    expectedRevisionId=run.revisionId,
                    idempotencyKey="sock-s0",
                    artifact=AdvanceArtifact.model_validate(
                        {"stage": "S0", "artifactType": "RUN_CONTEXT", "body": dict(body)}
                    ),
                ),
            )
        for key in ("sock-s1", "sock-s2"):
            with Session(runtime) as session, session.begin():
                step = Orchestrator(session).advance(
                    identity,
                    customer_id=CUSTOMER_A,
                    run_id=run.id,
                    request=AdvanceRequest(
                        expectedRevisionId=step.run.revisionId, idempotencyKey=key
                    ),
                )
    assert step.run.currentStage == "S3"
    gates = _gate_rows(migrator, run.id)
    assert [row["gate"] for row in gates] == ["G0", "G1", "G2"]
    assert all(row["outcome"] == "PASS" for row in gates)
    with Session(runtime) as session:
        view = get_run(session, identity, customer_id=CUSTOMER_A, run_id=run.id)
    assert view.budgetSpent.maxStages == 3


@db
def test_probe_static_check_pinned_revision_g4_pass(
    seeded: tuple[Engine, Engine],
) -> None:
    _, _ = seeded
    analyst = _headers(ANALYST_A)
    with _client() as client:
        run, s4 = _to_h1(client, analyst)
        assert s4["gateResult"]["gate"] == "G4"
        assert s4["gateResult"]["outcome"] == "PASS"
        timeline = _timeline(client, analyst, run["id"])
        drafts_artifact = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "QUERY_DRAFT"
        )
        drafts = parse_query_draft_batch(drafts_artifact)
        assert len(drafts.drafts) == 2
        assert all(draft.staticCheck == "PASS" for draft in drafts.drafts)
        cards = [
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        ]
        assert len(cards) == 2


@db
def test_probe_static_check_pinned_inventory_fail_and_no_go(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    with _client() as client:
        # Rule referencing a field that exists only in the newer inventory v2:
        # the pinned v1 decides -> G4 FAIL and after one rework NO_GO.
        _set_sigma_attachment(migrator, PINNED_SIGMA_RULE)
        run = _to_s2(client, analyst)
        _insert_inventory_v2(migrator)
        s3 = _advance(client, analyst, run, key="pinned-s3")
        assert s3.status_code == 200, s3.text
        s3_body = s3.json()
        assert s3_body["gateResult"]["gate"] == "G3"
        assert s3_body["gateResult"]["outcome"] == "GO"
        run = s3_body["run"]

        first = _advance(client, analyst, run, key="pinned-s4-1")
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["gateResult"]["gate"] == "G4"
        assert first_body["gateResult"]["outcome"] == "FAIL"
        assert first_body["gateResult"]["reasonCode"] == "STATIC_CHECK_FAILED"
        assert "UNKNOWN_FIELD" in first_body["gateResult"]["details"]["failures"]
        assert first_body["gateResult"]["details"]["repairRound"] == 1
        timeline = _timeline(client, analyst, run["id"])
        failed_drafts = parse_query_draft_batch(
            next(
                artifact
                for artifact in timeline["artifacts"]
                if artifact["artifactType"] == "QUERY_DRAFT"
            )
        )
        assert failed_drafts.drafts[0].staticCheck == "FAIL"
        assert "NewField" in failed_drafts.drafts[0].query
        assert not [
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        ]

        second = _advance(client, analyst, first_body["run"], key="pinned-s4-2")
        assert second.status_code == 200, second.text
        second_body = second.json()
        assert second_body["gateResult"]["gate"] == "G4"
        assert second_body["gateResult"]["outcome"] == "FAIL"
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


@db
def test_probe_outcome_untriaged_hit_is_undetermined_and_escalates(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        recorded = _outcome_http(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            hits=[{"queryId": "story-1"}],
        )
        outcome = recorded["outcome"]
        assert outcome["hits"][0]["disposition"] == "UNDETERMINED"
        assert outcome["validation"]["untriagedHits"] == 1
        assert outcome["validation"]["reasonCodes"] == ["UNTRIAGED_HIT"]
        assert outcome["verdict"] == "INCONCLUSIVE"
        assert outcome["escalate"] is True
        assert outcome["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"
        assert recorded["gateResult"]["gate"] == "G5"
        assert recorded["gateResult"]["outcome"] == "ESCALATE"
        assert recorded["gateResult"]["reasonCode"] == "UNTRIAGED_HIT"
        assert (recorded["run"]["status"], recorded["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H2",
        )


@db
def test_probe_outcome_tp_escalates_and_s7_puts_escalation_first(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        recorded = _outcome_http(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            hits=[
                {"queryId": "story-1", "disposition": "TP"},
                {"queryId": "story-2", "disposition": "BENIGN"},
            ],
            typed_outcomes=["HUNT_OPPORTUNITY"],
        )
        outcome = recorded["outcome"]
        assert outcome["verdict"] == "SUPPORTED"
        assert outcome["escalate"] is True
        assert outcome["validation"]["reasonCodes"] == ["TRUE_POSITIVE"]
        assert outcome["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"
        assert recorded["gateResult"]["outcome"] == "ESCALATE"
        assert recorded["gateResult"]["reasonCode"] == "TRUE_POSITIVE"
        h2 = _h2(client, reviewer, recorded["run"]["id"], recorded["artifact"], "ACCEPT")
        assert h2.status_code == 200, h2.text
        s7 = _advance(client, analyst, h2.json()["run"], key="tp-s7")
        assert s7.status_code == 200, s7.text
        body = s7.json()["artifact"]["body"]
        assert body["escalation"] is True
        assert body["sections"][0]["heading"] == ESCALATION_HEADING
        assert body["sections"][0]["body"].startswith("ESCALATION:")
        assert body["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"
        g5_outcomes = [
            row["outcome"]
            for row in _gate_rows(migrator, recorded["run"]["id"])
            if row["gate"] == "G5"
        ]
        assert g5_outcomes == ["ESCALATE"]


@db
def test_probe_outcome_explicit_undetermined_escalates(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        recorded = _outcome_http(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            hits=[{"queryId": "story-2", "disposition": "UNDETERMINED"}],
            typed_outcomes=["DETECTION_OPPORTUNITY"],
        )
        outcome = recorded["outcome"]
        assert outcome["verdict"] == "INCONCLUSIVE"
        assert outcome["escalate"] is True
        assert outcome["validation"]["reasonCodes"] == ["UNDETERMINED_HIT"]
        assert outcome["typedOutcomes"][0] == "SUSPICIOUS_SECURITY_EVENT"
        assert recorded["gateResult"]["outcome"] == "ESCALATE"


@db
def test_probe_outcome_safe_cell_is_refuted(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        recorded = _outcome_http(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            hits=[
                {"queryId": "story-1", "disposition": "FP"},
                {"queryId": "story-2", "disposition": "BENIGN"},
            ],
            typed_outcomes=["DETECTION_OPPORTUNITY"],
        )
        outcome = recorded["outcome"]
        assert outcome["verdict"] == "REFUTED"
        assert outcome["escalate"] is False
        assert outcome["validation"]["reasonCodes"] == ["COVERAGE_CONFIRMED"]
        assert "SUSPICIOUS_SECURITY_EVENT" not in outcome["typedOutcomes"]
        assert recorded["gateResult"]["outcome"] == "PASS"
        assert recorded["gateResult"]["reasonCode"] == "COVERAGE_CONFIRMED"


@db
def test_probe_outcome_no_coverage_is_not_refuted(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        recorded = _outcome_http(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            hits=[{"queryId": "story-1", "disposition": "FP"}],
            coverage=False,
        )
        outcome = recorded["outcome"]
        assert outcome["verdict"] == "INCONCLUSIVE"
        assert outcome["escalate"] is False
        assert outcome["validation"]["reasonCodes"] == ["COVERAGE_UNCONFIRMED"]
        assert recorded["gateResult"]["outcome"] == "INCONCLUSIVE"


@db
def test_probe_outcome_incomplete_stories_is_not_refuted(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        recorded = _outcome_http(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            hits=[{"queryId": "story-1", "disposition": "FP"}],
            story_ids=["story-1"],
        )
        outcome = recorded["outcome"]
        assert outcome["verdict"] == "INCONCLUSIVE"
        assert outcome["escalate"] is False
        assert outcome["validation"]["reasonCodes"] == ["INCOMPLETE_STORIES"]
        assert outcome["validation"]["allStoriesExecuted"] is False
        assert recorded["gateResult"]["outcome"] == "INCONCLUSIVE"


@db
def test_probe_outcome_shortened_window_is_not_refuted(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        run, card, plan, _ = _accept_all_cards(
            client, migrator, analyst=analyst, reviewer=reviewer
        )
        planned = plan["body"]["window"]
        start = datetime.fromisoformat(str(planned["start"]))
        end = datetime.fromisoformat(str(planned["end"]))
        response = _post_outcome(
            client,
            analyst,
            run["id"],
            _outcome_payload(
                card,
                plan,
                hits=[{"queryId": "story-1", "disposition": "FP"}],
                start=start.isoformat(),
                end=(start + (end - start) / 2).isoformat(),
            ),
        )
        assert response.status_code == 200, response.text
        recorded = response.json()
        outcome = recorded["outcome"]
        assert outcome["verdict"] == "INCONCLUSIVE"
        assert outcome["escalate"] is False
        assert outcome["validation"]["reasonCodes"] == ["WINDOW_SHORTENED"]
        assert outcome["validation"]["plannedWindowCovered"] is False
        assert recorded["gateResult"]["outcome"] == "INCONCLUSIVE"


@db
def test_probe_memory_only_after_h3_and_hunt_report_zero_deliveries(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        run, report, candidates, _ = _to_h3(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            outcome_kwargs={
                "hits": [{"queryId": "story-1", "disposition": "FP"}],
                "typed_outcomes": ["DETECTION_OPPORTUNITY"],
            },
        )
        # Before H3: no product, no memory, no deliveries, no exports.
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0
        body = report["body"]
        assert body["status"] == "DRAFT"
        assert body["verdict"] == "REFUTED"
        assert body["escalation"] is False
        assert body["disclaimer"] == REPORT_DISCLAIMER
        assert all(section["artifactRefs"] for section in body["sections"])
        assert candidates["body"]["candidates"]
        assert all(
            item["retentionDays"] == 1826 for item in candidates["body"]["candidates"]
        )
        assert report["createdBy"] == str(ANALYST_A)

        # H3 without a manual promoted revision defers memory and publishes
        # exactly one DRAFT HUNT_REPORT with zero deliveries.
        accepted = _h3(client, reviewer, run["id"], report, "ACCEPT", note=" ok ")
        assert accepted.status_code == 200, accepted.text
        decision = accepted.json()
        assert decision["decision"] == "ACCEPT"
        assert decision["memoryDeferred"] is True
        assert decision["memoryRecordIds"] == []
        assert decision["gateResult"]["reasonCode"] == "MEMORY_CANDIDATE_DEFERRED"
        assert decision["productId"] is not None
        assert decision["productRevisionId"] is not None
        assert (decision["run"]["status"], decision["run"]["currentStage"]) == (
            "COMPLETED",
            "DONE",
        )
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0
        products = _product_rows(migrator, CUSTOMER_A)
        assert len(products) == 1
        product = products[0]
        assert str(product["id"]) == decision["productId"]
        assert product["product_type"] == "HUNT_REPORT"
        assert product["hypothesis_id"] is None
        assert product["harness_run_id"] == uuid.UUID(str(run["id"]))
        assert product["revision_no"] == 1
        assert "DRAFT" in product["body"]
        assert product["source_refs"]
        assert str(product["created_by"]) == str(REVIEWER_A)

        # Legacy /products stays healthy for a HUNT_REPORT row: list 200,
        # by-id 404, exports/deliveries empty. H-05/OQ-05: H3 ACCEPT is the
        # export gate for HUNT_REPORT and two-person export still holds, so
        # the revision author (the H3 reviewer) is refused 403 FORBIDDEN
        # before any artifact is created.
        product_id = decision["productId"]
        legacy_list = client.get("/api/analyst/v1/products", headers=analyst)
        assert legacy_list.status_code == 200, legacy_list.text
        assert legacy_list.json() == []
        assert all(str(item.get("id")) != str(product_id) for item in legacy_list.json())
        legacy_get = client.get(f"/api/analyst/v1/products/{product_id}", headers=analyst)
        assert legacy_get.status_code == 404, legacy_get.text
        legacy_exports = client.get(
            f"/api/analyst/v1/products/{product_id}/exports", headers=analyst
        )
        assert legacy_exports.status_code == 200, legacy_exports.text
        assert legacy_exports.json() == []
        legacy_deliveries = client.get(
            f"/api/analyst/v1/products/{product_id}/deliveries", headers=analyst
        )
        assert legacy_deliveries.status_code == 200, legacy_deliveries.text
        assert legacy_deliveries.json() == []
        product_revision_id = decision["productRevisionId"]
        author_export = client.post(
            f"/api/analyst/v1/products/{product_id}/exports",
            headers=reviewer,
            json={
                "revision_id": product_revision_id,
                "expected_revision_id": product_revision_id,
                "format": "md",
            },
        )
        assert author_export.status_code == 403, author_export.text
        assert author_export.json()["code"] == "FORBIDDEN"
        refused_delivery = client.post(
            f"/api/analyst/v1/products/{product_id}/deliveries",
            headers=_headers(SELF_A),
            json={
                "revision_id": product_revision_id,
                "export_id": str(uuid.uuid4()),
                "actor_id": str(SELF_A),
                "expected_revision_id": product_revision_id,
            },
        )
        assert refused_delivery.status_code == 404, refused_delivery.text
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0


@db
def test_probe_h3_accept_with_promoted_revision_writes_memory(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    _seed_promoted_a(migrator)
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        run, report, _candidates, _ = _to_h3(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            outcome_kwargs={
                "hits": [{"queryId": "story-1", "disposition": "FP"}],
                "typed_outcomes": ["DETECTION_OPPORTUNITY"],
            },
        )
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _product_rows(migrator, CUSTOMER_A) == []
        accepted = _h3(
            client,
            reviewer,
            run["id"],
            report,
            "ACCEPT",
            memory_revision_id=_PROMOTED["revision"],
            edited="  Manually edited statement for memory  ",
        )
        assert accepted.status_code == 200, accepted.text
        decision = accepted.json()
        assert decision["decision"] == "ACCEPT"
        assert decision["memoryDeferred"] is False
        assert decision["gateResult"]["reasonCode"] == "HUNT_PUBLISHED"
        assert len(decision["memoryRecordIds"]) == 2
        memory = _memory_rows(migrator, CUSTOMER_A)
        assert len(memory) == 2
        assert {row["epistemic_class"] for row in memory} == {"OBSERVATION", "DECISION"}
        for row in memory:
            assert row["entity_type"] == "HYPOTHESIS"
            assert row["entity_id"] == _PROMOTED["hypothesis"]
            assert row["revision_id"] == _PROMOTED["revision"]
            assert row["status"] == "ACCEPTED"
            assert row["scope_key"] == f"harness:{run['id']}"
            assert (row["retention_until"] - row["occurred_at"]).days == 1826
        products = _product_rows(migrator, CUSTOMER_A)
        assert len(products) == 1
        assert products[0]["product_type"] == "HUNT_REPORT"
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0
        feedback = _feedback_rows(migrator, CUSTOMER_A)
        assert feedback
        assert all(row["reviewer_id"] == REVIEWER_A for row in feedback)


@db
def test_probe_h3_reject_writes_nothing(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    _seed_promoted_a(migrator)
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        run, report, _candidates, _ = _to_h3(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            outcome_kwargs={
                "hits": [{"queryId": "story-1", "disposition": "FP"}],
                "typed_outcomes": ["DETECTION_OPPORTUNITY"],
            },
        )
        rejected = _h3(client, reviewer, run["id"], report, "REJECT")
        assert rejected.status_code == 200, rejected.text
        rejected_json = rejected.json()
        assert rejected_json["decision"] == "REJECT"
        assert rejected_json["productId"] is None
        assert rejected_json["productRevisionId"] is None
        assert rejected_json["memoryRecordIds"] == []
        assert rejected_json["gateResult"]["reasonCode"] == "HUMAN_REJECTED"
        assert _memory_rows(migrator, CUSTOMER_A) == []
        assert _product_rows(migrator, CUSTOMER_A) == []
        assert _deliveries(migrator, CUSTOMER_A) == 0
        assert _exports(migrator, CUSTOMER_A) == 0
        timeline = _timeline(client, analyst, run["id"])
        statuses = {artifact["id"]: artifact["status"] for artifact in timeline["artifacts"]}
        assert statuses[report["id"]] == "REJECTED"


@db
def test_probe_downgrade_guards_0046_0045_0044(
    seeded: tuple[Engine, Engine],
) -> None:
    migrator, _ = seeded
    analyst = _headers(ANALYST_A)
    reviewer = _headers(REVIEWER_A)
    with _client() as client:
        run, report, _candidates, _ = _to_h3(
            client,
            migrator,
            analyst=analyst,
            reviewer=reviewer,
            outcome_kwargs={
                "hits": [{"queryId": "story-1", "disposition": "FP"}],
                "typed_outcomes": ["DETECTION_OPPORTUNITY"],
            },
        )
        accepted = _h3(client, reviewer, run["id"], report, "ACCEPT")
        assert accepted.status_code == 200, accepted.text
        assert _product_rows(migrator, CUSTOMER_A)
    assert _version(migrator) == HEAD_REVISION
    try:
        refused_46 = _alembic("downgrade", "0045")
        output_46 = refused_46.stdout + refused_46.stderr
        assert refused_46.returncode != 0, output_46
        assert "0046 downgrade removes HUNT_REPORT products" in output_46
        assert _version(migrator) == HEAD_REVISION

        waived_46 = _alembic(
            "downgrade", "0045", pgoptions="-c app.allow_m11_report_drop=true"
        )
        assert waived_46.returncode == 0, waived_46.stdout + waived_46.stderr
        assert _version(migrator) == REV_0045
        with migrator.connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = 'products' AND table_name = 'products' "
                        "AND column_name = 'product_type'"
                    )
                ).scalar_one()
                == 0
            )
            assert (
                connection.execute(
                    text("SELECT count(*) FROM products.products WHERE customer_id = :c"),
                    {"c": CUSTOMER_A},
                ).scalar_one()
                == 0
            )

        refused_45 = _alembic("downgrade", "0044")
        output_45 = refused_45.stdout + refused_45.stderr
        assert refused_45.returncode != 0, output_45
        assert "0045 downgrade drops the M11 harness objects" in output_45
        assert _version(migrator) == REV_0045

        waived_45 = _alembic("downgrade", "0044", pgoptions="-c app.allow_m11_drop=true")
        assert waived_45.returncode == 0, waived_45.stdout + waived_45.stderr
        assert _version(migrator) == REV_0044
        with migrator.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regclass('harness.runs')")
                ).scalar_one()
                is None
            )

        refused_44 = _alembic("downgrade", "0043")
        output_44 = refused_44.stdout + refused_44.stderr
        assert refused_44.returncode != 0, output_44
        assert "0044 downgrade drops the M10 hunt hypotheses objects" in output_44
        assert _version(migrator) == REV_0044

        waived_44 = _alembic("downgrade", "0043", pgoptions="-c app.allow_m10_drop=true")
        assert waived_44.returncode == 0, waived_44.stdout + waived_44.stderr
        assert _version(migrator) == REV_0043
        with migrator.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regclass('hunting.hunt_hypotheses')")
                ).scalar_one()
                is None
            )

        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        assert _version(migrator) == HEAD_REVISION
        with migrator.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT to_regclass('harness.runs')")
                ).scalar_one()
                is not None
            )
            assert (
                connection.execute(
                    text("SELECT to_regclass('products.products')")
                ).scalar_one()
                is not None
            )
    finally:
        if _version(migrator) != "0050":
            restored = _alembic("upgrade", "head")
            assert restored.returncode == 0, restored.stdout + restored.stderr
