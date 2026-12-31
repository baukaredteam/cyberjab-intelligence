"""M13 H-06 feedback triage: DRAFT -> TRIAGED, append-only rows, audit, SLA."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ConflictError, ValidationError
from app.interfaces.analyst_api.delivery_routes import (
    FeedbackOut,
    FeedbackTriageRequest,
)
from app.main import create_app
from app.modules.identity.scope import apply_identity_scope
from app.modules.products import delivery as delivery_service
from app.modules.products import feedback as feedback_service
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"
REPO_ROOT = Path(__file__).resolve().parents[2]
OPENAPI_PATH = REPO_ROOT / "contracts" / "analyst" / "openapi.json"
GENERATED_TS_PATH = REPO_ROOT / "apps" / "analyst-web" / "src" / "api" / "generated.ts"

ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
REVIEWER = {"X-Dev-User": "reviewer@cyberjab.local"}
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}

FEEDBACK_KEYS = {
    "id",
    "delivery_id",
    "status",
    "due_at",
    "occurred_at",
    "verdict",
    "triaged_at",
    "triaged_by",
}
TRIAGE_PAYLOAD_KEYS = {"feedback_id", "delivery_id", "verdict"}

_CREATED_FEEDBACK_IDS: list[str] = []

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def triage_url(feedback_id: str) -> str:
    return f"{BASE}/feedback/{feedback_id}/triage"


def _me(client: TestClient, headers: dict[str, str]) -> str:
    return str(client.get(f"{BASE}/me", headers=headers).json()["id"])


def _org_id(client: TestClient, name: str) -> str:
    rows = client.get(f"{BASE}/customers", headers=ANALYST).json()
    return str(next(row["id"] for row in rows if row["name"] == name))


def _fresh_match(org_id: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Clone a well-formed MATCH revision; return the new revision and its match."""
    assert MIGRATOR_URL
    org = uuid.UUID(org_id)
    engine = create_engine(MIGRATOR_URL)
    revision_id = uuid.uuid4()
    digest = hashlib.sha256(revision_id.bytes).hexdigest()
    try:
        with engine.begin() as connection:
            current = connection.execute(
                text(
                    "SELECT mr.id, mr.match_id "
                    "FROM relevance.match_revisions mr "
                    "JOIN relevance.matches m ON m.id = mr.match_id "
                    "WHERE m.customer_id = :org AND mr.outcome = 'MATCH' "
                    "AND mr.factors <> '[]'::jsonb "
                    "ORDER BY mr.created_at DESC, mr.revision_no DESC LIMIT 1"
                ),
                {"org": org},
            ).one()
            next_no = int(
                connection.execute(
                    text(
                        "SELECT coalesce(max(revision_no), 0) + 1 "
                        "FROM relevance.match_revisions WHERE match_id = :match"
                    ),
                    {"match": current[1]},
                ).scalar_one()
            )
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions "
                    "(id, match_id, customer_id, report_id, report_revision_id, "
                    "profile_revision_id, pir_revision_id, inventory_revision_id, "
                    "overrides_revision_id, revision_no, rule_version, outcome, "
                    "rationale, factors, content_digest, actor) "
                    "SELECT :new_id, match_id, customer_id, report_id, "
                    "report_revision_id, profile_revision_id, pir_revision_id, "
                    "inventory_revision_id, overrides_revision_id, :revision_no, "
                    "rule_version, outcome, rationale, factors, :digest, 'system' "
                    "FROM relevance.match_revisions WHERE id = :current"
                ),
                {
                    "new_id": revision_id,
                    "revision_no": next_no,
                    "digest": digest,
                    "current": current[0],
                },
            )
            connection.execute(
                text(
                    "UPDATE relevance.matches SET current_revision_id = :revision, "
                    "effective_revision_id = :revision WHERE id = :match"
                ),
                {"revision": revision_id, "match": current[1]},
            )
    finally:
        engine.dispose()
    return revision_id, uuid.UUID(str(current[1]))


def _approved_analysis(
    client: TestClient, organization: str = "Northwind Aviation"
) -> dict[str, str]:
    org_id = _org_id(client, organization)
    match_revision_id, match_id = _fresh_match(org_id)
    started = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": str(match_revision_id),
            "title": "Triage flow",
            "statement": "Initial",
            "rationale": "Initial",
        },
        headers=ANALYST,
    ).json()
    edited = client.patch(
        f"{BASE}/analyses/{started['id']}/hypothesis",
        json={
            "expected_revision": started["hypothesis"]["current_revision"]["revision_no"],
            "statement": f"Triage hypothesis {uuid.uuid4()}",
            "rationale": "Rationale",
            "alternatives": "Alternative",
            "criteria": "Criterion",
        },
        headers=ANALYST,
    ).json()
    revision = edited["hypothesis"]["current_revision"]
    submitted = client.post(
        f"{BASE}/analyses/{started['id']}/submit",
        json={"expected_revision": revision["revision_no"]},
        headers=ANALYST,
    )
    assert submitted.status_code == 200, submitted.text
    approved = client.post(
        f"{BASE}/analyses/{started['id']}/review-decisions",
        json={
            "revision_id": revision["id"],
            "decision": "APPROVE",
            "rationale": "Approved for delivery",
        },
        headers=REVIEWER,
    )
    assert approved.status_code == 200, approved.text
    return {
        "analysis_id": str(started["id"]),
        "revision_id": str(revision["id"]),
        "org_id": org_id,
        "match_id": str(match_id),
    }


def _product(
    client: TestClient,
    analysis_id: str,
    *,
    title: str = "Triage draft",
    drafter: dict[str, str] = ANALYST,
) -> dict[str, Any]:
    created = client.post(
        f"{BASE}/products",
        json={"analysis_id": analysis_id, "title": title, "body": "Synthetic body."},
        headers=drafter,
    )
    assert created.status_code == 200, created.text
    body: dict[str, Any] = created.json()
    return body


