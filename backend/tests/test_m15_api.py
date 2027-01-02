"""M15-07: the multi-agent analyst API surface and its additive contract.

The pure cases need no database and open no socket: they prove the OpenAPI
contract stayed additive versus the golden `b659fe1` and that no forbidden verb,
path or field entered it. The database cases run against the real test database
at head `0051` and are skipped when `TEST_DATABASE_URL(_MIGRATOR)` are unset;
that skip is a truthful PARTIAL, never a pass.
"""

from __future__ import annotations

import inspect
import json
import os
import subprocess
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.config import AppEnv
from app.core.errors import ForbiddenError
from app.integrations.vault_writer import InMemoryVaultWriter
from app.main import create_app
from app.modules.agents.workers import BudgetLimits
from app.modules.harness.policy_gate import (
    EXTERNAL_EXECUTE_TOOLS_V1,
    HUMAN_ONLY_TOOLS_V1,
)
from app.modules.multiagent.tool_broker import ToolBroker
from app.modules.multiagent.tool_schemas import TOOL_NAMES, ToolCallRequest
from tests.conftest import build_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = REPO_ROOT / "contracts" / "analyst" / "openapi.json"
ADDITIVE_SCRIPT = REPO_ROOT / "scripts" / "check-openapi-additive.mjs"
GOLDEN = "b659fe1"
BASE = "/api/analyst/v1"
HEAD_REVISION = "0051"

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

ORG_A = uuid.UUID("00000000-0000-4000-8000-00000015a0a1")
ORG_B = uuid.UUID("00000000-0000-4000-8000-00000015a0b1")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-00000015a1a1")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-00000015a2a1")
SELF_A = uuid.UUID("00000000-0000-4000-8000-00000015a3a1")
DEF_A = uuid.UUID("00000000-0000-4000-8000-00000015ada1")
REPORT_A = uuid.UUID("00000000-0000-4000-8000-00000015a4a1")
REVISION_A = uuid.UUID("00000000-0000-4000-8000-00000015a4b1")
MATCH_A = uuid.UUID("00000000-0000-4000-8000-00000015a4c1")
MATCH_REV_A = uuid.UUID("00000000-0000-4000-8000-00000015a4c2")
INVENTORY_REV = uuid.UUID("00000000-0000-4000-8000-00000015a4d1")
PIR_REV = uuid.UUID("00000000-0000-4000-8000-00000015a4e1")
REPORT_DIGEST = "1" * 64
INVENTORY_DIGEST = "2" * 64
PIR_DIGEST = "3" * 64

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set (PARTIAL)",
)

MULTIAGENT_PATHS = {
    f"{BASE}/customers/{{customer_id}}/multiagent/profiles": {"post", "get"},
    f"{BASE}/customers/{{customer_id}}/multiagent/profiles/{{profile_id}}:decide": {
        "post"
    },
    f"{BASE}/customers/{{customer_id}}/multiagent/provider-keys": {"post", "get"},
    f"{BASE}/customers/{{customer_id}}/multiagent/tools": {"get"},
    f"{BASE}/customers/{{customer_id}}/multiagent/runs": {"post"},
    f"{BASE}/customers/{{customer_id}}/multiagent/runs/{{run_id}}": {"get"},
    f"{BASE}/customers/{{customer_id}}/multiagent/runs/{{run_id}}/stream": {"get"},
    f"{BASE}/customers/{{customer_id}}/multiagent/runs/{{run_id}}:promote": {"post"},
    f"{BASE}/customers/{{customer_id}}/multiagent/memory": {"get"},
}
MULTIAGENT_OPERATIONS = sum(len(verbs) for verbs in MULTIAGENT_PATHS.values())

GLOBALLY_FORBIDDEN_PROPERTY_NAMES = {
    "api_key",
    "api_key_ref",
    "rawError",
    "raw_error",
    "prompt",
    "reportBody",
    "report_body",
    "report_digest",
    "input_digest",
}


