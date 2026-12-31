"""V2-01: an imported report passes Run S0 -> S4 -> H1 -> S6(G5) -> H2 -> S7 -> H3.

Vertical integration over HTTP: V1-01 report import, V1-02 single-report
relevance recompute, Admiralty (OQ-12), the M11 harness through every gate and
the H3 DRAFT ``HUNT_REPORT`` product read back through ``GET /deliverables``.
All data is synthetic. The test makes no outbound network connections (guarded
by tests.m8_llm_spy.socket_guard), does not call a cloud model and cleans up
its own rows, including cross-tenant matches for its report, so it can be
re-run safely.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.main import create_app
from app.modules.harness.contracts import RunContext
from app.modules.harness.gates import (
    parse_card_view,
    parse_hunt_plan,
    parse_hypothesis_batch,
    parse_intel_brief,
    parse_query_draft_batch,
)
from app.modules.hunting.evidence_verifier import verify_quote
from app.modules.identity.scope import apply_identity_scope
from app.modules.intel.admiralty import accepted_report_admiralty
from app.modules.relevance.service import recompute_all
from tests.conftest import build_settings
from tests.m8_llm_spy import socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0049"
BASE = "/api/analyst/v1"
FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "fixtures"
    / "reports"
    / "v2_canonical_import_report.json"
)

CUSTOMER_ID = uuid.UUID("00000000-0000-4000-8000-0000000c2001")
ANALYST_ID = uuid.UUID("00000000-0000-4000-8000-0000000c2011")
REVIEWER_ID = uuid.UUID("00000000-0000-4000-8000-0000000c2012")
PROFILE_ID = uuid.UUID("00000000-0000-4000-8000-0000000c2021")
INVENTORY_ID = uuid.UUID("00000000-0000-4000-8000-0000000c2022")
ANALYST_EMAIL = "v201-analyst@test.local"
REVIEWER_EMAIL = "v201-reviewer@test.local"

BUDGET = {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 60, "maxStages": 20}
PROFILE_CONTENT = {
    "sector": "finance",
    "geo": ["Singapore"],
    "platforms": ["windows_sysmon"],
    "technologies": ["windows_sysmon"],
}
INVENTORY_CONTENT: dict[str, Any] = {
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
            "name": "windows_sysmon",
            "scope": "customer",
            "source": "windows_sysmon",
            "status_code": "verified",
        }
    ],
    "fields": [
        {
            "name": name,
            "scope": "customer",
            "source": "windows_sysmon",
            "status_code": "verified",
            "gap_reason": None,
            "last_validated_at": "2026-12-01T00:00:00+00:00",
        }
        for name in ("CommandLine", "Image", "ParentImage")
    ],
    "retentionDays": 90,
}

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

_GUARDED_TABLES = (
    "products.feedback_triage",
    "products.feedback_tasks",
    "products.export_artifacts",
    "products.deliveries",
    "products.product_revisions",
    "products.products",
    "memory.relationships",
    "memory.records",
    "hunting.hunt_hypotheses",
    "hunting.hunt_hypothesis_evidence",
    "hunting.hunt_hypothesis_feedback",
    "harness.runs",
    "harness.artifacts",
    "harness.run_events",
    "harness.gate_results",
    "intel.feed_item_ratings",
    "intel.feed_report_link_events",
    "intel.feed_items",
    "intel.feed_sources",
    "intel.mcp_egress_audit",
    "intel.mcp_sources",
    "relevance.match_reasons",
    "relevance.match_revisions",
    "relevance.matches",
    "intelligence.source_refs",
    "intelligence.report_revisions",
    "intelligence.reports",
    "governance.audit_events",
    "customers.revision_approvals",
    "customers.field_catalog_entries",
    "customers.profile_revisions",
    "customers.inventory_revisions",
)


def _digest(content: Mapping[str, Any]) -> str:
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


PROFILE_DIGEST = _digest(PROFILE_CONTENT)
INVENTORY_DIGEST = _digest(INVENTORY_CONTENT)


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _alembic_upgrade() -> None:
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


def _cleanup(engine: Engine) -> None:
    params = {"c": CUSTOMER_ID, "a": ANALYST_ID, "r": REVIEWER_ID}
    with engine.begin() as connection:
        for table in _GUARDED_TABLES:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        for table in (
            "products.feedback_triage",
            "products.feedback_tasks",
            "products.export_artifacts",
            "products.deliveries",
            "products.product_revisions",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = :c"), params
            )
        connection.execute(
            text("UPDATE products.products SET current_revision_id = NULL "
                 "WHERE customer_id = :c"),
            params,
        )
        connection.execute(
            text("DELETE FROM products.products WHERE customer_id = :c"), params
        )
        connection.execute(
            text("DELETE FROM memory.relationships WHERE customer_id = :c"), params
        )
        connection.execute(
            text("DELETE FROM memory.records WHERE customer_id = :c"), params
        )
        connection.execute(
            text(
                "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                "WHERE customer_id = :c"
            ),
            params,
        )
        for table in (
            "hunting.hunt_hypothesis_feedback",
            "hunting.hunt_hypothesis_evidence",
            "hunting.hunt_hypotheses",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = :c"), params
            )
        for table in (
            "harness.gate_results",
            "harness.run_events",
            "harness.artifacts",
            "harness.runs",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = :c"), params
            )
        for table in (
            "intel.feed_item_ratings",
            "intel.feed_report_link_events",
            "intel.feed_items",
            "intel.feed_sources",
            "intel.mcp_egress_audit",
            "intel.mcp_sources",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = :c"), params
            )
        # recompute_all(report_id=...) evaluates this report for every
        # organization, so seeded databases hold Match/MatchRevision rows for
        # other tenants too; remove all of them by report before the reports.
        for statement in (
            "DELETE FROM relevance.match_reasons WHERE match_revision_id IN "
            "(SELECT mr.id FROM relevance.match_revisions mr "
            "JOIN intelligence.reports r ON r.id = mr.report_id "
            "WHERE r.source_key LIKE 'feed:v201-%')",
            "UPDATE relevance.matches SET current_revision_id = NULL, "
            "effective_revision_id = NULL WHERE report_id IN "
            "(SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:v201-%')",
            "DELETE FROM relevance.match_revisions WHERE report_id IN "
            "(SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:v201-%')",
            "DELETE FROM relevance.matches WHERE report_id IN "
            "(SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:v201-%')",
        ):
            connection.execute(text(statement))
        connection.execute(
            text(
                "DELETE FROM relevance.match_reasons WHERE match_revision_id IN "
                "(SELECT id FROM relevance.match_revisions WHERE customer_id = :c)"
            ),
            params,
        )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = NULL, "
                "effective_revision_id = NULL WHERE customer_id = :c"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM relevance.match_revisions WHERE customer_id = :c"),
            params,
        )
        connection.execute(
            text("DELETE FROM relevance.matches WHERE customer_id = :c"), params
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.source_refs WHERE report_revision_id IN "
                "(SELECT rr.id FROM intelligence.report_revisions rr "
                "JOIN intelligence.reports r ON r.id = rr.report_id "
                "WHERE r.source_key LIKE 'feed:v201-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN "
                "(SELECT id FROM intelligence.reports "
                "WHERE source_key LIKE 'feed:v201-%')"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.reports WHERE source_key LIKE 'feed:v201-%'"
            )
        )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id = :c "
                "OR attempted_customer_id = :c OR actor_id IN (:a, :r)"
            ),
            params,
        )
        for table in (
            "customers.revision_approvals",
            "customers.field_catalog_entries",
            "customers.profile_revisions",
            "customers.inventory_revisions",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = :c"), params
            )
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE customer_id = :c "
                "OR user_id IN (:a, :r)"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id IN (:a, :r)"), params
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id IN (:a, :r)"), params
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :c"), params
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        for table in reversed(_GUARDED_TABLES):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:c, 'V2-01 synthetic finance tenant', 'finance', "
                "ARRAY['Singapore'], ARRAY['windows_sysmon'], 'qradar')"
            ),
            {"c": CUSTOMER_ID},
        )
        for user_id, email, role in (
            (ANALYST_ID, ANALYST_EMAIL, "ANALYST"),
            (REVIEWER_ID, REVIEWER_EMAIL, "REVIEWER"),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name, is_synthetic) "
                    "VALUES (:id, :email, :name, true)"
                ),
                {"id": user_id, "email": email, "name": email},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, :role)"
                ),
                {"id": user_id, "role": role},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) "
                    "VALUES (:id, :customer, 'write')"
                ),
                {"id": user_id, "customer": CUSTOMER_ID},
            )
        connection.execute(
            text(
                "INSERT INTO customers.profile_revisions "
                "(id, customer_id, revision_no, content, content_digest) "
                "VALUES (:id, :c, 1, CAST(:content AS jsonb), :digest)"
            ),
            {
                "id": PROFILE_ID,
                "c": CUSTOMER_ID,
                "content": json.dumps(PROFILE_CONTENT),
                "digest": PROFILE_DIGEST,
            },
        )
        connection.execute(
            text(
                "INSERT INTO customers.inventory_revisions "
                "(id, customer_id, revision_no, content, content_digest, "
                "schema_marker, created_by) "
                "VALUES (:id, :c, 1, CAST(:content AS jsonb), :digest, "
                "'v201-v1', :by)"
            ),
            {
                "id": INVENTORY_ID,
                "c": CUSTOMER_ID,
                "content": json.dumps(INVENTORY_CONTENT),
                "digest": INVENTORY_DIGEST,
                "by": ANALYST_ID,
            },
        )
        for entity_type, revision_id, digest in (
            ("profile", PROFILE_ID, PROFILE_DIGEST),
            ("inventory", INVENTORY_ID, INVENTORY_DIGEST),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.revision_approvals ("
                    "id, customer_id, entity_type, revision_id, revision_no, "
                    "content_digest, decision, approver_id, rationale, correlation_id"
                    ") VALUES (:id, :c, :kind, :rev, 1, :digest, 'APPROVED', "
                    ":approver, 'V2-01 synthetic approval', :corr)"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": CUSTOMER_ID,
                    "kind": entity_type,
                    "rev": revision_id,
                    "digest": digest,
                    "approver": REVIEWER_ID,
                    "corr": f"v201-seed-{entity_type}",
                },
            )
        for field_name in ("CommandLine", "Image", "ParentImage"):
            connection.execute(
                text(
                    "INSERT INTO customers.field_catalog_entries "
                    "(id, customer_id, inventory_revision_id, name, scope, source, "
                    "status_code) VALUES "
                    "(:id, :c, :rev, :name, 'customers', 'windows_sysmon', 'verified')"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": CUSTOMER_ID,
                    "rev": INVENTORY_ID,
                    "name": field_name,
                },
            )


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(_hostaddr_url(MIGRATOR_URL))
    if _version(migrator) != HEAD_REVISION:
        _alembic_upgrade()
    assert _version(migrator) == HEAD_REVISION
    yield migrator
    migrator.dispose()


@pytest.fixture
def seeded(migrator_engine: Engine) -> Iterator[Engine]:
    _cleanup(migrator_engine)
    _seed(migrator_engine)
    try:
        yield migrator_engine
    finally:
        _cleanup(migrator_engine)


def _hostaddr_url(url: str) -> str:
    """Resolve the DB host once and pin hostaddr, keeping ``host`` for pgpass.

    New denial-audit connections use a null pool, so psycopg would call Python
    DNS from inside the socket guard without this pre-resolved address.
    """
    parsed = make_url(url)
    host = parsed.host
    if not host or host.startswith("/") or "hostaddr" in parsed.query:
        return parsed.render_as_string(hide_password=False)
    if host == "localhost":
        hostaddr = "127.0.0.1"
    else:
        infos = socket.getaddrinfo(host, parsed.port or 5432, type=socket.SOCK_STREAM)
        addresses = [str(info[4][0]) for info in infos]
        hostaddr = next((addr for addr in addresses if ":" not in addr), addresses[0])
    parsed = parsed.update_query_dict({"hostaddr": hostaddr})
    return parsed.render_as_string(hide_password=False)


def _client() -> TestClient:
    assert RUNTIME_URL
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=_hostaddr_url(RUNTIME_URL),
        )
    )
    return TestClient(app)


def _customer_path(path: str) -> str:
    return f"{BASE}/customers/{CUSTOMER_ID}{path}"


def _runs_url() -> str:
    return _customer_path("/harness/runs")


def _advance(
    client: TestClient,
    headers: Mapping[str, str],
    run: Mapping[str, Any],
    *,
    key: str,
    body: Mapping[str, Any] | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "expectedRevisionId": str(run["revisionId"]),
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
        f"{_runs_url()}/{run['id']}/advance", headers=dict(headers), json=payload
    )


def _timeline(
    client: TestClient, headers: Mapping[str, str], run_id: str
) -> dict[str, Any]:
    response = client.get(f"{_runs_url()}/{run_id}/timeline", headers=dict(headers))
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def _h1_decision(
    client: TestClient,
    headers: Mapping[str, str],
    run_id: str,
    artifact: Mapping[str, Any],
    *,
    hypothesis_id: str,
    expected_revision_id: str,
    decision: str,
) -> Any:
    return client.post(
        f"{_runs_url()}/{run_id}/h1/decisions",
        headers=dict(headers),
        json={
            "artifactId": str(artifact["id"]),
            "expectedArtifactDigest": str(artifact["digest"]),
            "hypothesisId": hypothesis_id,
            "expectedRevisionId": expected_revision_id,
            "decision": decision,
        },
    )


@db
def test_imported_report_runs_s0_to_h3_with_draft_report_and_deferred_memory(
    seeded: Engine,
) -> None:
    migrator = seeded
    fixture: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert "externalId" not in fixture
    assert "report" in fixture and "publishedAt" in fixture and "tlp" in fixture
    report_summary = fixture["report"]["summary"]
    request_body = {**fixture, "externalId": f"v201-{uuid.uuid4().hex[:12]}"}
    analyst = {"X-Dev-User": ANALYST_EMAIL}
    reviewer = {"X-Dev-User": REVIEWER_EMAIL}

    # The ASGI TestClient portal owns an in-process event-loop socket pair on
    # Windows; it is created before the guard. Below it, socket_guard patches
    # socket.socket.connect, socket.create_connection and socket.getaddrinfo
    # (Python-level outbound connect/DNS), not socket creation or UDP sendto.
    with _client() as client, socket_guard():
        source_response = client.post(
            _customer_path("/feed-sources"),
            headers=analyst,
            json={
                "url": "https://intel.example.invalid/mcp",
                "authMode": "token_header",
                "authSecretRef": "vault://test/v2",
                "toolAllowlist": ["search_threats"],
                "syncSchedule": "*/15 * * * *",
                "enabled": False,
                "sourceReliability": "B",
            },
        )
        assert source_response.status_code == 201, source_response.text
        source = source_response.json()
        assert source["enabled"] is False
        assert source["toolAllowlist"] == ["search_threats"]
        assert source["authSecretRef"] == "vault://test/v2"
        source_id = source["id"]

        imported_response = client.post(
            _customer_path(f"/feed-sources/{source_id}/imports"),
            headers=analyst,
            json=request_body,
        )
        assert imported_response.status_code == 201, imported_response.text
        imported = imported_response.json()
        assert imported["status"] == "LINKED"
        assert imported["created"] is True
        assert imported["revisionNo"] == 1
        report_id = uuid.UUID(imported["reportId"])
        report_revision_id = uuid.UUID(imported["reportRevisionId"])
        report_digest = str(imported["contentDigest"])
        feed_item_id = str(imported["feedItemId"])

        with Session(migrator) as session, session.begin():
            organization_count = int(
                session.scalar(text("SELECT count(*) FROM customers.organizations")) or 0
            )
            new_revisions = recompute_all(session, report_id=report_id)
        # recompute evaluates the report for every organization: one revision
        # per organization on an empty database or on a seeded CI database.
        assert organization_count >= 1
        assert new_revisions == organization_count
        with migrator.connect() as connection:
            latest_outcomes = dict(
                connection.execute(
                    text(
                        "SELECT DISTINCT ON (customer_id) customer_id::text, outcome "
                        "FROM relevance.match_revisions WHERE report_id = :report "
                        "ORDER BY customer_id, revision_no DESC"
                    ),
                    {"report": report_id},
                ).all()
            )
        assert len(latest_outcomes) == organization_count
        assert latest_outcomes.pop(str(CUSTOMER_ID)) == "MATCH"
        assert "MATCH" not in latest_outcomes.values()

        intelligence_response = client.get(
            f"{BASE}/intelligence",
            params={"customer_id": str(CUSTOMER_ID)},
            headers=analyst,
        )
        assert intelligence_response.status_code == 200, intelligence_response.text
        intelligence = intelligence_response.json()
        matched = next(
            (row for row in intelligence if row["report_id"] == str(report_id)), None
        )
        assert matched is not None
        assert matched["customer_id"] == str(CUSTOMER_ID)
        assert matched["outcome"] == "MATCH"
        assert matched["title"] == fixture["report"]["title"]

        # OQ-12: Admiralty proposals and human ACCEPT run before G1/G2 so an
        # ACCEPTED rating is in force while both gates pass.
        proposals_response = client.post(
            _customer_path("/feed-proposals"),
            headers=analyst,
            json={"itemId": feed_item_id},
        )
        assert proposals_response.status_code == 201, proposals_response.text
        proposals = proposals_response.json()
        assert len(proposals) == 2
        assert {row["proposedBy"] for row in proposals} == {"rule", "ai"}
        rule = next(row for row in proposals if row["proposedBy"] == "rule")
        with migrator.connect() as connection:
            proposal_counts = dict(
                connection.execute(
                    text(
                        "SELECT record_kind, count(*) FROM intel.feed_item_ratings "
                        "WHERE item_id = :item GROUP BY record_kind"
                    ),
                    {"item": uuid.UUID(feed_item_id)},
                ).all()
            )
        assert proposal_counts == {"PROPOSAL": 2}

        rating_payload = {
            "proposalId": rule["id"],
            "expectedRevisionId": rule["revisionId"],
            "decision": "ACCEPT",
            "reviewerId": str(REVIEWER_ID),
            "rationale": "Synthetic V2-01 reviewer acceptance of the rule proposal",
        }
        rating_url = _customer_path(f"/feed-proposals/{rule['id']}/decisions")
        denied_rating = client.post(rating_url, headers=analyst, json=rating_payload)
        assert denied_rating.status_code == 403, denied_rating.text
        accepted_rating = client.post(rating_url, headers=reviewer, json=rating_payload)
        assert accepted_rating.status_code == 201, accepted_rating.text
        rating = accepted_rating.json()
        assert rating["decision"] == "ACCEPTED"
        assert rating["proposedBy"] == "rule"
        assert rating["decidedBy"] == str(REVIEWER_ID)

        reviewer_identity = Identity(
            user_id=REVIEWER_ID,
            email=REVIEWER_EMAIL,
            display_name=REVIEWER_EMAIL,
            roles=("REVIEWER",),
            customer_ids=(CUSTOMER_ID,),
        )
        with Session(migrator) as session, session.begin():
            apply_identity_scope(session, reviewer_identity)
            accepted_codes = accepted_report_admiralty(
                session,
                reviewer_identity,
                customer_id=CUSTOMER_ID,
                report_id=report_id,
            )
        assert rating["sourceReliability"] == "B"
        assert rating["credibility"] == 5
        assert accepted_codes == ("B", "5")
        assert accepted_codes == (rating["sourceReliability"], str(rating["credibility"]))

        draft_response = client.get(
            _customer_path("/harness/report-run-context"),
            params={"report_id": str(report_id)},
            headers=analyst,
        )
        assert draft_response.status_code == 200, draft_response.text
        draft = draft_response.json()
        assert draft["reportId"] == str(report_id)
        assert draft["reportRevisionId"] == str(report_revision_id)
        assert draft["reportDigest"] == report_digest
        assert draft["relevance"]["outcome"] == "MATCH"

        trigger_ref = {
            "reportId": str(report_id),
            "reportRevisionId": str(report_revision_id),
            "reportDigest": report_digest,
        }
        created_run_response = client.post(
            _runs_url(),
            headers=analyst,
            json={
                "triggerKind": "REPORT_REVISION",
                "triggerRef": trigger_ref,
                "budgetLimits": BUDGET,
            },
        )
        assert created_run_response.status_code == 201, created_run_response.text
        run = created_run_response.json()
        run_id = str(run["id"])
        assert run["status"] == "RUNNING"
        assert run["currentStage"] == "S0"
        assert run["budgetLimits"] == BUDGET

        context_body = {
            **draft,
            "schemaVersion": 1,
            "customerId": str(CUSTOMER_ID),
            "runId": run_id,
            "budget": dict(run["budgetLimits"]),
        }
        RunContext.model_validate(context_body)
        s0_response = _advance(client, analyst, run, key="v201-s0", body=context_body)
        assert s0_response.status_code == 200, s0_response.text
        s0 = s0_response.json()
        assert s0["gateResult"]["gate"] == "G0"
        assert s0["gateResult"]["outcome"] == "PASS"
        assert s0["gateResult"]["reasonCode"] == "RELEVANCE_MATCH"
        assert (s0["run"]["status"], s0["run"]["currentStage"]) == ("RUNNING", "S1")
        assert s0["artifact"]["artifactType"] == "RUN_CONTEXT"
        run = s0["run"]

        s1_response = _advance(client, analyst, run, key="v201-s1")
        assert s1_response.status_code == 200, s1_response.text
        s1 = s1_response.json()
        assert s1["gateResult"]["gate"] == "G1"
        assert s1["gateResult"]["outcome"] == "PASS"
        assert s1["gateResult"]["reasonCode"] == "INTEL_QUALITY_OK"
        assert (s1["run"]["status"], s1["run"]["currentStage"]) == ("RUNNING", "S2")
        brief_artifact = s1["artifact"]
        assert brief_artifact["artifactType"] == "INTEL_BRIEF"
        brief = parse_intel_brief(brief_artifact)
        assert len(brief.judgments) >= 2
        for judgment in brief.judgments:
            assert judgment.quotes
            for quote in judgment.quotes:
                assert verify_quote(report_summary, quote) is True
        assert brief.admiraltyProposal.sourceReliability == "B"
        assert brief.admiraltyProposal.informationCredibility == "5"
        run = s1["run"]

        s2_response = _advance(client, analyst, run, key="v201-s2")
        assert s2_response.status_code == 200, s2_response.text
        s2 = s2_response.json()
        assert s2["gateResult"]["gate"] == "G2"
        assert s2["gateResult"]["outcome"] == "PASS"
        assert s2["gateResult"]["reasonCode"] == "HYPOTHESIS_QUALITY_OK"
        assert (s2["run"]["status"], s2["run"]["currentStage"]) == ("RUNNING", "S3")
        batch_artifact = s2["artifact"]
        assert batch_artifact["artifactType"] == "HYPOTHESIS_PROPOSAL"
        batch = parse_hypothesis_batch(batch_artifact)
        assert len(batch.proposals) >= 2
        for proposal in batch.proposals:
            assert proposal.logSourceType == "windows_sysmon"
            assert proposal.evidence
            assert all(verify_quote(report_summary, q.quote) for q in proposal.evidence)
        assert {p.techniqueId for p in batch.proposals} == {"T1566.001", "T1059.001"}
        run = s2["run"]

        s3_response = _advance(client, analyst, run, key="v201-s3")
        assert s3_response.status_code == 200, s3_response.text
        s3 = s3_response.json()
        assert s3["gateResult"]["gate"] == "G3"
        assert s3["gateResult"]["outcome"] == "GO"
        assert s3["gateResult"]["reasonCode"] == "FEASIBILITY_OK"
        assert (s3["run"]["status"], s3["run"]["currentStage"]) == ("RUNNING", "S4")
        run = s3["run"]

        s4_response = _advance(client, analyst, run, key="v201-s4")
        assert s4_response.status_code == 200, s4_response.text
        s4 = s4_response.json()
        assert s4["gateResult"]["gate"] == "G4"
        assert s4["gateResult"]["outcome"] == "PASS"
        assert s4["gateResult"]["reasonCode"] == "QUERY_SAFETY_OK"
        assert (s4["run"]["status"], s4["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H1",
        )
        assert s4["artifact"]["artifactType"] == "QUERY_DRAFT"
        run = s4["run"]

        timeline_h1 = _timeline(client, analyst, run_id)
        by_type: dict[str, list[dict[str, Any]]] = {}
        for artifact in timeline_h1["artifacts"]:
            by_type.setdefault(artifact["artifactType"], []).append(artifact)
        plan_artifact = by_type["HUNT_PLAN"][0]
        plan = parse_hunt_plan(plan_artifact)
        assert plan.feasibility == "GO"
        story_ids = [story.id for story in plan.stories]
        assert story_ids == ["story-1", "story-2"]
        drafts = parse_query_draft_batch(by_type["QUERY_DRAFT"][0])
        assert len(drafts.drafts) == len(story_ids)
        assert all(draft.staticCheck == "PASS" for draft in drafts.drafts)
        card_artifacts = by_type["HUNT_HYPOTHESIS_CARD_VIEW"]
        assert len(card_artifacts) >= 2
        assert all(
            parse_card_view(artifact).card.status == "PROPOSED"
            for artifact in card_artifacts
        )

        first_card = card_artifacts[0]
        first_view = parse_card_view(first_card)
        hypothesis_url = _customer_path(
            f"/hunting/hypotheses/{first_view.card.id}"
        )
        first_hypothesis_response = client.get(hypothesis_url, headers=analyst)
        assert first_hypothesis_response.status_code == 200, (
            first_hypothesis_response.text
        )
        first_revision_id = first_hypothesis_response.json()["revisionId"]
        before_self_review = client.get(
            f"{_runs_url()}/{run_id}", headers=analyst
        )
        assert before_self_review.status_code == 200, before_self_review.text
        denied_h1 = _h1_decision(
            client,
            analyst,
            run_id,
            first_card,
            hypothesis_id=str(first_view.card.id),
            expected_revision_id=str(first_revision_id),
            decision="ACCEPT",
        )
        assert denied_h1.status_code == 403, denied_h1.text
        after_self_review = client.get(f"{_runs_url()}/{run_id}", headers=analyst)
        assert after_self_review.status_code == 200, after_self_review.text
        assert after_self_review.json() == before_self_review.json()

        last_decision: dict[str, Any] = {}
        for index, artifact in enumerate(card_artifacts):
            view = parse_card_view(artifact)
            hypothesis_response = client.get(
                _customer_path(f"/hunting/hypotheses/{view.card.id}"),
                headers=analyst,
            )
            assert hypothesis_response.status_code == 200, hypothesis_response.text
            revision_id = hypothesis_response.json()["revisionId"]
            decision_response = _h1_decision(
                client,
                reviewer,
                run_id,
                artifact,
                hypothesis_id=str(view.card.id),
                expected_revision_id=str(revision_id),
                decision="ACCEPT",
            )
            assert decision_response.status_code == 200, decision_response.text
            last_decision = decision_response.json()
            assert last_decision["decision"] == "ACCEPT"
            assert last_decision["hypothesisStatus"] == "ACCEPTED"
            if index < len(card_artifacts) - 1:
                assert (
                    last_decision["run"]["status"],
                    last_decision["run"]["currentStage"],
                ) == ("WAITING_HUMAN", "H1")
        assert (
            last_decision["run"]["status"],
            last_decision["run"]["currentStage"],
        ) == ("RUNNING", "S6")
        run = last_decision["run"]

        timeline_s6 = _timeline(client, analyst, run_id)
        accepted_cards = [
            artifact
            for artifact in timeline_s6["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
            and artifact["status"] == "ACCEPTED"
        ]
        assert len(accepted_cards) == len(card_artifacts)
        accepted_card_digest = str(accepted_cards[0]["digest"])
        plan_body = plan_artifact["body"]

        outcome_payload = {
            "hypothesisRef": plan_body["hypothesisRef"],
            "cardDigest": accepted_card_digest,
            "queriesRun": story_ids,
            "window": {
                "start": plan_body["window"]["start"],
                "end": plan_body["window"]["end"],
            },
            "dataActuallyQueried": ["qradar"],
            "coverageConfirmed": True,
            "hits": [{"queryId": "story-1", "disposition": "BENIGN"}],
            "exclusions": [],
            "notes": None,
        }
        outcome_response = client.post(
            f"{_runs_url()}/{run_id}/outcome",
            headers=analyst,
            json=outcome_payload,
        )
        assert outcome_response.status_code == 200, outcome_response.text
        recorded = outcome_response.json()
        assert recorded["outcome"]["verdict"] == "REFUTED"
        assert recorded["outcome"]["escalate"] is False
        assert recorded["outcome"]["queriesRun"] == ["story-1", "story-2"]
        assert recorded["gateResult"]["gate"] == "G5"
        assert recorded["gateResult"]["outcome"] == "PASS"
        assert recorded["gateResult"]["reasonCode"] == "COVERAGE_CONFIRMED"
        assert (recorded["run"]["status"], recorded["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H2",
        )
        outcome_artifact = recorded["artifact"]
        assert outcome_artifact["artifactType"] == "HUNT_OUTCOME"
        run = recorded["run"]

        h2_response = client.post(
            f"{_runs_url()}/{run_id}/h2/decisions",
            headers=reviewer,
            json={
                "artifactId": str(outcome_artifact["id"]),
                "expectedArtifactDigest": str(outcome_artifact["digest"]),
                "decision": "ACCEPT",
            },
        )
        assert h2_response.status_code == 200, h2_response.text
        h2 = h2_response.json()
        assert h2["decision"] == "ACCEPT"
        assert (h2["run"]["status"], h2["run"]["currentStage"]) == ("RUNNING", "S7")
        run = h2["run"]

        s7_response = _advance(client, analyst, run, key="v201-s7")
        assert s7_response.status_code == 200, s7_response.text
        s7 = s7_response.json()
        assert (s7["run"]["status"], s7["run"]["currentStage"]) == (
            "WAITING_HUMAN",
            "H3",
        )
        report_artifact = s7["artifact"]
        assert report_artifact["artifactType"] == "HUNT_REPORT_DRAFT"
        assert report_artifact["stage"] == "S7"
        assert report_artifact["body"]["status"] == "DRAFT"
        assert str(report_artifact["body"]["disclaimer"]).strip()
        timeline_s7 = _timeline(client, analyst, run_id)
        artifacts_s7 = timeline_s7["artifacts"]
        assert any(
            artifact["artifactType"] == "HUNT_REPORT_DRAFT"
            for artifact in artifacts_s7
        )
        assert any(
            artifact["artifactType"] == "MEMORY_CANDIDATE"
            for artifact in artifacts_s7
        )
        run = s7["run"]

        h3_response = client.post(
            f"{_runs_url()}/{run_id}/h3/decisions",
            headers=reviewer,
            json={
                "artifactId": str(report_artifact["id"]),
                "expectedArtifactDigest": str(report_artifact["digest"]),
                "decision": "ACCEPT",
            },
        )
        assert h3_response.status_code == 200, h3_response.text
        h3 = h3_response.json()
        assert h3["decision"] == "ACCEPT"
        assert h3["memoryDeferred"] is True
        assert h3["memoryRecordIds"] == []
        assert h3["productId"]
        assert h3["productRevisionId"]
        assert (h3["run"]["status"], h3["run"]["currentStage"]) == (
            "COMPLETED",
            "DONE",
        )
        assert h3["gateResult"]["gate"] == "H3"
        assert h3["gateResult"]["outcome"] == "ACCEPT"
        assert h3["gateResult"]["reasonCode"] == "MEMORY_CANDIDATE_DEFERRED"

        deliverables_response = client.get(
            f"{BASE}/deliverables", headers=analyst
        )
        assert deliverables_response.status_code == 200, deliverables_response.text
        deliverables = deliverables_response.json()
        product = next(
            (row for row in deliverables if row["id"] == h3["productId"]), None
        )
        assert product is not None
        assert product["product_type"] == "HUNT_REPORT"
        assert product["customer_id"] == str(CUSTOMER_ID)
        assert product["harness_run_id"] == run_id
        assert product["hypothesis_id"] is None
        revision = product["current_revision"]
        assert revision["id"] == h3["productRevisionId"]
        assert revision["revision_no"] == 1
        assert "Status: DRAFT" in revision["body"]
        assert "Verdict: REFUTED" in revision["body"]
        assert "Threat hunt report" in revision["title"]
        assert revision["source_refs"]

        final_timeline = _timeline(client, analyst, run_id)
        gate_pairs = [
            (gate["gate"], gate["outcome"])
            for gate in final_timeline["gateResults"]
        ]
        assert gate_pairs[:5] == [
            ("G0", "PASS"),
            ("G1", "PASS"),
            ("G2", "PASS"),
            ("G3", "GO"),
            ("G4", "PASS"),
        ]
        assert gate_pairs[5:7] == [("H1", "ACCEPT"), ("H1", "ACCEPT")]
        assert ("G5", "PASS") in gate_pairs
        assert ("H2", "ACCEPT") in gate_pairs
        assert gate_pairs[-1] == ("H3", "ACCEPT")

        evidence = {
            "customerId": str(CUSTOMER_ID),
            "sourceId": source_id,
            "feedItemId": feed_item_id,
            "reportId": str(report_id),
            "reportRevisionId": str(report_revision_id),
            "reportDigest": report_digest,
            "admiraltyAcceptedCodes": list(accepted_codes),
            "runId": run_id,
            "gateResults": [
                {
                    "gate": gate["gate"],
                    "outcome": gate["outcome"],
                    "reasonCode": gate["reasonCode"],
                }
                for gate in final_timeline["gateResults"]
            ],
            "artifacts": [
                {
                    "artifactType": artifact["artifactType"],
                    "stage": artifact["stage"],
                    "id": artifact["id"],
                    "digest": artifact["digest"],
                    "status": artifact["status"],
                }
                for artifact in final_timeline["artifacts"]
            ],
            "productId": h3["productId"],
            "productRevisionId": h3["productRevisionId"],
        }
        print("V2-01 EVIDENCE " + json.dumps(evidence, sort_keys=True))