def _revision_id(product: dict[str, Any]) -> str:
    revision = product["current_revision"]
    assert isinstance(revision, dict)
    return str(revision["id"])


def _export(client: TestClient, product: dict[str, Any]) -> dict[str, Any]:
    revision = _revision_id(product)
    exported = client.post(
        f"{BASE}/products/{product['id']}/exports",
        json={
            "revision_id": revision,
            "expected_revision_id": revision,
            "format": "md",
        },
        headers=REVIEWER,
    )
    assert exported.status_code == 200, exported.text
    body: dict[str, Any] = exported.json()
    return body


def _deliver(
    client: TestClient,
    product: dict[str, Any],
    export_id: str,
    *,
    actor_id: str | None = None,
    headers: dict[str, str] = REVIEWER,
    note: str | None = None,
) -> Any:
    revision = _revision_id(product)
    body: dict[str, object] = {
        "revision_id": revision,
        "export_id": export_id,
        "actor_id": actor_id or _me(client, headers),
        "expected_revision_id": revision,
    }
    if note is not None:
        body["note"] = note
    return client.post(
        f"{BASE}/products/{product['id']}/deliveries", json=body, headers=headers
    )


def _draft_feedback(
    client: TestClient, organization: str = "Northwind Aviation"
) -> dict[str, Any]:
    submitted = _approved_analysis(client, organization)
    product = _product(client, submitted["analysis_id"])
    export = _export(client, product)
    created = _deliver(
        client, product, str(export["id"]), actor_id=_me(client, REVIEWER)
    )
    assert created.status_code == 201, created.text
    body = created.json()
    feedback_id = str(body["feedback"]["id"])
    _CREATED_FEEDBACK_IDS.append(feedback_id)
    return {
        "org_id": submitted["org_id"],
        "match_id": submitted["match_id"],
        "product": product,
        "product_id": str(product["id"]),
        "revision_id": _revision_id(product),
        "export_id": str(export["id"]),
        "delivery_id": str(body["id"]),
        "feedback_id": feedback_id,
        "delivery": body,
        "feedback": body["feedback"],
    }


def _worker_app() -> Any:
    return create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )


def _scalar(
    engine: Engine, sql: str, params: dict[str, object] | None = None
) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params or {}).scalar_one()


def _rows(
    engine: Engine, sql: str, params: dict[str, object] | None = None
) -> list[tuple[Any, ...]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(sql), params or {}).all()]


def _mappings(
    engine: Engine, sql: str, params: dict[str, object] | None = None
) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [
            dict(row)
            for row in connection.execute(text(sql), params or {}).mappings().all()
        ]


def _triage_rows(engine: Engine, feedback_id: str) -> list[dict[str, Any]]:
    return _mappings(
        engine,
        "SELECT id, customer_id, feedback_id, verdict, note, actor_id, created_at "
        "FROM products.feedback_triage WHERE feedback_id = :fid "
        "ORDER BY created_at",
        {"fid": feedback_id},
    )


def _triage_events(engine: Engine, feedback_id: str) -> list[dict[str, Any]]:
    return _mappings(
        engine,
        "SELECT actor_id, action, object_type, object_id, revision_id, "
        "customer_id, payload, occurred_at FROM governance.audit_events "
        "WHERE action = 'product.feedback.triaged' "
        "AND payload ->> 'feedback_id' = :fid ORDER BY occurred_at, id",
        {"fid": feedback_id},
    )


def _sqlstate(
    url: str,
    sql: str,
    params: dict[str, object],
    *,
    customer_ids: str | None = None,
    user_id: str | None = None,
) -> str:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                if customer_ids is not None:
                    connection.execute(
                        text("SELECT set_config('app.customer_ids', :ids, true)"),
                        {"ids": customer_ids},
                    )
                if user_id is not None:
                    connection.execute(
                        text("SELECT set_config('app.user_id', :id, true)"),
                        {"id": user_id},
                    )
                connection.execute(text(sql), params)
            except DBAPIError as error:
                transaction.rollback()
                return str(getattr(error.orig, "sqlstate", "") or error.orig)
            transaction.rollback()
    finally:
        engine.dispose()
    raise AssertionError(f"expected a denial for: {sql}")


def _select_as_app(
    runtime_engine: Engine,
    sql: str,
    params: dict[str, object],
    *,
    customer_ids: str,
    user_id: str,
) -> list[tuple[Any, ...]]:
    with runtime_engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": customer_ids},
        )
        connection.execute(
            text("SELECT set_config('app.user_id', :id, true)"),
            {"id": user_id},
        )
        return [tuple(row) for row in connection.execute(text(sql), params).all()]


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert RUNTIME_URL
    app = create_app(
        build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def runtime_engine() -> Iterator[Engine]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="module", autouse=True)
def _cleanup_feedback_triage() -> Iterator[None]:
    try:
        yield
    finally:
        if _CREATED_FEEDBACK_IDS and MIGRATOR_URL:
            tracked = list(_CREATED_FEEDBACK_IDS)
            migrator_engine = create_engine(MIGRATOR_URL)
            try:
                with migrator_engine.begin() as connection:
                    connection.execute(
                        text(
                            "ALTER TABLE products.feedback_triage DISABLE TRIGGER "
                            "trg_products_feedback_triage_immutable"
                        )
                    )
                    connection.execute(
                        text(
                            "DELETE FROM products.feedback_triage "
                            "WHERE feedback_id = ANY(CAST(:ids AS uuid[]))"
                        ),
                        {"ids": tracked},
                    )
                    connection.execute(
                        text(
                            "ALTER TABLE products.feedback_triage ENABLE TRIGGER "
                            "trg_products_feedback_triage_immutable"
                        )
                    )
                remaining = _scalar(
                    migrator_engine,
                    "SELECT count(*) FROM products.feedback_triage "
                    "WHERE feedback_id = ANY(CAST(:ids AS uuid[]))",
                    {"ids": tracked},
                )
                _CREATED_FEEDBACK_IDS.clear()
                assert remaining == 0
            finally:
                migrator_engine.dispose()