def _snapshot() -> dict[str, Any]:
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def _property_names(node: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            names.update(properties)
        for value in node.values():
            names |= _property_names(value)
    elif isinstance(node, list):
        for value in node:
            names |= _property_names(value)
    return names


def _refs(node: Any) -> set[str]:
    refs: set[str] = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            refs.add(ref.rsplit("/", 1)[-1])
        for value in node.values():
            refs |= _refs(value)
    elif isinstance(node, list):
        for value in node:
            refs |= _refs(value)
    return refs


def _response_property_names(snapshot: dict[str, Any]) -> set[str]:
    """Every property reachable from a multiagent operation's responses."""
    schemas = snapshot["components"]["schemas"]
    pending: set[str] = set()
    for path, operations in snapshot["paths"].items():
        if "/multiagent/" not in path:
            continue
        for operation in operations.values():
            pending |= _refs(operation.get("responses", {}))
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name in seen or name not in schemas:
            continue
        seen.add(name)
        pending |= _refs(schemas[name])
    names: set[str] = set()
    for name in seen:
        names |= _property_names(schemas[name])
    return names


def test_openapi_additive_golden_subset() -> None:
    """AC1: the guard script finds no change to any existing path or schema."""
    result = subprocess.run(
        ["node", str(ADDITIVE_SCRIPT), "--base", GOLDEN],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["violations"] == []
    assert report["existing_paths"] == 127
    assert report["existing_schemas"] == 218
    assert set(report["added_paths"]) == set(MULTIAGENT_PATHS)


def test_multiagent_paths_and_operations() -> None:
    """AC1: exactly 9 new paths carrying the 11 section-6.2 operations."""
    paths = _snapshot()["paths"]
    for path, verbs in MULTIAGENT_PATHS.items():
        assert path in paths, path
        assert set(paths[path]) == verbs, path
    assert MULTIAGENT_OPERATIONS == 11
    assert not any(path.startswith("/api/operator") for path in paths)


def test_forbidden_routes_and_fields_are_absent() -> None:
    """AC4/AC3: no execute/siem path, no mutating verb, no raw field in a response."""
    snapshot = _snapshot()
    for path, operations in snapshot["paths"].items():
        assert ":execute" not in path
        assert "/siem/" not in path
        if "/multiagent/" in path:
            assert not path.endswith(":approve")
            assert set(operations) <= {"get", "post"}, path
    names = _property_names(snapshot)
    assert not (names & GLOBALLY_FORBIDDEN_PROPERTY_NAMES)
    # `apiKey` is a legitimate write-only input on ProviderKeyIn; the raw secret
    # may never appear in any response reachable from a multiagent operation
    # (the write returns only the safe `apiKeyRef` + `keyMask`).
    response_names = _response_property_names(snapshot)
    assert "apiKey" not in response_names
    key_in = snapshot["components"]["schemas"]["ProviderKeyIn"]["properties"]["apiKey"]
    assert key_in["writeOnly"] is True
    assert set(snapshot["components"]["schemas"]["ProviderKeyOut"]["properties"]) == {
        "apiKeyRef",
        "keyMask",
    }
    # The operator-only property name `budget` must never enter the analyst
    # contract; the run budget is exposed as `budgetLimits`.
    assert "budget" not in names
    assert "budgetLimits" in names


def test_routes_registered_exactly_once() -> None:
    raw = SNAPSHOT.read_text(encoding="utf-8")
    for path in MULTIAGENT_PATHS:
        assert raw.count(f'"{path}":') == 1, path


def test_tool_catalog_is_the_closed_five() -> None:
    """AC4: the catalog lists the five safe tools and never a denied class."""
    assert set(TOOL_NAMES) == {
        "extract_ttps",
        "map_to_attck",
        "check_telemetry_coverage",
        "draft_aql",
        "find_chokepoints",
    }
    assert not (set(TOOL_NAMES) & (HUMAN_ONLY_TOOLS_V1 | EXTERNAL_EXECUTE_TOOLS_V1))
    assert HUMAN_ONLY_TOOLS_V1 and EXTERNAL_EXECUTE_TOOLS_V1


def test_external_execute_and_human_only_are_403() -> None:
    """AC4: a denied tool class is a 403 (ForbiddenError) at the broker."""
    broker = ToolBroker()
    external = ToolCallRequest(
        tool="extract_ttps",
        args={"text": "T1059", "siem.execute_query": True},
        customerId=ORG_A,
    )
    with pytest.raises(ForbiddenError):
        broker.execute(external, role_specialty="soc_lead")
    human = ToolCallRequest(
        tool="extract_ttps", args={"text": "T1059", "approve": True}, customerId=ORG_A
    )
    with pytest.raises(ForbiddenError):
        broker.execute(human, role_specialty="soc_lead")


def test_new_models_are_closed_and_outputs_are_frozen() -> None:
    from app.interfaces.analyst_api import multiagent_routes as routes

    outputs = (
        routes.AgentProfileOut,
        routes.CandidateRunOut,
        routes.CandidateOut,
        routes.CandidateRunDetailOut,
        routes.ModelCallSummaryOut,
        routes.PromotionOut,
        routes.AgentMemoryOut,
        routes.ToolDescriptor,
        routes.ProviderKeyEntry,
        routes.ProviderKeysOut,
    )
    for model in (*outputs, routes.ProfileDecisionIn, routes.CandidateRunIn, routes.PromoteIn):
        assert model.model_config.get("extra") == "forbid", model.__name__
    for model in outputs:
        assert model.model_config.get("frozen") is True, model.__name__
    assert set(routes.PromotionOut.model_fields) == {
        "artifactId",
        "artifactDigest",
        "promotedCount",
        "rejected",
    }


def test_promote_is_not_an_h1_decision() -> None:
    """AC: promotion seals an S2 artifact; it writes no H1 and calls no SIEM."""
    from app.interfaces.analyst_api import multiagent_routes as routes

    paths = [route.path for route in routes.router.routes]
    assert not any("/siem" in path for path in paths)
    assert not any(":execute" in path for path in paths)
    assert not any("h1" in path.lower() for path in paths)
    assert "promote_candidates" in inspect.getsource(routes)


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


_GUARDED_TABLES = (
    "multiagent.agent_memory",
    "multiagent.worker_tasks",
    "multiagent.hypothesis_candidates",
    "multiagent.model_calls",
    "multiagent.consolidations",
    "multiagent.candidate_runs",
    "multiagent.agent_profiles",
    "multiagent.provider_keys",
    "governance.audit_events",
    "agents.agent_definitions",
    "identity.customer_access",
    "identity.user_roles",
    "identity.users",
    "customers.organizations",
    "intelligence.report_revisions",
    "customers.inventory_revisions",
    "customers.pir_revisions",
    "relevance.match_revisions",
)


def _toggle(connection: Any, *, enable: bool) -> None:
    action = "ENABLE" if enable else "DISABLE"
    for table in _GUARDED_TABLES:
        if (
            connection.execute(text(f"SELECT to_regclass('{table}')")).scalar_one()
            is None
        ):
            continue
        connection.execute(text(f"ALTER TABLE {table} {action} TRIGGER USER"))


def _purge(engine: Engine) -> None:
    with engine.begin() as connection:
        _toggle(connection, enable=False)
        for table in (
            "multiagent.agent_memory",
            "multiagent.worker_tasks",
            "multiagent.hypothesis_candidates",
            "multiagent.model_calls",
            "multiagent.consolidations",
            "multiagent.candidate_runs",
            "multiagent.agent_profiles",
            "multiagent.provider_keys",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": ORG_A, "b": ORG_B},
            )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "OR object_type IN ('agent_profile', 'provider_key')"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM agents.agent_definitions WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        for statement in (
            "DELETE FROM relevance.match_revisions WHERE customer_id IN (:a, :b)",
            "DELETE FROM relevance.matches WHERE customer_id IN (:a, :b)",
            "DELETE FROM customers.inventory_revisions WHERE customer_id IN (:a, :b)",
            "DELETE FROM customers.pir_revisions WHERE customer_id IN (:a, :b)",
            "DELETE FROM intelligence.report_revisions WHERE report_id = :report",
            "DELETE FROM intelligence.reports WHERE id = :report",
        ):
            connection.execute(
                text(statement), {"a": ORG_A, "b": ORG_B, "report": REPORT_A}
            )
    with engine.begin() as connection:
        _toggle(connection, enable=True)
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM identity.customer_access "
                "WHERE customer_id IN (:a, :b) OR user_id = ANY(CAST(:users AS uuid[]))"
            ),
            {"a": ORG_A, "b": ORG_B, "users": _user_ids()},
        )
        connection.execute(
            text("DELETE FROM identity.user_roles WHERE user_id = ANY(CAST(:users AS uuid[]))"),
            {"users": _user_ids()},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = ANY(CAST(:users AS uuid[]))"),
            {"users": _user_ids()},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )


def _user_ids() -> list[str]:
    return [str(ANALYST_A), str(REVIEWER_A), str(SELF_A)]


def _create_user(
    connection: Any, user_id: uuid.UUID, roles: Sequence[str], customer: uuid.UUID
) -> None:
    email = f"m15api-{user_id.hex[-8:]}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :email) ON CONFLICT DO NOTHING"
        ),
        {"id": user_id, "email": email},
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
            "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
            "VALUES (:id, :customer, 'write') ON CONFLICT DO NOTHING"
        ),
        {"id": user_id, "customer": customer},
    )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        _toggle(connection, enable=False)
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M15-07 tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'M15-07 tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar')"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text(
                "INSERT INTO identity.roles (name) VALUES ('ANALYST'), "
                "('REVIEWER'), ('CUSTOMER_STEWARD') ON CONFLICT DO NOTHING"
            )
        )
        _create_user(connection, ANALYST_A, ("ANALYST",), ORG_A)
        _create_user(connection, REVIEWER_A, ("REVIEWER",), ORG_A)
        _create_user(connection, SELF_A, ("ANALYST", "REVIEWER"), ORG_A)
        connection.execute(
            text(
                "INSERT INTO agents.agent_definitions (revision_id, customer_id, "
                "definition_id, version, name, role, system_prompt, skills, model, "
                "tool_allowlist, customer_scope, guardrails, output_schema, status, "
                "created_by) VALUES "
                "(:rev, :a, :def, 1, 'M15-07 definition', 'hypothesis_generator', "
                "'Synthetic M15-07.', '[]'::jsonb, 'synthetic-model', "
                "ARRAY['propose_hypothesis'], :a, '{}'::jsonb, '{}'::jsonb, 'PROPOSED', :analyst)"
            ),
            {"rev": DEF_A, "a": ORG_A, "def": DEF_A, "analyst": ANALYST_A},
        )
        connection.execute(
            text(
                "INSERT INTO governance.audit_events (id, actor_id, action, object_type, "
                "object_id, customer_id, correlation_id, payload) VALUES "
                "(:id, :reviewer, 'AGENT_DEFINITION_APPROVED', 'agent_definition', :def, "
                ":a, '-', jsonb_build_object('version', 1))"
            ),
            {"id": uuid.uuid4(), "reviewer": REVIEWER_A, "def": DEF_A, "a": ORG_A},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) "
                "VALUES (:report, 'feed:m15-07-run') ON CONFLICT DO NOTHING"
            ),
            {"report": REPORT_A},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions (id, report_id, revision_no, "
                "title, summary, affected_platforms, applicability, sectors, geography, "
                "content_digest) VALUES (:rev, :report, 1, 'M15-07 run report', "
                "'Synthetic run report.', ARRAY['windows'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :digest) ON CONFLICT DO NOTHING"
            ),
            {"rev": REVISION_A, "report": REPORT_A, "digest": REPORT_DIGEST},
        )
        connection.execute(
            text(
                "INSERT INTO relevance.matches (id, customer_id, report_id) "
                "VALUES (:match, :a, :report) ON CONFLICT DO NOTHING"
            ),
            {"match": MATCH_A, "a": ORG_A, "report": REPORT_A},
        )
        connection.execute(
            text(
                "INSERT INTO relevance.match_revisions (id, match_id, customer_id, "
                "report_id, report_revision_id, profile_revision_id, revision_no, "
                "rule_version, outcome, rationale, factors, content_digest, actor) "
                "VALUES (:id, :match, :a, :report, :rev, NULL, 1, 'relevance-v1', "
                "'MATCH', 'synthetic M15-07 run match', '[]'::jsonb, :digest, 'system') "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": MATCH_REV_A,
                "match": MATCH_A,
                "a": ORG_A,
                "report": REPORT_A,
                "rev": REVISION_A,
                "digest": REPORT_DIGEST,
            },
        )
        connection.execute(
            text(
                "UPDATE relevance.matches SET current_revision_id = :rev, "
                "effective_revision_id = :rev WHERE id = :match"
            ),
            {"rev": MATCH_REV_A, "match": MATCH_A},
        )
        connection.execute(
            text(
                "INSERT INTO customers.inventory_revisions (id, customer_id, revision_no, "
                "content, content_digest, schema_marker, created_by) VALUES "
                "(:id, :a, 1, '{\"sources\":[]}'::jsonb, :digest, 'synthetic-v1', :analyst) "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "id": INVENTORY_REV,
                "a": ORG_A,
                "digest": INVENTORY_DIGEST,
                "analyst": ANALYST_A,
            },
        )
        connection.execute(
            text(
                "INSERT INTO customers.pir_revisions (id, customer_id, revision_no, "
                "content, content_digest, schema_marker, created_by) VALUES "
                "(:id, :a, 1, '{\"priority\":[]}'::jsonb, :digest, 'synthetic-v1', :analyst) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": PIR_REV, "a": ORG_A, "digest": PIR_DIGEST, "analyst": ANALYST_A},
        )
        _toggle(connection, enable=True)


