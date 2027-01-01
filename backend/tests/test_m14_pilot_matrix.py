"""M14-08 pilot matrix: 3 reports x 3 inventory profiles, novelty, H1 flow.

All identifiers, reports, quotes and ledger rows are synthetic. Every Run uses
an isolated customer_id and an empty hunting ledger at start. The test makes
no outbound network connections (guarded by tests.m8_llm_spy.socket_guard).
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.main import create_app
from app.modules.harness.contracts import HuntCardViewV2, RunContext
from app.modules.harness.gates import (
    parse_card_view,
    parse_hunt_plan,
    parse_hypothesis_batch,
    parse_intel_brief,
)
from app.modules.harness.hypothesis_evaluation import (
    assess_novelty,
    assess_proposal,
    score_assessment,
)
from app.modules.harness.hypothesis_v2 import compose_atoms
from app.modules.harness.shape_lexicon import novelty_tokens
from app.modules.harness.stages.planner import source_scoped_inventory_field_schema
from app.modules.hunting.evidence_verifier import extract_verified_evidence
from app.modules.hunting.sigma_aql import transpile_sigma_to_aql
from app.modules.relevance.service import recompute_all
from tests.conftest import build_settings
from tests.m8_llm_spy import socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0048"
BASE = "/api/analyst/v1"
REPORTS_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "reports"
FIXTURES: Mapping[str, Path] = {
    "m14_synthetic_process_lineage": REPORTS_DIR / "m14_synthetic_process_lineage.json",
    "m14_synthetic_scheduled_task": REPORTS_DIR / "m14_synthetic_scheduled_task.json",
    "v2_canonical_import_report": REPORTS_DIR / "v2_canonical_import_report.json",
}
V1_CANONICAL_SHA256 = "3958f2884fec9f3d4fdca9e6756ba7b036bbbbde123bacafb884e7ed43068302"
PROCESS_TECHNIQUE = "T1059.001"
SCHEDULED_TECHNIQUE = "T1053.005"
BUDGET = {"maxTokens": 2000, "maxCost": 1, "maxToolCalls": 60, "maxStages": 20}

PROFILES = ("FULL", "PARTIAL", "EMPTY")
REPORT_KEYS = (
    "m14_synthetic_process_lineage",
    "m14_synthetic_scheduled_task",
    "v2_canonical_import_report",
)
MATRIX: tuple[tuple[str, str], ...] = tuple(
    (report, profile) for report in REPORT_KEYS for profile in PROFILES
)
EXPECTED_TECHNIQUE: Mapping[str, str] = {
    "m14_synthetic_process_lineage": PROCESS_TECHNIQUE,
    "m14_synthetic_scheduled_task": SCHEDULED_TECHNIQUE,
}

FULL_FIELDS = ("Image", "CommandLine", "ParentImage", "User")
PARTIAL_FIELDS = ("Image", "CommandLine", "ParentImage")
PROFILE_CONTENT: dict[str, Any] = {
    "sector": "finance",
    "geo": ["Singapore"],
    "platforms": ["windows_sysmon"],
    "technologies": ["windows_sysmon"],
}


def _digest(content: Mapping[str, Any]) -> str:
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _ids(index: int) -> dict[str, uuid.UUID]:
    stem = f"00000000-0000-4000-8000-0000000e{index:02d}"
    return {
        "customer": uuid.UUID(f"{stem}01"),
        "analyst": uuid.UUID(f"{stem}11"),
        "reviewer": uuid.UUID(f"{stem}12"),
        "profile": uuid.UUID(f"{stem}21"),
        "inventory": uuid.UUID(f"{stem}22"),
    }


SPEC_IDS: dict[tuple[str, str], dict[str, uuid.UUID]] = {
    key: _ids(index + 1) for index, key in enumerate(MATRIX)
}


def _inventory_content(profile: str) -> dict[str, Any]:
    siem = [
        {
            "name": "qradar",
            "scope": "customer",
            "source": "qradar",
            "status_code": "verified",
        }
    ]
    if profile == "EMPTY":
        return {"siem": siem, "log_sources": [], "fields": [], "retentionDays": 90}
    fields = FULL_FIELDS if profile == "FULL" else PARTIAL_FIELDS
    return {
        "siem": siem,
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
            for name in fields
        ],
        "retentionDays": 90,
    }


INVENTORY_CONTENT: dict[str, dict[str, Any]] = {
    profile: _inventory_content(profile) for profile in PROFILES
}
PROFILE_DIGEST = _digest(PROFILE_CONTENT)
INVENTORY_DIGESTS = {
    profile: _digest(INVENTORY_CONTENT[profile]) for profile in PROFILES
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
    "harness.gate_results",
    "harness.run_events",
    "harness.artifacts",
    "harness.runs",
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


def _hostaddr_url(url: str) -> str:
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


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(_hostaddr_url(MIGRATOR_URL))
    if _version(migrator) != HEAD_REVISION:
        _alembic_upgrade()
    assert _version(migrator) == HEAD_REVISION
    yield migrator
    migrator.dispose()


def _customer_ids() -> list[str]:
    return [str(spec["customer"]) for spec in SPEC_IDS.values()]


def _all_user_ids() -> list[str]:
    return [
        str(user_id)
        for spec in SPEC_IDS.values()
        for user_id in (spec["analyst"], spec["reviewer"])
    ]


def _cleanup(engine: Engine) -> None:
    params = {"c": _customer_ids(), "u": _all_user_ids()}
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
                text(f"DELETE FROM {table} WHERE customer_id = ANY(CAST(:c AS uuid[]))"),
                params,
            )
        connection.execute(
            text(
                "UPDATE products.products SET current_revision_id = NULL "
                "WHERE customer_id = ANY(CAST(:c AS uuid[]))"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM products.products "
                "WHERE customer_id = ANY(CAST(:c AS uuid[]))"
            ),
            params,
        )
        for table in ("memory.relationships", "memory.records"):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = ANY(CAST(:c AS uuid[]))"),
                params,
            )
        connection.execute(
            text(
                "UPDATE hunting.hunt_hypotheses SET feedback_ref = NULL "
                "WHERE customer_id = ANY(CAST(:c AS uuid[]))"
            ),
            params,
        )
        for table in (
            "hunting.hunt_hypothesis_feedback",
            "hunting.hunt_hypothesis_evidence",
            "hunting.hunt_hypotheses",
            "harness.gate_results",
            "harness.run_events",
            "harness.artifacts",
            "harness.runs",
            "intel.feed_item_ratings",
            "intel.feed_report_link_events",
            "intel.feed_items",
            "intel.feed_sources",
            "intel.mcp_egress_audit",
            "intel.mcp_sources",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = ANY(CAST(:c AS uuid[]))"),
                params,
            )
        for statement in (
            "DELETE FROM relevance.match_reasons WHERE match_revision_id IN "
            "(SELECT mr.id FROM relevance.match_revisions mr "
            "JOIN intelligence.reports r ON r.id = mr.report_id "
            "WHERE r.source_key LIKE 'feed:m1408-%')",
            "UPDATE relevance.matches SET current_revision_id = NULL, "
            "effective_revision_id = NULL WHERE report_id IN "
            "(SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m1408-%')",
            "DELETE FROM relevance.match_revisions WHERE report_id IN "
            "(SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m1408-%')",
            "DELETE FROM relevance.matches WHERE report_id IN "
            "(SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m1408-%')",
            "DELETE FROM relevance.match_reasons WHERE match_revision_id IN "
            "(SELECT id FROM relevance.match_revisions "
            "WHERE customer_id = ANY(CAST(:c AS uuid[])))",
            "UPDATE relevance.matches SET current_revision_id = NULL, "
            "effective_revision_id = NULL "
            "WHERE customer_id = ANY(CAST(:c AS uuid[]))",
            "DELETE FROM relevance.match_revisions "
            "WHERE customer_id = ANY(CAST(:c AS uuid[]))",
            "DELETE FROM relevance.matches WHERE customer_id = ANY(CAST(:c AS uuid[]))",
            "DELETE FROM intelligence.source_refs WHERE report_revision_id IN "
            "(SELECT rr.id FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key LIKE 'feed:m1408-%')",
            "DELETE FROM intelligence.report_revisions WHERE report_id IN "
            "(SELECT id FROM intelligence.reports WHERE source_key LIKE 'feed:m1408-%')",
            "DELETE FROM intelligence.reports WHERE source_key LIKE 'feed:m1408-%'",
        ):
            connection.execute(text(statement), params)
        for table in (
            "customers.revision_approvals",
            "customers.field_catalog_entries",
            "customers.profile_revisions",
            "customers.inventory_revisions",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = ANY(CAST(:c AS uuid[]))"),
                params,
            )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events "
                "WHERE customer_id = ANY(CAST(:c AS uuid[])) "
                "OR attempted_customer_id = ANY(CAST(:c AS uuid[])) "
                "OR actor_id = ANY(CAST(:u AS uuid[]))"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM identity.customer_access "
                "WHERE customer_id = ANY(CAST(:c AS uuid[])) "
                "OR user_id = ANY(CAST(:u AS uuid[]))"
            ),
            params,
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles "
                "WHERE user_id = ANY(CAST(:u AS uuid[]))"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = ANY(CAST(:u AS uuid[]))"), params
        )
        connection.execute(
            text(
                "DELETE FROM customers.organizations "
                "WHERE id = ANY(CAST(:c AS uuid[]))"
            ),
            params,
        )
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        for table in reversed(_GUARDED_TABLES):
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _seed(migrator: Engine, key: tuple[str, str]) -> None:
    spec = SPEC_IDS[key]
    profile = key[1]
    customer = spec["customer"]
    analyst = spec["analyst"]
    reviewer = spec["reviewer"]
    profile_id = spec["profile"]
    inventory_id = spec["inventory"]
    inventory_content = INVENTORY_CONTENT[profile]
    inventory_digest = INVENTORY_DIGESTS[profile]
    with migrator.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:c, :name, 'finance', ARRAY['Singapore'], ARRAY['windows_sysmon'], 'qradar')"
            ),
            {"c": customer, "name": f"M14-08 synthetic {profile} tenant"},
        )
        for user_id, email, role in (
            (analyst, f"m1408-{profile}-analyst@test.local", "ANALYST"),
            (reviewer, f"m1408-{profile}-reviewer@test.local", "REVIEWER"),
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
                {"id": user_id, "customer": customer},
            )
        connection.execute(
            text(
                "INSERT INTO customers.profile_revisions "
                "(id, customer_id, revision_no, content, content_digest) "
                "VALUES (:id, :c, 1, CAST(:content AS jsonb), :digest)"
            ),
            {
                "id": profile_id,
                "c": customer,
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
                "id": inventory_id,
                "c": customer,
                "content": json.dumps(inventory_content),
                "digest": inventory_digest,
                "by": analyst,
            },
        )
        for entity_type, revision_id, digest in (
            ("profile", profile_id, PROFILE_DIGEST),
            ("inventory", inventory_id, inventory_digest),
        ):
            connection.execute(
                text(
                    "INSERT INTO customers.revision_approvals ("
                    "id, customer_id, entity_type, revision_id, revision_no, "
                    "content_digest, decision, approver_id, rationale, correlation_id"
                    ") VALUES (:id, :c, :kind, :rev, 1, :digest, 'APPROVED', "
                    ":approver, 'M14-08 synthetic approval', :corr)"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": customer,
                    "kind": entity_type,
                    "rev": revision_id,
                    "digest": digest,
                    "approver": reviewer,
                    "corr": f"m1408-seed-{profile}-{entity_type}",
                },
            )
        catalog_fields = inventory_content["fields"] or [
            {"name": "Image", "status_code": "declared"}
        ]
        for field in catalog_fields:
            connection.execute(
                text(
                    "INSERT INTO customers.field_catalog_entries "
                    "(id, customer_id, inventory_revision_id, name, scope, source, "
                    "status_code) VALUES "
                    "(:id, :c, :rev, :name, 'customers', 'windows_sysmon', :status)"
                ),
                {
                    "id": uuid.uuid4(),
                    "c": customer,
                    "rev": inventory_id,
                    "name": field["name"],
                    "status": field["status_code"],
                },
            )


@pytest.fixture(autouse=True)
def _default_v2_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """M14-07 conftest pins legacy v1; the pilot must exercise unset default v2."""
    monkeypatch.delenv("HARNESS_HYPOTHESIS_V2", raising=False)
    assert "HARNESS_HYPOTHESIS_V2" not in os.environ


@pytest.fixture
def seeded(migrator_engine: Engine) -> Iterator[Engine]:
    _cleanup(migrator_engine)
    try:
        yield migrator_engine
    finally:
        _cleanup(migrator_engine)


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


def _analyst_headers(key: tuple[str, str]) -> dict[str, str]:
    return {"X-Dev-User": f"m1408-{key[1]}-analyst@test.local"}


def _reviewer_headers(key: tuple[str, str]) -> dict[str, str]:
    return {"X-Dev-User": f"m1408-{key[1]}-reviewer@test.local"}


def _customer_path(key: tuple[str, str], path: str) -> str:
    return f"{BASE}/customers/{SPEC_IDS[key]['customer']}{path}"


def _runs_url(key: tuple[str, str]) -> str:
    return _customer_path(key, "/harness/runs")


def _advance(
    client: TestClient,
    key: tuple[str, str],
    run: Mapping[str, Any],
    *,
    step: str,
    body: Mapping[str, Any] | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "expectedRevisionId": str(run["revisionId"]),
        "idempotencyKey": f"m1408-{key[0]}-{key[1]}-{step}",
    }
    if body is not None:
        payload["artifact"] = {
            "stage": "S0",
            "artifactType": "RUN_CONTEXT",
            "schemaVersion": 1,
            "body": dict(body),
        }
    return client.post(
        f"{_runs_url(key)}/{run['id']}/advance",
        headers=_analyst_headers(key),
        json=payload,
    )


def _timeline(
    client: TestClient, key: tuple[str, str], run_id: str
) -> dict[str, Any]:
    response = client.get(
        f"{_runs_url(key)}/{run_id}/timeline", headers=_analyst_headers(key)
    )
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def _count(
    engine: Engine, query: str, params: Mapping[str, Any] | None = None
) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(query), dict(params or {})).scalar_one())


def _load_fixture(name: str) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(FIXTURES[name].read_text(encoding="utf-8"))
    return result


def _import_fixture(
    client: TestClient,
    key: tuple[str, str],
    fixture: Mapping[str, Any],
    *,
    external_id: str,
) -> dict[str, Any]:
    headers = _analyst_headers(key)
    source_response = client.post(
        _customer_path(key, "/feed-sources"),
        headers=headers,
        json={
            "url": "https://intel.example.invalid/mcp",
            "authMode": "token_header",
            "authSecretRef": "vault://test/m14-pilot",
            "toolAllowlist": ["search_threats"],
            "syncSchedule": "*/15 * * * *",
            "enabled": False,
            "sourceReliability": "B",
        },
    )
    if source_response.status_code == 409:
        listed = client.get(
            _customer_path(key, "/feed-sources"), headers=headers
        )
        assert listed.status_code == 200, listed.text
        source_id = str(listed.json()[0]["id"])
    else:
        assert source_response.status_code == 201, source_response.text
        source_id = str(source_response.json()["id"])
    imported_response = client.post(
        _customer_path(key, f"/feed-sources/{source_id}/imports"),
        headers=headers,
        json={**fixture, "externalId": external_id},
    )
    assert imported_response.status_code == 201, imported_response.text
    result: dict[str, Any] = imported_response.json()
    assert result["status"] == "LINKED"
    assert result["created"] is True
    return result


def _start_run(
    client: TestClient,
    engine: Engine,
    key: tuple[str, str],
    imported: Mapping[str, Any],
    *,
    step_prefix: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    headers = _analyst_headers(key)
    report_id = uuid.UUID(str(imported["reportId"]))
    with Session(engine) as session, session.begin():
        organizations = int(
            session.scalar(text("SELECT count(*) FROM customers.organizations")) or 0
        )
        revisions = recompute_all(session, report_id=report_id)
    assert revisions == organizations
    with engine.connect() as connection:
        outcomes = dict(
            connection.execute(
                text(
                    "SELECT DISTINCT ON (customer_id) customer_id::text, outcome "
                    "FROM relevance.match_revisions WHERE report_id = :report "
                    "ORDER BY customer_id, revision_no DESC"
                ),
                {"report": report_id},
            ).all()
        )
    customer = str(SPEC_IDS[key]["customer"])
    assert outcomes[customer] == "MATCH"
    assert "MATCH" not in [
        outcome for cid, outcome in outcomes.items() if cid != customer
    ]
    draft_response = client.get(
        _customer_path(key, "/harness/report-run-context"),
        params={"report_id": str(report_id)},
        headers=headers,
    )
    assert draft_response.status_code == 200, draft_response.text
    draft: dict[str, Any] = draft_response.json()
    assert draft["reportDigest"] == str(imported["contentDigest"])
    assert draft["relevance"]["outcome"] == "MATCH"
    created = client.post(
        _runs_url(key),
        headers=headers,
        json={
            "triggerKind": "REPORT_REVISION",
            "triggerRef": {
                "reportId": str(imported["reportId"]),
                "reportRevisionId": str(imported["reportRevisionId"]),
                "reportDigest": str(imported["contentDigest"]),
            },
            "budgetLimits": BUDGET,
        },
    )
    assert created.status_code == 201, created.text
    run: dict[str, Any] = created.json()
    context_body = {
        **draft,
        "schemaVersion": 1,
        "customerId": customer,
        "runId": str(run["id"]),
        "budget": dict(run["budgetLimits"]),
    }
    RunContext.model_validate(context_body)
    s0 = _advance(
        client, key, run, step=f"{step_prefix}-s0", body=context_body
    )
    assert s0.status_code == 200, s0.text
    assert (s0.json()["gateResult"]["gate"], s0.json()["gateResult"]["outcome"]) == (
        "G0",
        "PASS",
    )
    run = s0.json()["run"]
    s1 = _advance(client, key, run, step=f"{step_prefix}-s1")
    assert s1.status_code == 200, s1.text
    assert (s1.json()["gateResult"]["gate"], s1.json()["gateResult"]["outcome"]) == (
        "G1",
        "PASS",
    )
    brief = parse_intel_brief(s1.json()["artifact"])
    assert len(brief.judgments) >= 1
    for judgment in brief.judgments:
        for quote in judgment.quotes:
            assert quote in _load_fixture(key[0])["report"]["summary"]
    return s1.json()["run"], draft


def _score_dict(assessment: Any) -> dict[str, Any]:
    score = assessment.score
    return {
        "components": {
            "relevance": score.components.relevance,
            "coverage": score.components.coverage,
            "novelty": score.components.novelty,
        },
        "value": score.value,
        "band": score.band,
        "reasons": list(score.reasons),
    }


def _coverage_dict(assessment: Any) -> dict[str, Any]:
    coverage = assessment.coverage
    return {
        "status": coverage.status,
        "requiredFieldCount": coverage.requiredFieldCount,
        "matchedFieldCount": coverage.matchedFieldCount,
        "requirements": [
            {
                "source": item.source,
                "matchedSource": item.matchedSource,
                "requiredFields": list(item.requiredFields),
                "matchedFields": list(item.matchedFields),
                "missingFields": list(item.missingFields),
                "status": item.status,
            }
            for item in coverage.requirements
        ],
    }


def _novelty_dict(assessment: Any) -> dict[str, Any]:
    novelty = assessment.novelty
    return {
        "maxSimilarity": novelty.maxSimilarity,
        "lowNovelty": novelty.lowNovelty,
        "matchedHypothesisIds": list(novelty.matchedHypothesisIds),
    }


def _card_views(timeline: Mapping[str, Any]) -> list[HuntCardViewV2]:
    views: list[HuntCardViewV2] = []
    for artifact in timeline["artifacts"]:
        if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW":
            view = parse_card_view(artifact)
            assert isinstance(view, HuntCardViewV2)
            views.append(view)
    return views


def _gate_triples(timeline: Mapping[str, Any]) -> list[list[str]]:
    return [
        [str(gate["gate"]), str(gate["outcome"]), str(gate["reasonCode"])]
        for gate in timeline["gateResults"]
    ]


def _h1_decision(
    client: TestClient,
    key: tuple[str, str],
    run_id: str,
    artifact: Mapping[str, Any],
    *,
    decision: str,
    reviewer: bool = True,
    note: str | None = None,
) -> Any:
    view = parse_card_view(artifact)
    headers = _reviewer_headers(key) if reviewer else _analyst_headers(key)
    hypothesis_response = client.get(
        _customer_path(key, f"/hunting/hypotheses/{view.card.id}"), headers=headers
    )
    assert hypothesis_response.status_code == 200, hypothesis_response.text
    return client.post(
        f"{_runs_url(key)}/{run_id}/h1/decisions",
        headers=headers,
        json={
            "artifactId": str(artifact["id"]),
            "expectedArtifactDigest": str(artifact["digest"]),
            "hypothesisId": str(view.card.id),
            "expectedRevisionId": str(hypothesis_response.json()["revisionId"]),
            "decision": decision,
            "note": note,
        },
    )


def test_fixtures_v1_01_shape_atoms_and_sigma_schema() -> None:
    assert (
        hashlib.sha256(FIXTURES["v2_canonical_import_report"].read_bytes()).hexdigest()
        == V1_CANONICAL_SHA256
    )
    for name, technique in EXPECTED_TECHNIQUE.items():
        raw = FIXTURES[name].read_text(encoding="utf-8")
        assert "vault://" not in raw.lower()
        assert "http://" not in raw.lower() and "https://" not in raw.lower()
        fixture = _load_fixture(name)
        assert set(fixture) == {"publishedAt", "tlp", "report"}
        report = fixture["report"]
        assert report["affectedPlatforms"] == ["windows_sysmon"]
        assert report["sigma"] and report["splunk"]
        summary = report["summary"]
        assert summary.count(technique) == 1
        assert [
            tid
            for tid in ("T1059.001", "T1053.005", "T1566.001", "T1105")
            if tid in summary
        ] == [technique]
        sigma_text = report["sigma"][0]
        for field in ("Image", "CommandLine", "ParentImage"):
            assert field in sigma_text
        evidence = extract_verified_evidence(
            summary,
            report_revision_id=uuid.uuid4(),
            report_digest="ab" * 32,
            technique_id=technique,
        )
        assert len(evidence) >= 1
        atoms = compose_atoms(evidence)
        assert len(atoms) >= 2
        assert {atom.kind for atom in atoms} & {
            "PATH",
            "PROCESS_OR_SERVICE",
            "COMMAND_FLAG",
            "EVENT_FIELD",
        }
        for profile in ("FULL", "PARTIAL"):
            schema = source_scoped_inventory_field_schema(
                INVENTORY_CONTENT[profile],
                source="windows_sysmon",
                aliases=("sysmon", "microsoft_sysmon"),
                customer_id=SPEC_IDS[(name, profile)]["customer"],
                inventory_revision_id=SPEC_IDS[(name, profile)]["inventory"],
                inventory_digest=INVENTORY_DIGESTS[profile],
            )
            assert schema is not None
            draft = transpile_sigma_to_aql(
                sigma_text,
                structure=schema.structure,
                schema=schema.closed,
                model=None,
                context=None,
            )
            assert draft.staticCheck == "PASS"


@db
def test_db_pilot_matrix_nine_runs(seeded: Engine) -> None:
    assert _version(seeded) == HEAD_REVISION
    rows: list[dict[str, Any]] = []
    for key in MATRIX:
        report_key, profile = key
        _cleanup(seeded)
        _seed(seeded, key)
        fixture = _load_fixture(report_key)
        with _client() as client, socket_guard():
            imported = _import_fixture(
                client, key, fixture, external_id=f"m1408-{report_key}-{profile}"
            )
            run, _draft = _start_run(
                client, seeded, key, imported, step_prefix=f"{report_key}-{profile}"
            )
            s2_response = _advance(client, key, run, step="s2")
            assert s2_response.status_code == 200, s2_response.text
            s2 = s2_response.json()
            run = s2["run"]
            g2 = s2["gateResult"]
            row: dict[str, Any] = {
                "report": report_key,
                "profile": profile,
                "pins": {
                    "reportRevisionId": str(imported["reportRevisionId"]),
                    "reportDigest": str(imported["contentDigest"]),
                    "profileRevisionId": str(SPEC_IDS[key]["profile"]),
                    "profileDigest": PROFILE_DIGEST,
                    "inventoryRevisionId": str(SPEC_IDS[key]["inventory"]),
                    "inventoryDigest": INVENTORY_DIGESTS[profile],
                },
                "G2": [g2["gate"], g2["outcome"], g2["reasonCode"]],
                "G3": None,
                "G4": None,
                "H1": None,
                "coverage": None,
                "score": None,
                "novelty": None,
                "cards": 0,
                "S7": None,
            }
            if report_key == "v2_canonical_import_report":
                assert (g2["gate"], g2["outcome"], g2["reasonCode"]) == (
                    "G2",
                    "FAIL",
                    "EMPTY_HYPOTHESES",
                )
                assert (run["status"], run["currentStage"]) == ("RUNNING", "S2")
                for attempt in range(1, 3):
                    retry = _advance(client, key, run, step=f"s2-retry-{attempt}")
                    assert retry.status_code == 200, retry.text
                    assert (
                        retry.json()["gateResult"]["outcome"],
                        retry.json()["gateResult"]["reasonCode"],
                    ) == ("FAIL", "EMPTY_HYPOTHESES")
                    run = retry.json()["run"]
                assert (run["status"], run["currentStage"]) == ("NO_GO", "DONE")
                timeline = _timeline(client, key, str(run["id"]))
                assert not _card_views(timeline)
                assert not any(
                    artifact["artifactType"] == "QUERY_DRAFT"
                    for artifact in timeline["artifacts"]
                )
                assert (
                    _count(
                        seeded,
                        "SELECT count(*) FROM hunting.hunt_hypotheses "
                        "WHERE customer_id = :c",
                        {"c": SPEC_IDS[key]["customer"]},
                    )
                    == 0
                )
                rows.append(row)
                continue

            assert (g2["gate"], g2["outcome"], g2["reasonCode"]) == (
                "G2",
                "PASS",
                "HYPOTHESIS_QUALITY_OK",
            )
            s2_batch = parse_hypothesis_batch(s2["artifact"])
            assert len(s2_batch.proposals) == 1
            assert s2_batch.schemaVersion == 2
            proposed = s2_batch.proposals[0]
            assert proposed.techniqueId == EXPECTED_TECHNIQUE[report_key]
            assert proposed.assessment.quality.status == "PASS"

            s3_response = _advance(client, key, run, step="s3")
            assert s3_response.status_code == 200, s3_response.text
            s3 = s3_response.json()
            g3 = s3["gateResult"]
            row["G3"] = [g3["gate"], g3["outcome"], g3["reasonCode"]]
            plan = parse_hunt_plan(s3["artifact"])
            row["conditions"] = list(plan.conditions)
            if profile == "EMPTY":
                assert (g3["gate"], g3["outcome"]) == ("G3", "NO_GO")
                row["coverage"] = _coverage_dict(proposed.assessment)
                row["score"] = _score_dict(proposed.assessment)
                row["novelty"] = _novelty_dict(proposed.assessment)
                assert proposed.assessment.coverage.status == "BLOCKED"
                assert proposed.assessment.coverage.requiredFieldCount == 4
                assert proposed.assessment.coverage.matchedFieldCount == 0
                assert proposed.assessment.score.components.coverage == 0.0
                assert (s3["run"]["status"], s3["run"]["currentStage"]) == (
                    "RUNNING",
                    "S7",
                )
                s7_response = _advance(client, key, s3["run"], step="s7")
                assert s7_response.status_code == 200, s7_response.text
                s7 = s7_response.json()
                assert (s7["run"]["status"], s7["run"]["currentStage"]) == (
                    "WAITING_HUMAN",
                    "H3",
                )
                assert s7["artifact"]["artifactType"] == "HUNT_REPORT_DRAFT"
                assert s7["artifact"]["body"]["status"] == "DRAFT"
                assert "Visibility Gap" in json.dumps(s7["artifact"]["body"])
                timeline = _timeline(client, key, str(s7["run"]["id"]))
                assert not _card_views(timeline)
                assert not any(
                    artifact["artifactType"] == "QUERY_DRAFT"
                    for artifact in timeline["artifacts"]
                )
                assert not any(gate["gate"] == "H1" for gate in timeline["gateResults"])
                customer = SPEC_IDS[key]["customer"]
                assert (
                    _count(
                        seeded,
                        "SELECT count(*) FROM hunting.hunt_hypotheses "
                        "WHERE customer_id = :c",
                        {"c": customer},
                    )
                    == 0
                )
                assert (
                    _count(
                        seeded,
                        "SELECT count(*) FROM hunting.hunt_hypothesis_feedback "
                        "WHERE customer_id = :c",
                        {"c": customer},
                    )
                    == 0
                )
                assert (
                    _count(
                        seeded,
                        "SELECT to_regclass('harness.execution_approvals') IS NULL",
                    )
                    == 1
                )
                assert (
                    _count(
                        seeded,
                        "SELECT count(*) FROM harness.run_events "
                        "WHERE customer_id = :c AND lower(event_type) LIKE '%exec%'",
                        {"c": customer},
                    )
                    == 0
                )
                row["S7"] = "VISIBILITY_GAP_DRAFT"
                rows.append(row)
                continue

            assert (g3["gate"], g3["outcome"]) == (
                "G3",
                "GO" if profile == "FULL" else "CONDITIONAL",
            )
            if profile == "PARTIAL":
                assert plan.conditions == ("PROVIDE_TELEMETRY:windows_sysmon:User",)
            else:
                assert plan.conditions == ()
            s4_response = _advance(client, key, s3["run"], step="s4")
            assert s4_response.status_code == 200, s4_response.text
            s4 = s4_response.json()
            g4 = s4["gateResult"]
            row["G4"] = [g4["gate"], g4["outcome"], g4["reasonCode"]]
            assert (g4["gate"], g4["outcome"], g4["reasonCode"]) == (
                "G4",
                "PASS",
                "QUERY_SAFETY_OK",
            )
            assert (s4["run"]["status"], s4["run"]["currentStage"]) == (
                "WAITING_HUMAN",
                "H1",
            )
            timeline = _timeline(client, key, str(s4["run"]["id"]))
            views = _card_views(timeline)
            assert len(views) == 1
            view = views[0]
            assert view.assessment == proposed.assessment
            assert view.card.aqlDraft.staticCheck == "PASS"
            assert view.card.status == "PROPOSED"
            row["cards"] = len(views)
            row["coverage"] = _coverage_dict(view.assessment)
            row["score"] = _score_dict(view.assessment)
            row["novelty"] = _novelty_dict(view.assessment)
            row["H1"] = ["WAITING_HUMAN", "PROPOSED", "HuntCardViewV2"]
            assert view.assessment.coverage.status == (
                "READY" if profile == "FULL" else "PARTIAL"
            )
            assert view.assessment.coverage.requiredFieldCount == 4
            assert view.assessment.coverage.matchedFieldCount == (
                4 if profile == "FULL" else 3
            )
            assert view.assessment.novelty.maxSimilarity == 0.0
            assert view.assessment.novelty.lowNovelty is False
            assert row["score"]["components"] == {
                "relevance": 20,
                "coverage": 55.0 if profile == "FULL" else 45.38,
                "novelty": 25.0,
            }
            assert (row["score"]["value"], row["score"]["band"]) == (
                100 if profile == "FULL" else 90,
                "HIGH",
            )
            if profile == "PARTIAL":
                assert view.assessment.coverage.requirements[0].missingFields == ("User",)
            rows.append(row)
    assert len(rows) == 9
    print("M14-08 MATRIX EVIDENCE " + json.dumps(rows, sort_keys=True))


@db
def test_novelty_warn_only_and_negative_filters(seeded: Engine) -> None:
    key: tuple[str, str] = ("m14_synthetic_process_lineage", "FULL")
    _cleanup(seeded)
    _seed(seeded, key)
    fixture = _load_fixture(key[0])
    with _client() as client, socket_guard():
        first = _import_fixture(
            client, key, fixture, external_id="m1408-novelty-first"
        )
        run, _draft = _start_run(
            client, seeded, key, first, step_prefix="novelty-first"
        )
        s2 = _advance(client, key, run, step="novelty-s2")
        s3 = _advance(client, key, s2.json()["run"], step="novelty-s3")
        s4 = _advance(client, key, s3.json()["run"], step="novelty-s4")
        assert s4.json()["gateResult"]["outcome"] == "PASS"
        run_id = str(s4.json()["run"]["id"])
        timeline = _timeline(client, key, run_id)
        statement = _card_views(timeline)[0].card.statement
        card = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        self_denied = _h1_decision(
            client, key, run_id, card, decision="ACCEPT", reviewer=False
        )
        assert self_denied.status_code == 403, self_denied.text
        assert (
            _count(
                seeded,
                "SELECT count(*) FROM governance.audit_events "
                "WHERE action = 'HARNESS_ACCESS_DENIED' "
                "AND payload->>'reason' = 'ROLE_DENIED'",
            )
            == 1
        )
        accepted = _h1_decision(client, key, run_id, card, decision="ACCEPT")
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["hypothesisStatus"] == "ACCEPTED"

        memory_before = _count(seeded, "SELECT count(*) FROM memory.records")
        second = _import_fixture(
            client, key, fixture, external_id="m1408-novelty-second"
        )
        assert second["reportId"] != first["reportId"]
        second_run, _ = _start_run(
            client, seeded, key, second, step_prefix="novelty-second"
        )
        s2_second = _advance(client, key, second_run, step="novelty2-s2")
        s3_second = _advance(client, key, s2_second.json()["run"], step="novelty2-s3")
        s4_second = _advance(client, key, s3_second.json()["run"], step="novelty2-s4")
        assert s4_second.json()["gateResult"]["outcome"] == "PASS"
        run2_id = str(s4_second.json()["run"]["id"])
        view2 = _card_views(_timeline(client, key, run2_id))[0]
        assert view2.assessment.novelty.lowNovelty is True
        assert view2.assessment.novelty.maxSimilarity >= 0.8
        matched = view2.assessment.novelty.matchedHypothesisIds
        assert len(matched) == 1
        with seeded.connect() as connection:
            ledger_row = dict(
                connection.execute(
                    text(
                        "SELECT report_id::text, technique_id, status "
                        "FROM hunting.hunt_hypotheses WHERE id = :id"
                    ),
                    {"id": uuid.UUID(matched[0])},
                ).mappings().one()
            )
        assert ledger_row == {
            "report_id": str(first["reportId"]),
            "technique_id": PROCESS_TECHNIQUE,
            "status": "ACCEPTED",
        }
        assert "LOW_NOVELTY_WARNING" in view2.assessment.score.reasons
        assert view2.assessment.score.components.novelty < 25
        assert view2.assessment.score.value < 100
        assert _count(seeded, "SELECT count(*) FROM memory.records") == memory_before

    now = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
    base_row = {
        "id": uuid.uuid4(),
        "customer_id": SPEC_IDS[key]["customer"],
        "report_id": uuid.uuid4(),
        "technique_id": PROCESS_TECHNIQUE,
        "statement": statement,
        "created_at": now - timedelta(days=1),
    }
    near = assess_novelty(
        statement,
        customer_id=base_row["customer_id"],
        report_id=uuid.uuid4(),
        technique_id=PROCESS_TECHNIQUE,
        ledger_rows=[base_row],
        now=now,
    )
    assert near.lowNovelty is True and near.maxSimilarity == 1.0
    for label, override in (
        ("other_tenant", {"customer_id": uuid.uuid4()}),
        ("other_technique", {"technique_id": SCHEDULED_TECHNIQUE}),
        ("stale_181d", {"created_at": now - timedelta(days=181)}),
    ):
        result = assess_novelty(
            statement,
            customer_id=base_row["customer_id"],
            report_id=uuid.uuid4(),
            technique_id=PROCESS_TECHNIQUE,
            ledger_rows=[{**base_row, **override}],
            now=now,
        )
        assert result.maxSimilarity == 0.0 and result.lowNovelty is False, label
    tokens = novelty_tokens(statement)
    near_miss = statement + " marksol alpha beta gamma"
    similarity = len(tokens & novelty_tokens(near_miss)) / len(
        tokens | novelty_tokens(near_miss)
    )
    assert similarity < 0.8
    assert (
        assess_novelty(
            near_miss,
            customer_id=base_row["customer_id"],
            report_id=uuid.uuid4(),
            technique_id=PROCESS_TECHNIQUE,
            ledger_rows=[{**base_row, "statement": statement}],
            now=now,
        ).lowNovelty
        is False
    )


@db
def test_h1_human_flow_rework_and_score_audit_only(seeded: Engine) -> None:
    key: tuple[str, str] = ("m14_synthetic_scheduled_task", "FULL")
    _cleanup(seeded)
    _seed(seeded, key)
    with seeded.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:id, 'REVIEWER')"
            ),
            {"id": SPEC_IDS[key]["analyst"]},
        )
    fixture = _load_fixture(key[0])
    with _client() as client, socket_guard():
        imported = _import_fixture(client, key, fixture, external_id="m1408-h1-flow")
        run, _ = _start_run(
            client, seeded, key, imported, step_prefix="h1-flow"
        )
        s2 = _advance(client, key, run, step="h1-s2")
        s3 = _advance(client, key, s2.json()["run"], step="h1-s3")
        s4 = _advance(client, key, s3.json()["run"], step="h1-s4")
        run_id = str(s4.json()["run"]["id"])
        timeline = _timeline(client, key, run_id)
        assert not any(gate["gate"] == "H1" for gate in timeline["gateResults"])
        card = next(
            artifact
            for artifact in timeline["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
        )
        self_denied = _h1_decision(
            client, key, run_id, card, decision="ACCEPT", reviewer=False
        )
        assert self_denied.status_code == 403, self_denied.text
        assert (
            _count(
                seeded,
                "SELECT count(*) FROM governance.audit_events "
                "WHERE action = 'HARNESS_SELF_REVIEW_DENIED' "
                "AND payload->>'reason' = 'SELF_REVIEW'",
            )
            == 1
        )
        changes = _h1_decision(
            client,
            key,
            run_id,
            card,
            decision="REQUEST_CHANGES",
            note="Tighten the benign baseline for synthetic task registration",
        )
        assert changes.status_code == 200, changes.text
        assert (changes.json()["run"]["status"], changes.json()["run"]["currentStage"]) == (
            "RUNNING",
            "S2",
        )
        s2_rework = _advance(client, key, changes.json()["run"], step="h1-s2-rework")
        assert s2_rework.status_code == 200, s2_rework.text
        s3_rework = _advance(client, key, s2_rework.json()["run"], step="h1-s3-rework")
        s4_rework = _advance(client, key, s3_rework.json()["run"], step="h1-s4-rework")
        assert s4_rework.json()["gateResult"]["outcome"] == "PASS"
        rework_cards = [
            artifact
            for artifact in _timeline(client, key, run_id)["artifacts"]
            if artifact["artifactType"] == "HUNT_HYPOTHESIS_CARD_VIEW"
            and artifact["status"] == "PROPOSED"
        ]
        assert len(rework_cards) == 1
        reworked_view = parse_card_view(rework_cards[0])
        assert isinstance(reworked_view, HuntCardViewV2)
        assert reworked_view.reworkRound == 1
        assert reworked_view.reviewNote == (
            "Tighten the benign baseline for synthetic task registration"
        )
        accepted = _h1_decision(
            client, key, run_id, rework_cards[0], decision="ACCEPT"
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["hypothesisStatus"] == "ACCEPTED"
        assert accepted.json()["feedbackId"] is not None
        assert accepted.json()["auditId"] is not None
        assert (accepted.json()["run"]["status"], accepted.json()["run"]["currentStage"]) == (
            "RUNNING",
            "S6",
        )
        timeline_rework = _timeline(client, key, run_id)
        plan_body = next(
            artifact["body"]
            for artifact in reversed(timeline_rework["artifacts"])
            if artifact["artifactType"] == "HUNT_PLAN"
        )
        outcome_response = client.post(
            f"{_runs_url(key)}/{run_id}/outcome",
            headers=_analyst_headers(key),
            json={
                "hypothesisRef": plan_body["hypothesisRef"],
                "cardDigest": str(rework_cards[0]["digest"]),
                "queriesRun": ["story-1"],
                "window": {
                    "start": plan_body["window"]["start"],
                    "end": plan_body["window"]["end"],
                },
                "dataActuallyQueried": ["qradar"],
                "coverageConfirmed": True,
                "hits": [{"queryId": "story-1", "disposition": "BENIGN"}],
                "exclusions": [],
                "notes": None,
            },
        )
        assert outcome_response.status_code == 200, outcome_response.text
        h2_response = client.post(
            f"{_runs_url(key)}/{run_id}/h2/decisions",
            headers=_reviewer_headers(key),
            json={
                "artifactId": str(outcome_response.json()["artifact"]["id"]),
                "expectedArtifactDigest": str(
                    outcome_response.json()["artifact"]["digest"]
                ),
                "decision": "ACCEPT",
            },
        )
        assert h2_response.status_code == 200, h2_response.text
        s7_response = _advance(client, key, h2_response.json()["run"], step="h1-s7")
        assert s7_response.status_code == 200, s7_response.text
        assert s7_response.json()["artifact"]["body"]["status"] == "DRAFT"
        h3_response = client.post(
            f"{_runs_url(key)}/{run_id}/h3/decisions",
            headers=_reviewer_headers(key),
            json={
                "artifactId": str(s7_response.json()["artifact"]["id"]),
                "expectedArtifactDigest": str(
                    s7_response.json()["artifact"]["digest"]
                ),
                "decision": "ACCEPT",
            },
        )
        assert h3_response.status_code == 200, h3_response.text
        assert h3_response.json()["memoryDeferred"] is True
        assert (
            _count(
                seeded,
                "SELECT count(*) FROM products.deliveries WHERE customer_id = :c",
                {"c": SPEC_IDS[key]["customer"]},
            )
            == 0
        )
        assert _count(seeded, "SELECT count(*) FROM memory.records") == 0
        assert (
            _count(
                seeded,
                "SELECT count(*) FROM products.products "
                "WHERE product_type = 'HUNT_REPORT'",
            )
            == 1
        )
        s2_last = next(
            artifact
            for artifact in reversed(_timeline(client, key, run_id)["artifacts"])
            if artifact["artifactType"] == "HYPOTHESIS_PROPOSAL"
        )
        proposal = parse_hypothesis_batch(s2_last).proposals[0]
        draft = proposal.model_dump(mode="json")

    now = datetime.now(UTC)
    low = assess_proposal(
        draft,
        report_text=fixture["report"]["summary"],
        report_revision_id=uuid.UUID(str(imported["reportRevisionId"])),
        report_digest=str(imported["contentDigest"]),
        allowed_techniques=(SCHEDULED_TECHNIQUE,),
        profile_revision_id=SPEC_IDS[key]["profile"],
        profile_digest=PROFILE_DIGEST,
        inventory_content=INVENTORY_CONTENT["FULL"],
        inventory_revision_id=SPEC_IDS[key]["inventory"],
        inventory_digest=INVENTORY_DIGESTS["FULL"],
        ledger_rows=[],
        now=now,
        model_score_audit=0,
    )
    high = assess_proposal(
        draft,
        report_text=fixture["report"]["summary"],
        report_revision_id=uuid.UUID(str(imported["reportRevisionId"])),
        report_digest=str(imported["contentDigest"]),
        allowed_techniques=(SCHEDULED_TECHNIQUE,),
        profile_revision_id=SPEC_IDS[key]["profile"],
        profile_digest=PROFILE_DIGEST,
        inventory_content=INVENTORY_CONTENT["FULL"],
        inventory_revision_id=SPEC_IDS[key]["inventory"],
        inventory_digest=INVENTORY_DIGESTS["FULL"],
        ledger_rows=[],
        now=now,
        model_score_audit=100,
    )
    assert (low.score.value, low.score.band) == (high.score.value, high.score.band)
    assert low.modelScoreAudit == 0 and high.modelScoreAudit == 100
    assert low.quality.status == high.quality.status == "PASS"
    assert (
        score_assessment(low.coverage, low.novelty, model_score_audit=100).value
        == low.score.value
    )
    assert Decimal("45.38") == (
        Decimal(55)
        * (Decimal("0.30") + Decimal("0.70") * Decimal(3) / Decimal(4))
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