def test_constants_and_dto_contracts_stay_strict() -> None:
    assert feedback_service.TRIAGE_VERDICTS == (
        "USEFUL",
        "NOT_USEFUL",
        "NEEDS_FOLLOWUP",
    )
    assert feedback_service.STATUS_TRIAGED == "TRIAGED"

    now = datetime.now(UTC)
    draft = FeedbackOut(
        id=uuid.uuid4(),
        delivery_id=uuid.uuid4(),
        status="DRAFT",
        due_at=now,
        occurred_at=now,
    )
    assert draft.verdict is None
    assert draft.triaged_at is None
    assert draft.triaged_by is None
    with pytest.raises(PydanticValidationError):
        FeedbackOut.model_validate(
            {
                **draft.model_dump(),
                "status": "OTHER",
            }
        )
    with pytest.raises(PydanticValidationError):
        FeedbackOut.model_validate({**draft.model_dump(), "note": "not in DTO"})

    parsed = FeedbackTriageRequest(verdict="USEFUL", note="x" * 2000)
    assert parsed.note is not None and len(parsed.note) == 2000
    assert FeedbackTriageRequest(verdict="NEEDS_FOLLOWUP").note is None
    invalid_payloads: list[dict[str, Any]] = [
        {},
        {"verdict": "MAYBE"},
        {"verdict": "useful"},
        {"verdict": "USEFUL", "note": "x" * 2001},
        {"verdict": "USEFUL", "note": {"text": "x"}},
        {"verdict": "USEFUL", "actor_id": str(uuid.uuid4())},
        {"verdict": "USEFUL", "status": "TRIAGED"},
        {"verdict": "USEFUL", "feedback_id": str(uuid.uuid4())},
    ]
    for payload in invalid_payloads:
        with pytest.raises(PydanticValidationError):
            FeedbackTriageRequest.model_validate(payload)


def test_service_and_routes_have_zero_network_llm_or_relevance_imports() -> None:
    backend = REPO_ROOT / "backend"
    paths = (
        backend / "app" / "modules" / "products" / "feedback.py",
        backend / "app" / "modules" / "products" / "delivery.py",
        backend / "app" / "interfaces" / "analyst_api" / "delivery_routes.py",
    )
    forbidden_roots = {
        "httpx",
        "requests",
        "urllib",
        "urllib3",
        "aiohttp",
        "socket",
        "http",
        "openai",
        "anthropic",
        "langchain",
        "litellm",
        "ollama",
        "cohere",
        "boto3",
        "botocore",
        "websockets",
        "paramiko",
        "smtplib",
        "ftplib",
        "xmlrpc",
    }
    forbidden_prefixes = (
        "app.modules.relevance.engine",
        "app.modules.relevance.service",
        "app.modules.harness",
        "app.modules.hunting",
        "app.modules.copilot",
        "app.modules.memory",
        "app.integrations",
    )
    forbidden_calls = {"create_export", "list_exports", "get_export", "complete", "invoke"}
    for path in paths:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_roots, (
                        path.name,
                        alias.name,
                    )
                    assert not alias.name.startswith(forbidden_prefixes), (
                        path.name,
                        alias.name,
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert module.split(".")[0] not in forbidden_roots, (path.name, module)
                assert not module.startswith(forbidden_prefixes), (path.name, module)
                for alias in node.names:
                    full = f"{module}.{alias.name}"
                    assert not full.startswith(forbidden_prefixes), (path.name, full)
            elif isinstance(node, ast.Call):
                func = node.func
                name = (
                    func.id
                    if isinstance(func, ast.Name)
                    else func.attr
                    if isinstance(func, ast.Attribute)
                    else ""
                )
                assert name not in forbidden_calls, (path.name, name)
        for token in (
            "outbox_events",
            "httpx",
            "aiohttp",
            "requests.",
            "urllib",
            "socket",
            "openai",
            "anthropic",
            "langchain",
            "litellm",
            "match_revisions",
            "relevance.matches",
        ):
            assert token not in source, (path.name, token)
    route_source = paths[2].read_text(encoding="utf-8")
    assert '"/feedback/{feedback_id}/triage"' in route_source


def test_openapi_contract_exposes_triage_request_route_and_feedback_fields() -> None:
    document = json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))
    schemas = document["components"]["schemas"]
    assert "/api/operator" not in "\n".join(document["paths"])
    assert not any(path.startswith("/api/operator") for path in document["paths"])

    feedback_out = schemas["FeedbackOut"]
    assert set(feedback_out["properties"]) == FEEDBACK_KEYS
    assert set(feedback_out["required"]) == {
        "id",
        "delivery_id",
        "status",
        "due_at",
        "occurred_at",
    }
    status = feedback_out["properties"]["status"]
    assert status["enum"] == ["DRAFT", "TRIAGED"]
    assert "const" not in status

    verdict = feedback_out["properties"]["verdict"]
    assert verdict.get("default") is None
    verdict_variants = verdict["anyOf"]
    assert {"type": "null"} in verdict_variants
    verdict_types = [variant for variant in verdict_variants if variant != {"type": "null"}]
    assert verdict_types == [
        {"enum": ["USEFUL", "NOT_USEFUL", "NEEDS_FOLLOWUP"], "type": "string"}
    ]

    triaged_at = feedback_out["properties"]["triaged_at"]
    assert triaged_at.get("default") is None
    assert triaged_at["anyOf"] == [
        {"format": "date-time", "type": "string"},
        {"type": "null"},
    ]
    triaged_by = feedback_out["properties"]["triaged_by"]
    assert triaged_by.get("default") is None
    assert triaged_by["anyOf"] == [
        {"format": "uuid", "type": "string"},
        {"type": "null"},
    ]

    request_schema = schemas["FeedbackTriageRequest"]
    assert request_schema["additionalProperties"] is False
    assert set(request_schema["properties"]) == {"verdict", "note"}
    assert request_schema["required"] == ["verdict"]
    assert request_schema["properties"]["verdict"]["enum"] == [
        "USEFUL",
        "NOT_USEFUL",
        "NEEDS_FOLLOWUP",
    ]
    note = request_schema["properties"]["note"]
    assert note.get("default") is None
    assert note["anyOf"] == [{"maxLength": 2000, "type": "string"}, {"type": "null"}]

    path_item = document["paths"]["/api/analyst/v1/feedback/{feedback_id}/triage"]
    operation = path_item["post"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/FeedbackOut"
    }
    assert operation["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/FeedbackTriageRequest"
    }
    parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}
    assert parameters["feedback_id"]["in"] == "path"
    assert parameters["feedback_id"]["required"] is True
    assert parameters["feedback_id"]["schema"]["format"] == "uuid"

    generated = GENERATED_TS_PATH.read_text(encoding="utf-8")
    assert '"/api/analyst/v1/feedback/{feedback_id}/triage": {' in generated
    assert "FeedbackTriageRequest: {" in generated
    assert 'status: "DRAFT" | "TRIAGED";' in generated
    assert 'verdict?: ("USEFUL" | "NOT_USEFUL" | "NEEDS_FOLLOWUP") | null;' in generated
    assert "triaged_at?: string | null;" in generated
    assert "triaged_by?: string | null;" in generated