def _reset_work(engine: Engine, app: Any) -> None:
    app.state.vault_writer = InMemoryVaultWriter()
    with engine.begin() as connection:
        _toggle(connection, enable=False)
        for table in (
            "multiagent.agent_memory",
            "multiagent.worker_tasks",
            "multiagent.hypothesis_candidates",
            "multiagent.model_calls",
            "multiagent.consolidations",
            "multiagent.candidate_runs",
            "multiagent.agent_profiles",
            "multiagent.provider_keys",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": ORG_A, "b": ORG_B},
            )
        connection.execute(
            text(
                "DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b) "
                "AND object_type IN ('agent_profile', 'provider_key')"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        _toggle(connection, enable=True)


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    if _version(migrator) != HEAD_REVISION:
        raise AssertionError(f"test database must be at head {HEAD_REVISION}")
    _purge(migrator)
    _seed(migrator)
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        database_url=RUNTIME_URL,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield {"client": client, "app": app, "migrator": migrator}
    _purge(migrator)
    migrator.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    _reset_work(harness["migrator"], harness["app"])
    return harness


def _headers(user_id: uuid.UUID) -> dict[str, str]:
    return {"X-Dev-User": f"m15api-{user_id.hex[-8:]}@test.local"}


def _create_profile(
    api: dict[str, Any], *, key: uuid.UUID = ANALYST_A, customer: uuid.UUID = ORG_A
) -> dict[str, Any]:
    response = api["client"].post(
        f"{BASE}/customers/{customer}/multiagent/profiles",
        json={
            "name": "M15-07 profile",
            "definitionId": str(DEF_A),
            "definitionVersion": 1,
            "roleSpecialty": "cti_analyst",
            "providerAlias": "in_contour",
            "routingPolicy": {"tier": "primary"},
            "memoryPolicy": {"scope": "TENANT_AGENT", "retainDays": 180},
        },
        headers=_headers(key),
    )
    assert response.status_code == 201, response.text
    return response.json()


@db
def test_profile_create_and_list_round_trip(api: dict[str, Any]) -> None:
    created = _create_profile(api)
    assert created["status"] == "PROPOSED"
    assert created["approvedBy"] is None
    listed = api["client"].get(
        f"{BASE}/customers/{ORG_A}/multiagent/profiles", headers=_headers(ANALYST_A)
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [created["id"]]


@db
def test_create_profile_requires_an_approved_definition(api: dict[str, Any]) -> None:
    response = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/profiles",
        json={
            "name": "M15-07 profile",
            "definitionId": str(DEF_A),
            "definitionVersion": 2,
            "roleSpecialty": "cti_analyst",
            "providerAlias": "in_contour",
            "routingPolicy": {},
            "memoryPolicy": {},
        },
        headers=_headers(ANALYST_A),
    )
    assert response.status_code == 404


@db
def test_decide_requires_reviewer_role(api: dict[str, Any]) -> None:
    created = _create_profile(api)
    response = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/profiles/{created['id']}:decide",
        json={"expectedVersion": 1, "decision": "ACCEPT", "rationale": "ok"},
        headers=_headers(ANALYST_A),
    )
    assert response.status_code == 403


@db
def test_decide_rejects_author_self_review_with_audit(api: dict[str, Any]) -> None:
    created = _create_profile(api, key=SELF_A)
    response = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/profiles/{created['id']}:decide",
        json={"expectedVersion": 1, "decision": "ACCEPT", "rationale": "self"},
        headers=_headers(SELF_A),
    )
    assert response.status_code == 403
    with api["migrator"].connect() as connection:
        count = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events "
                "WHERE object_id = :id AND action = 'AGENT_PROFILE_REVIEW_DENIED'"
            ),
            {"id": created["id"]},
        ).scalar_one()
    assert count == 1