@db
def test_triage_flow_persists_verdict_audit_and_reflects_in_delivery_history(
    client: TestClient, migrator_engine: Engine, runtime_engine: Engine
) -> None:
    draft = _draft_feedback(client)
    product_id = draft["product_id"]
    fid = draft["feedback_id"]
    did = draft["delivery_id"]
    org = draft["org_id"]
    analyst_id = _me(client, ANALYST)
    reviewer_id = _me(client, REVIEWER)

    listed = client.get(f"{BASE}/products/{product_id}/deliveries", headers=REVIEWER)
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert [row["id"] for row in rows] == [did]
    before = rows[0]["feedback"]
    assert set(before) == FEEDBACK_KEYS
    assert before == {
        "id": fid,
        "delivery_id": did,
        "status": "DRAFT",
        "due_at": draft["feedback"]["due_at"],
        "occurred_at": draft["feedback"]["occurred_at"],
        "verdict": None,
        "triaged_at": None,
        "triaged_by": None,
    }

    repeated_before = _deliver(
        client, draft["product"], draft["export_id"], actor_id=reviewer_id
    )
    assert repeated_before.status_code == 201, repeated_before.text
    assert repeated_before.json()["feedback"] == before

    triaged = client.post(
        triage_url(fid),
        json={"verdict": "USEFUL", "note": "Полезно, клиент подтвердил"},
        headers=ANALYST,
    )
    assert triaged.status_code == 200, triaged.text
    body = triaged.json()
    assert set(body) == FEEDBACK_KEYS
    assert body["id"] == fid
    assert body["delivery_id"] == did
    assert body["status"] == "TRIAGED"
    assert body["verdict"] == "USEFUL"
    assert body["triaged_by"] == analyst_id
    assert body["due_at"] == before["due_at"]
    assert body["occurred_at"] == before["occurred_at"]
    assert body["triaged_at"] is not None
    triaged_at = datetime.fromisoformat(body["triaged_at"])
    assert triaged_at.tzinfo is not None
    assert "note" not in body

    listed_after = client.get(
        f"{BASE}/products/{product_id}/deliveries", headers=ANALYST
    )
    assert listed_after.status_code == 200, listed_after.text
    assert [row["feedback"] for row in listed_after.json()] == [body]

    repeated_after = _deliver(
        client, draft["product"], draft["export_id"], actor_id=reviewer_id
    )
    assert repeated_after.status_code == 201, repeated_after.text
    assert repeated_after.json()["feedback"] == body

    assert (
        _scalar(
            migrator_engine,
            "SELECT status FROM products.feedback_tasks WHERE id = :fid",
            {"fid": fid},
        )
        == "DRAFT"
    )
    triage_rows = _triage_rows(migrator_engine, fid)
    assert len(triage_rows) == 1
    row = triage_rows[0]
    assert row["customer_id"] == uuid.UUID(org)
    assert row["verdict"] == "USEFUL"
    assert row["note"] == "Полезно, клиент подтвердил"
    assert row["actor_id"] == uuid.UUID(analyst_id)
    assert row["created_at"] == triaged_at

    events = _triage_events(migrator_engine, fid)
    assert len(events) == 1
    event = events[0]
    assert event["actor_id"] == uuid.UUID(analyst_id)
    assert event["action"] == "product.feedback.triaged"
    assert event["object_type"] == "product"
    assert event["object_id"] == uuid.UUID(product_id)
    assert event["revision_id"] == uuid.UUID(draft["revision_id"])
    assert event["customer_id"] == uuid.UUID(org)
    assert event["payload"] == {
        "feedback_id": fid,
        "delivery_id": did,
        "verdict": "USEFUL",
    }
    assert event["occurred_at"] == triaged_at


@db
def test_repeat_triage_is_409_without_second_row_or_audit(
    client: TestClient, migrator_engine: Engine
) -> None:
    draft = _draft_feedback(client)
    fid = draft["feedback_id"]
    first = client.post(
        triage_url(fid), json={"verdict": "USEFUL", "note": "first"}, headers=ANALYST
    )
    assert first.status_code == 200, first.text
    rows_before = _triage_rows(migrator_engine, fid)
    events_before = _triage_events(migrator_engine, fid)
    assert len(rows_before) == 1
    assert len(events_before) == 1

    for verdict in ("USEFUL", "NOT_USEFUL"):
        again = client.post(
            triage_url(fid),
            json={"verdict": verdict, "note": "second"},
            headers=ANALYST,
        )
        assert again.status_code == 409, again.text
        error = again.json()
        assert error["code"] == "CONFLICT"
        assert error["message"] == "FEEDBACK_ALREADY_TRIAGED"
        assert error["correlation_id"]

    assert _triage_rows(migrator_engine, fid) == rows_before
    assert _triage_events(migrator_engine, fid) == events_before
    assert rows_before[0]["verdict"] == "USEFUL"
    assert rows_before[0]["note"] == "first"
    assert (
        _scalar(
            migrator_engine,
            "SELECT status FROM products.feedback_tasks WHERE id = :fid",
            {"fid": fid},
        )
        == "DRAFT"
    )


@db
def test_concurrent_triage_inserts_once_and_returns_one_409(
    client: TestClient, migrator_engine: Engine
) -> None:
    draft = _draft_feedback(client)
    fid = draft["feedback_id"]
    barrier = threading.Barrier(2)
    payloads = [
        {"verdict": "USEFUL", "note": "concurrent one"},
        {"verdict": "NOT_USEFUL", "note": "concurrent two"},
    ]

    def send(payload: dict[str, str]) -> tuple[int, dict[str, Any]]:
        with TestClient(_worker_app()) as worker:
            barrier.wait(timeout=30)
            response = worker.post(
                triage_url(fid), json=payload, headers=ANALYST
            )
            return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, payloads))
    assert sorted(status for status, _ in results) == [200, 409], results
    winner = next(body for status, body in results if status == 200)
    loser = next(body for status, body in results if status == 409)
    assert loser["code"] == "CONFLICT"
    assert loser["message"] == "FEEDBACK_ALREADY_TRIAGED"
    assert winner["status"] == "TRIAGED"

    rows = _triage_rows(migrator_engine, fid)
    assert len(rows) == 1
    assert rows[0]["verdict"] == winner["verdict"]
    events = _triage_events(migrator_engine, fid)
    assert len(events) == 1
    assert events[0]["payload"] == {
        "feedback_id": fid,
        "delivery_id": draft["delivery_id"],
        "verdict": winner["verdict"],
    }
    assert events[0]["actor_id"] == uuid.UUID(winner["triaged_by"])


@db
def test_triage_is_hidden_across_tenants_and_missing_uuid_is_404(
    client: TestClient, migrator_engine: Engine, runtime_engine: Engine
) -> None:
    north = _draft_feedback(client, "Northwind Aviation")
    meridian = _draft_feedback(client, "Meridian Fintech")
    assert north["org_id"] != meridian["org_id"]
    analyst_id = _me(client, ANALYST)

    foreign = client.post(
        triage_url(meridian["feedback_id"]),
        json={"verdict": "USEFUL"},
        headers=LIMITED,
    )
    assert foreign.status_code == 404, foreign.text
    assert foreign.json()["code"] == "NOT_FOUND"
    assert _triage_rows(migrator_engine, meridian["feedback_id"]) == []
    assert _triage_events(migrator_engine, meridian["feedback_id"]) == []

    missing = client.post(
        triage_url(str(uuid.uuid4())), json={"verdict": "USEFUL"}, headers=ANALYST
    )
    assert missing.status_code == 404, missing.text
    assert missing.json()["code"] == "NOT_FOUND"

    own = client.post(
        triage_url(north["feedback_id"]),
        json={"verdict": "NEEDS_FOLLOWUP"},
        headers=LIMITED,
    )
    assert own.status_code == 200, own.text
    assert own.json()["triaged_by"] == _me(client, LIMITED)

    row = _triage_rows(migrator_engine, north["feedback_id"])
    assert len(row) == 1
    other_view = _select_as_app(
        runtime_engine,
        "SELECT count(*) FROM products.feedback_triage WHERE feedback_id = :fid",
        {"fid": north["feedback_id"]},
        customer_ids=meridian["org_id"],
        user_id=analyst_id,
    )
    assert other_view == [(0,)]
    own_view = _select_as_app(
        runtime_engine,
        "SELECT count(*) FROM products.feedback_triage WHERE feedback_id = :fid",
        {"fid": north["feedback_id"]},
        customer_ids=north["org_id"],
        user_id=analyst_id,
    )
    assert own_view == [(1,)]
    foreign_delivery = _select_as_app(
        runtime_engine,
        "SELECT count(*) FROM products.authorized_delivery_feed() WHERE id = :did",
        {"did": north["delivery_id"]},
        customer_ids=meridian["org_id"],
        user_id=analyst_id,
    )
    assert foreign_delivery == [(0,)]
    foreign_feedback = _select_as_app(
        runtime_engine,
        "SELECT count(*) FROM products.authorized_feedback_feed() WHERE id = :fid",
        {"fid": north["feedback_id"]},
        customer_ids=meridian["org_id"],
        user_id=analyst_id,
    )
    assert foreign_feedback == [(0,)]