@db
def test_decide_cas_and_approval(api: dict[str, Any]) -> None:
    created = _create_profile(api)
    stale = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/profiles/{created['id']}:decide",
        json={"expectedVersion": 2, "decision": "ACCEPT", "rationale": "stale"},
        headers=_headers(REVIEWER_A),
    )
    assert stale.status_code == 409
    approved = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/profiles/{created['id']}:decide",
        json={"expectedVersion": 1, "decision": "ACCEPT", "rationale": "ok"},
        headers=_headers(REVIEWER_A),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"
    assert approved.json()["approvedBy"] == str(REVIEWER_A)
    repeat = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/profiles/{created['id']}:decide",
        json={"expectedVersion": 1, "decision": "REJECT", "rationale": "again"},
        headers=_headers(REVIEWER_A),
    )
    assert repeat.status_code == 409


@db
def test_cross_tenant_access_is_denied(api: dict[str, Any]) -> None:
    response = api["client"].get(
        f"{BASE}/customers/{ORG_B}/multiagent/profiles", headers=_headers(ANALYST_A)
    )
    assert response.status_code == 404


@db
def test_provider_key_never_returns_the_value(api: dict[str, Any]) -> None:
    secret = "sk-live-should-never-leak-0001"
    written = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/provider-keys",
        json={"providerAlias": "in_contour", "apiKey": secret},
        headers=_headers(ANALYST_A),
    )
    assert written.status_code == 201, written.text
    body = written.json()
    assert set(body) == {"apiKeyRef", "keyMask"}
    assert secret not in written.text
    assert body["apiKeyRef"].startswith("vault://")
    read = api["client"].get(
        f"{BASE}/customers/{ORG_A}/multiagent/provider-keys",
        headers=_headers(ANALYST_A),
    )
    assert read.status_code == 200, read.text
    payload = read.json()
    assert set(payload) == {"customerId", "userId", "entries"}
    entry = payload["entries"][0]
    assert set(entry) == {"providerAlias", "apiKeyRefPresent", "keyMask"}
    assert entry["apiKeyRefPresent"] is True
    assert secret not in read.text


@db
def test_provider_key_requires_a_vault(api: dict[str, Any]) -> None:
    api["app"].state.vault_writer = None
    response = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/provider-keys",
        json={"providerAlias": "in_contour", "apiKey": "sk-live-000000000002"},
        headers=_headers(ANALYST_A),
    )
    assert response.status_code == 503


@db
def test_tools_endpoint_lists_the_closed_catalog(api: dict[str, Any]) -> None:
    response = api["client"].get(
        f"{BASE}/customers/{ORG_A}/multiagent/tools", headers=_headers(ANALYST_A)
    )
    assert response.status_code == 200, response.text
    tools = response.json()
    assert [tool["name"] for tool in tools] == list(TOOL_NAMES)
    for tool in tools:
        assert tool["catalogVersion"] == "chokepoints-v1"
        assert tool["argumentSchema"]["additionalProperties"] is False


@db
def test_runs_are_disabled_by_default_and_fenced(api: dict[str, Any], monkeypatch: Any) -> None:
    body = {
        "reportRevisionId": str(uuid.uuid4()),
        "inventoryRevisionId": str(uuid.uuid4()),
        "pirRevisionId": str(uuid.uuid4()),
        "profileIds": [str(uuid.uuid4())],
        "budgetLimits": BudgetLimits(
            maxTokens=1000, maxCost=1.0, maxToolCalls=4, maxDurationSeconds=60
        ).model_dump(),
    }
    disabled = api["client"].post(
        f"{BASE}/customers/{ORG_A}/multiagent/runs",
        json=body,
        headers=_headers(ANALYST_A),
    )
    assert disabled.status_code == 503
    monkeypatch.setenv("HARNESS_HYPOTHESIS_MULTIAGENT", "1")
    fenced = api["client"].post(
        f"{BASE}/customers/{ORG_B}/multiagent/runs",
        json=body,
        headers=_headers(ANALYST_A),
    )
    assert fenced.status_code == 404