@db
def test_validation_rejects_bad_verdict_long_note_and_extra_fields(
    client: TestClient, migrator_engine: Engine, runtime_engine: Engine
) -> None:
    draft = _draft_feedback(client)
    fid = draft["feedback_id"]
    bad_bodies: list[dict[str, Any]] = [
        {},
        {"verdict": "MAYBE"},
        {"verdict": "useful"},
        {"verdict": None},
        {"verdict": "USEFUL", "note": None, "extra": 1},
        {"verdict": "USEFUL", "actor_id": str(uuid.uuid4())},
        {"verdict": "USEFUL", "status": "TRIAGED"},
        {"verdict": "USEFUL", "feedback_id": fid},
        {"verdict": "USEFUL", "note": "a" * 2001},
        {"verdict": "USEFUL", "note": {"text": "hi"}},
        {"verdict": "USEFUL", "note": ["hi"]},
        {"verdict": "USEFUL", "note": 123},
    ]
    for payload in bad_bodies:
        response = client.post(triage_url(fid), json=payload, headers=ANALYST)
        assert response.status_code == 422, (payload, response.text)
        error = response.json()
        assert error["code"] == "VALIDATION"
        assert error["correlation_id"]

    analyst_uuid = uuid.UUID(_me(client, ANALYST))
    identity = Identity(
        user_id=analyst_uuid,
        email="analyst@cyberjab.local",
        display_name="Analyst",
        roles=("ANALYST",),
        customer_ids=(uuid.UUID(draft["org_id"]),),
    )
    factory = sessionmaker(bind=runtime_engine, expire_on_commit=False)
    with factory() as session:
        session.begin()
        try:
            apply_identity_scope(session, identity)
            with pytest.raises(ValidationError, match="Unsupported feedback verdict"):
                feedback_service.triage_feedback(
                    session,
                    identity,
                    feedback_id=uuid.UUID(fid),
                    verdict="BOGUS",
                    note=None,
                )
        finally:
            session.rollback()

    assert _triage_rows(migrator_engine, fid) == []
    assert _triage_events(migrator_engine, fid) == []
    assert (
        _scalar(
            migrator_engine,
            "SELECT status FROM products.feedback_tasks WHERE id = :fid",
            {"fid": fid},
        )
        == "DRAFT"
    )


@db
def test_note_is_sanitized_null_boundaries_and_absent_from_audit(
    client: TestClient, migrator_engine: Engine
) -> None:
    hostile = _draft_feedback(client)
    raw = (
        "  Полезно https://evil.example/x user@example.com sk-"
        + "a" * 48
        + " api_key=topsecret "
        + "Z" * 64
        + " line\x07break\x01\x7fend  "
    )
    response = client.post(
        triage_url(hostile["feedback_id"]),
        json={"verdict": "USEFUL", "note": raw},
        headers=ANALYST,
    )
    assert response.status_code == 200, response.text
    assert "note" not in response.json()
    expected = delivery_service.sanitize_note(raw)
    assert expected is not None
    rows = _triage_rows(migrator_engine, hostile["feedback_id"])
    assert len(rows) == 1
    stored = rows[0]["note"]
    assert stored == expected
    assert isinstance(stored, str)
    assert len(stored) <= 2000
    for forbidden in (
        "https://",
        "evil.example",
        "user@example.com",
        "@",
        "sk-",
        "a" * 48,
        "Z" * 64,
        "api_key",
        "topsecret",
        "\x07",
        "\x01",
        "\x7f",
    ):
        assert forbidden not in stored
    assert "[redacted]" in stored
    assert "Полезно" in stored

    events = _triage_events(migrator_engine, hostile["feedback_id"])
    assert len(events) == 1
    assert events[0]["payload"] == {
        "feedback_id": hostile["feedback_id"],
        "delivery_id": hostile["delivery_id"],
        "verdict": "USEFUL",
    }
    assert set(events[0]["payload"]) == TRIAGE_PAYLOAD_KEYS
    assert "note" not in events[0]["payload"]
    assert "Полезно" not in json.dumps(events[0]["payload"], ensure_ascii=False)

    null_bodies: list[dict[str, Any]] = [
        {"verdict": "NOT_USEFUL", "note": None},
        {"verdict": "NEEDS_FOLLOWUP", "note": "   "},
        {"verdict": "USEFUL", "note": "\x07\x01 \t "},
        {"verdict": "USEFUL"},
    ]
    for body in null_bodies:
        draft = _draft_feedback(client)
        accepted = client.post(
            triage_url(draft["feedback_id"]), json=body, headers=ANALYST
        )
        assert accepted.status_code == 200, accepted.text
        row = _triage_rows(migrator_engine, draft["feedback_id"])[0]
        assert row["note"] is None
        assert _triage_events(migrator_engine, draft["feedback_id"])[0]["payload"] == {
            "feedback_id": draft["feedback_id"],
            "delivery_id": draft["delivery_id"],
            "verdict": body["verdict"],
        }

    boundary = _draft_feedback(client)
    note_2000 = "a " * 1000
    assert len(note_2000) == 2000
    accepted = client.post(
        triage_url(boundary["feedback_id"]),
        json={"verdict": "USEFUL", "note": note_2000},
        headers=ANALYST,
    )
    assert accepted.status_code == 200, accepted.text
    stored_boundary = _triage_rows(migrator_engine, boundary["feedback_id"])[0]["note"]
    assert stored_boundary == delivery_service.sanitize_note(note_2000)
    assert stored_boundary == " ".join(note_2000.split())[:2000]
    assert len(stored_boundary) <= 2000