@db
def test_run_and_memory_reads_are_fenced(api: dict[str, Any]) -> None:
    missing = api["client"].get(
        f"{BASE}/customers/{ORG_A}/multiagent/runs/{uuid.uuid4()}",
        headers=_headers(ANALYST_A),
    )
    assert missing.status_code == 404
    memory = api["client"].get(
        f"{BASE}/customers/{ORG_A}/multiagent/memory",
        params={"profileId": str(uuid.uuid4()), "profileVersion": 1},
        headers=_headers(ANALYST_A),
    )
    assert memory.status_code == 200, memory.text
    assert memory.json() == []


def _run_body(profile_ids: Sequence[uuid.UUID]) -> dict[str, Any]:
    return {
        "reportRevisionId": str(REVISION_A),
        "inventoryRevisionId": str(INVENTORY_REV),
        "pirRevisionId": str(PIR_REV),
        "profileIds": [str(profile_id) for profile_id in profile_ids],
        "budgetLimits": BudgetLimits(
            maxTokens=1000, maxCost=1.0, maxToolCalls=4, maxDurationSeconds=60
        ).model_dump(),
    }


@db
def test_run_persists_the_requested_profiles_and_keys_idempotency(
    api: dict[str, Any], monkeypatch: Any
) -> None:
    """P2-1: the requested profiles are persisted, echoed and part of the key.

    A run created with ``profileIds=[P1]`` keeps ``[P1]`` in its routing snapshot
    and is returned again for the same selection, but the same pinned revisions
    with ``[P2]`` is a distinct run: the choice is never silently dropped.
    """
    monkeypatch.setenv("HARNESS_HYPOTHESIS_MULTIAGENT", "1")
    first = _create_profile(api)
    second = _create_profile(api)
    runs = f"{BASE}/customers/{ORG_A}/multiagent/runs"

    created = api["client"].post(
        runs, json=_run_body([uuid.UUID(first["id"])]), headers=_headers(ANALYST_A)
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]

    detail = api["client"].get(f"{runs}/{run_id}", headers=_headers(ANALYST_A))
    assert detail.status_code == 200, detail.text
    assert detail.json()["routingSnapshot"] == {"requestedProfileIds": [first["id"]]}

    repeat = api["client"].post(
        runs, json=_run_body([uuid.UUID(first["id"])]), headers=_headers(ANALYST_A)
    )
    assert repeat.status_code == 201, repeat.text
    assert repeat.json()["id"] == run_id

    other = api["client"].post(
        runs, json=_run_body([uuid.UUID(second["id"])]), headers=_headers(ANALYST_A)
    )
    assert other.status_code == 201, other.text
    assert other.json()["id"] != run_id

    still = api["client"].get(f"{runs}/{run_id}", headers=_headers(ANALYST_A))
    assert still.json()["routingSnapshot"] == {"requestedProfileIds": [first["id"]]}