@db
def test_feedback_triage_is_append_only_and_rls_blocks_foreign_inserts(
    client: TestClient, migrator_engine: Engine, runtime_engine: Engine
) -> None:
    analyst_id = _me(client, ANALYST)
    triaged = _draft_feedback(client)
    response = client.post(
        triage_url(triaged["feedback_id"]), json={"verdict": "USEFUL"}, headers=ANALYST
    )
    assert response.status_code == 200, response.text
    rows_before = _triage_rows(migrator_engine, triaged["feedback_id"])
    assert len(rows_before) == 1
    fresh = _draft_feedback(client)
    org = triaged["org_id"]
    other_org = _org_id(client, "Meridian Fintech")
    assert other_org != org
    fid = triaged["feedback_id"]

    update_sql = (
        "UPDATE products.feedback_triage SET verdict = 'NOT_USEFUL' "
        "WHERE feedback_id = :fid"
    )
    delete_sql = "DELETE FROM products.feedback_triage WHERE feedback_id = :fid"
    assert _sqlstate(MIGRATOR_URL, update_sql, {"fid": fid}) == "42501"
    assert _sqlstate(MIGRATOR_URL, delete_sql, {"fid": fid}) == "42501"
    assert (
        _sqlstate(
            RUNTIME_URL,
            update_sql,
            {"fid": fid},
            customer_ids=org,
            user_id=analyst_id,
        )
        == "42501"
    )
    assert (
        _sqlstate(
            RUNTIME_URL,
            delete_sql,
            {"fid": fid},
            customer_ids=org,
            user_id=analyst_id,
        )
        == "42501"
    )

    insert_sql = (
        "INSERT INTO products.feedback_triage "
        "(id, customer_id, feedback_id, verdict, note, actor_id) "
        "VALUES (:id, :customer, :fid, 'USEFUL', NULL, :actor)"
    )
    foreign = {
        "id": str(uuid.uuid4()),
        "customer": other_org,
        "fid": fresh["feedback_id"],
        "actor": analyst_id,
    }
    assert (
        _sqlstate(
            RUNTIME_URL,
            insert_sql,
            foreign,
            customer_ids=org,
            user_id=analyst_id,
        )
        == "42501"
    )
    assert (
        _sqlstate(
            RUNTIME_URL,
            insert_sql,
            foreign,
            customer_ids=f"{org},{other_org}",
            user_id=analyst_id,
        )
        == "42501"
    )
    reverse = {
        "id": str(uuid.uuid4()),
        "customer": org,
        "fid": fresh["feedback_id"],
        "actor": analyst_id,
    }
    assert (
        _sqlstate(
            RUNTIME_URL,
            insert_sql,
            reverse,
            customer_ids=other_org,
            user_id=analyst_id,
        )
        == "42501"
    )

    assert _triage_rows(migrator_engine, fresh["feedback_id"]) == []
    assert _triage_rows(migrator_engine, fid) == rows_before
    assert (
        _scalar(
            migrator_engine,
            "SELECT status FROM products.feedback_tasks WHERE id = :fid",
            {"fid": fresh["feedback_id"]},
        )
        == "DRAFT"
    )


@db
def test_audit_window_and_sla_verdict_use_the_triage_event(
    client: TestClient, migrator_engine: Engine, runtime_engine: Engine
) -> None:
    draft = _draft_feedback(client)
    fid = draft["feedback_id"]
    did = draft["delivery_id"]
    analyst_uuid = uuid.UUID(_me(client, ANALYST))
    identity = Identity(
        user_id=analyst_uuid,
        email="analyst@cyberjab.local",
        display_name="Analyst",
        roles=("ANALYST",),
        customer_ids=(uuid.UUID(draft["org_id"]),),
    )
    factory = sessionmaker(bind=runtime_engine, expire_on_commit=False)

    with factory() as session, session.begin():
        apply_identity_scope(session, identity)
        assert (
            feedback_service.audit_window(
                session, delivery_id=uuid.UUID(did), feedback_id=uuid.UUID(fid)
            )
            is None
        )

    triaged = client.post(
        triage_url(fid), json={"verdict": "USEFUL"}, headers=ANALYST
    )
    assert triaged.status_code == 200, triaged.text

    with factory() as session, session.begin():
        apply_identity_scope(session, identity)
        window = feedback_service.audit_window(
            session, delivery_id=uuid.UUID(did), feedback_id=uuid.UUID(fid)
        )
    assert isinstance(window, feedback_service.SlaWindow)
    recorded_at = _scalar(
        migrator_engine,
        "SELECT occurred_at FROM governance.audit_events "
        "WHERE action = 'product.delivery.recorded' "
        "AND payload ->> 'delivery_id' = :did",
        {"did": did},
    )
    triage_at = _triage_events(migrator_engine, fid)[0]["occurred_at"]
    assert window.detected_at == recorded_at
    assert window.triaged_at == triage_at
    assert window.detected_at <= window.triaged_at

    actual = feedback_service.sla_verdict(window.detected_at, window.triaged_at)
    assert isinstance(actual, feedback_service.SlaVerdict)
    assert actual.detected_at == window.detected_at.astimezone(UTC)
    assert actual.triaged_at == window.triaged_at.astimezone(UTC)
    assert actual.business_hours == pytest.approx(
        feedback_service.business_hours_between(
            window.detected_at, window.triaged_at
        )
    )
    assert actual.breached is (actual.business_hours > 2.0)
    assert actual.severity == ("P1" if actual.breached else None)

    monday_start = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    late = feedback_service.sla_verdict(
        monday_start, datetime(2026, 12, 7, 11, 1, tzinfo=UTC)
    )
    assert late.business_hours > 2.0
    assert late.breached is True
    assert late.severity == "P1"
    inside = feedback_service.sla_verdict(
        monday_start, datetime(2026, 12, 7, 11, 0, tzinfo=UTC)
    )
    assert inside.business_hours == 2.0
    assert inside.breached is False
    assert inside.severity is None


@db
def test_failed_insert_or_audit_rolls_back_triage_row_and_audit(
    client: TestClient,
    migrator_engine: Engine,
    runtime_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analyst_id = _me(client, ANALYST)
    audit_draft = _draft_feedback(client)
    audit_org = uuid.UUID(audit_draft["org_id"])
    identity = Identity(
        user_id=uuid.UUID(analyst_id),
        email="analyst@cyberjab.local",
        display_name="Analyst",
        roles=("ANALYST",),
        customer_ids=(audit_org,),
    )
    factory = sessionmaker(bind=runtime_engine, expire_on_commit=False)
    counts_before = (
        _scalar(migrator_engine, "SELECT count(*) FROM products.feedback_triage"),
        _scalar(migrator_engine, "SELECT count(*) FROM governance.audit_events"),
    )

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("injected audit failure")

    with monkeypatch.context() as context:
        context.setattr(feedback_service.audit, "record", boom)
        with factory() as session:
            session.begin()
            try:
                apply_identity_scope(session, identity)
                with pytest.raises(RuntimeError, match="injected audit failure"):
                    feedback_service.triage_feedback(
                        session,
                        identity,
                        feedback_id=uuid.UUID(audit_draft["feedback_id"]),
                        verdict="USEFUL",
                        note="rolled back",
                    )
            finally:
                session.rollback()
    assert _triage_rows(migrator_engine, audit_draft["feedback_id"]) == []
    assert _triage_events(migrator_engine, audit_draft["feedback_id"]) == []
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.feedback_triage",
        ),
        _scalar(migrator_engine, "SELECT count(*) FROM governance.audit_events"),
    ) == counts_before

    winner = _draft_feedback(client)
    accepted = client.post(
        triage_url(winner["feedback_id"]),
        json={"verdict": "USEFUL"},
        headers=ANALYST,
    )
    assert accepted.status_code == 200, accepted.text
    existing_id = _triage_rows(migrator_engine, winner["feedback_id"])[0]["id"]

    insert_draft = _draft_feedback(client)
    with monkeypatch.context() as context:
        context.setattr(feedback_service, "uuid4", lambda: existing_id)
        with factory() as session:
            session.begin()
            try:
                apply_identity_scope(session, identity)
                with pytest.raises(IntegrityError):
                    feedback_service.triage_feedback(
                        session,
                        identity,
                        feedback_id=uuid.UUID(insert_draft["feedback_id"]),
                        verdict="NOT_USEFUL",
                        note="rolled back",
                    )
            finally:
                session.rollback()
    assert _triage_rows(migrator_engine, insert_draft["feedback_id"]) == []
    assert _triage_events(migrator_engine, insert_draft["feedback_id"]) == []
    assert _triage_rows(migrator_engine, winner["feedback_id"])[0]["id"] == existing_id


@db
def test_unique_violation_fallback_maps_to_409_conflict(
    client: TestClient,
    migrator_engine: Engine,
    runtime_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draft = _draft_feedback(client)
    fid = draft["feedback_id"]
    first = client.post(
        triage_url(fid), json={"verdict": "USEFUL", "note": "winner"}, headers=ANALYST
    )
    assert first.status_code == 200, first.text
    rows_before = _triage_rows(migrator_engine, fid)
    events_before = _triage_events(migrator_engine, fid)
    identity = Identity(
        user_id=uuid.UUID(_me(client, ANALYST)),
        email="analyst@cyberjab.local",
        display_name="Analyst",
        roles=("ANALYST",),
        customer_ids=(uuid.UUID(draft["org_id"]),),
    )
    factory = sessionmaker(bind=runtime_engine, expire_on_commit=False)
    with monkeypatch.context() as context:
        context.setattr(feedback_service, "_has_triage", lambda *_a, **_k: False)
        with factory() as session:
            session.begin()
            try:
                apply_identity_scope(session, identity)
                with pytest.raises(ConflictError) as excinfo:
                    feedback_service.triage_feedback(
                        session,
                        identity,
                        feedback_id=uuid.UUID(fid),
                        verdict="NOT_USEFUL",
                        note="loser",
                    )
                assert excinfo.value.status_code == 409
                assert excinfo.value.message == "FEEDBACK_ALREADY_TRIAGED"
            finally:
                session.rollback()
    assert _triage_rows(migrator_engine, fid) == rows_before
    assert _triage_events(migrator_engine, fid) == events_before


@db
def test_triage_does_not_rerun_relevance_or_touch_outbox(
    client: TestClient, migrator_engine: Engine
) -> None:
    draft = _draft_feedback(client)
    fid = draft["feedback_id"]
    org = draft["org_id"]
    matches_before = _rows(
        migrator_engine,
        "SELECT id, current_revision_id, effective_revision_id "
        "FROM relevance.matches WHERE customer_id = :org ORDER BY id",
        {"org": org},
    )
    revisions_before = _rows(
        migrator_engine,
        "SELECT id, match_id, revision_no, outcome, content_digest "
        "FROM relevance.match_revisions WHERE customer_id = :org ORDER BY id",
        {"org": org},
    )
    outbox_before = _scalar(
        migrator_engine, "SELECT count(*) FROM operations.outbox_events"
    )
    deliveries_before = _scalar(
        migrator_engine,
        "SELECT count(*) FROM products.deliveries WHERE customer_id = :org",
        {"org": org},
    )
    exports_before = _scalar(
        migrator_engine,
        "SELECT count(*) FROM products.export_artifacts WHERE customer_id = :org",
        {"org": org},
    )

    triaged = client.post(
        triage_url(fid), json={"verdict": "USEFUL"}, headers=ANALYST
    )
    assert triaged.status_code == 200, triaged.text

    assert (
        _rows(
            migrator_engine,
            "SELECT id, current_revision_id, effective_revision_id "
            "FROM relevance.matches WHERE customer_id = :org ORDER BY id",
            {"org": org},
        )
        == matches_before
    )
    assert (
        _rows(
            migrator_engine,
            "SELECT id, match_id, revision_no, outcome, content_digest "
            "FROM relevance.match_revisions WHERE customer_id = :org ORDER BY id",
            {"org": org},
        )
        == revisions_before
    )
    assert (
        _scalar(migrator_engine, "SELECT count(*) FROM operations.outbox_events")
        == outbox_before
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM operations.outbox_events "
            "WHERE payload::text LIKE :needle OR dedupe_key LIKE :needle",
            {"needle": f"%{fid}%"},
        )
        == 0
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.deliveries WHERE customer_id = :org",
            {"org": org},
        )
        == deliveries_before
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM products.export_artifacts WHERE customer_id = :org",
            {"org": org},
        )
        == exports_before
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT status FROM products.feedback_tasks WHERE id = :fid",
            {"fid": fid},
        )
        == "DRAFT"
    )
