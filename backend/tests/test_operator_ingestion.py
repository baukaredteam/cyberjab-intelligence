"""End-to-end operator intake against the real PostgreSQL (M3-01-C).

Runs only when TEST_DATABASE_URL(_MIGRATOR) are set; the caller migrates and
seeds the disposable database (scripts/test.ps1 does this). The operator module
owns `mock-intake:` source keys, so its reset only touches those rows and the
three operations tables.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.config import AppEnv
from app.integrations.intelligence_port.mock_adapter import MockIntelligenceAdapter
from app.integrations.intelligence_port.port import (
    AdapterUnavailableError,
    RawDocument,
)
from app.operator_main import create_operator_app
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)

BASE = "/api/operator/v1"
OPERATOR = {"X-Dev-User": "operator@cyberjab.local"}
ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
SOURCE_PREFIX = "mock-intake:"


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert RUNTIME_URL
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        enable_operator_api=True,
        database_url=RUNTIME_URL,
    )
    with TestClient(create_operator_app(settings)) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_operator_state(migrator_engine: Engine) -> Iterator[None]:
    _reset(migrator_engine)
    yield
    _reset(migrator_engine)


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        # 0024 owns the budget history and its FKs point at jobs/calls, so it
        # must clear first. The T3 suite also runs on a 0024 head; the
        # to_regclass guard keeps it readable on an older checkout.
        if (
            connection.execute(
                text("SELECT to_regclass('operations.budget_ledger_entries')")
            ).scalar_one()
            is not None
        ):
            connection.execute(text("DELETE FROM operations.budget_ledger_entries"))
            connection.execute(
                text(
                    "UPDATE operations.budget_accounts "
                    "SET used_units = 0, limit_units = 1000 "
                    "WHERE scope_key = 'mock-intelligence'"
                )
            )
        connection.execute(text("DELETE FROM operations.outbox_events"))
        connection.execute(text("DELETE FROM operations.adapter_calls"))
        connection.execute(text("DELETE FROM operations.ingestion_jobs"))

    # Reports are append-only for every role; the fixtures' trigger dance is the
    # established cleanup pattern (test_db_privileges.py).
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions "
                "DISABLE TRIGGER trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.source_refs "
                "DISABLE TRIGGER trg_intelligence_source_refs_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.source_refs WHERE report_revision_id IN ("
                "SELECT rr.id FROM intelligence.report_revisions rr "
                "JOIN intelligence.reports r ON r.id = rr.report_id "
                "WHERE r.source_key LIKE :prefix)"
            ),
            {"prefix": f"{SOURCE_PREFIX}%"},
        )
        connection.execute(
            text(
                "DELETE FROM intelligence.report_revisions WHERE report_id IN ("
                "SELECT id FROM intelligence.reports WHERE source_key LIKE :prefix)"
            ),
            {"prefix": f"{SOURCE_PREFIX}%"},
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE source_key LIKE :prefix"),
            {"prefix": f"{SOURCE_PREFIX}%"},
        )
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE intelligence.report_revisions "
                "ENABLE TRIGGER trg_intelligence_report_revisions_immutable"
            )
        )
        connection.execute(
            text(
                "ALTER TABLE intelligence.source_refs "
                "ENABLE TRIGGER trg_intelligence_source_refs_immutable"
            )
        )


def _post(client: TestClient, document_key: str, **headers: str) -> Any:
    return client.post(
        f"{BASE}/ingestions",
        json={"document_key": document_key},
        headers={**OPERATOR, **headers},
    )


def _one(engine: Engine, sql: str, **parameters: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), parameters).mappings().one()


def _scalar(engine: Engine, sql: str, **parameters: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), parameters).scalar_one()


def _rows(engine: Engine, sql: str, **parameters: Any) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql), parameters).all())


def test_ingestion_commits_one_normalized_revision(
    client: TestClient, migrator_engine: Engine
) -> None:
    response = _post(client, "R1", **{"X-Request-ID": "m3-t3-commit-correlation"})
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "SUCCEEDED"
    assert body["error_category"] is None
    assert body["result_revision_id"] is not None
    job_id = uuid.UUID(body["job_id"])
    revision_id = uuid.UUID(body["result_revision_id"])

    job = _one(
        migrator_engine,
        "SELECT idempotency_key, dedupe_key, status FROM operations.ingestion_jobs "
        "WHERE id = :id",
        id=job_id,
    )
    assert job["idempotency_key"] == "mock-intake:R1"
    assert job["status"] == "SUCCEEDED"

    call = _one(
        migrator_engine,
        "SELECT adapter_key, dedupe_key, status, invoke_count, result_revision_id "
        "FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    assert call["adapter_key"] == "mock-v1"
    assert call["status"] == "SUCCEEDED"
    assert call["invoke_count"] == 1
    assert call["dedupe_key"] == job["dedupe_key"]
    assert call["result_revision_id"] == revision_id

    event = _one(
        migrator_engine,
        "SELECT status, payload FROM operations.outbox_events WHERE job_id = :id",
        id=job_id,
    )
    assert event["status"] == "DONE"
    payload = dict(event["payload"])
    assert set(payload) == {
        "source_key",
        "title",
        "summary",
        "affected_platforms",
        "applicability",
        "sectors",
        "geography",
    }
    assert payload["source_key"] == "mock-intake:R1"
    assert "claims" not in payload and "needs" not in payload

    revision = _one(
        migrator_engine,
        "SELECT r.source_key, rr.revision_no, rr.title, rr.summary, "
        "rr.affected_platforms, rr.applicability, rr.content_digest "
        "FROM intelligence.report_revisions rr "
        "JOIN intelligence.reports r ON r.id = rr.report_id "
        "WHERE rr.id = :id",
        id=revision_id,
    )
    assert revision["source_key"] == "mock-intake:R1"
    assert revision["revision_no"] == 1
    assert revision["title"] == "Endpoint hardening policy review"
    assert revision["affected_platforms"] == ["windows"]
    assert revision["applicability"] == "partial"
    assert revision["content_digest"] == job["dedupe_key"]

    source_kind = _scalar(
        migrator_engine,
        "SELECT source_kind FROM intelligence.source_refs "
        "WHERE report_revision_id = :id",
        id=revision_id,
    )
    assert source_kind == "synthetic-advisory"

    audit = _one(
        migrator_engine,
        "SELECT action, object_type, object_id, revision_id, customer_id, "
        "correlation_id, payload FROM governance.audit_events "
        "WHERE object_id = :id ORDER BY occurred_at DESC LIMIT 1",
        id=job_id,
    )
    assert audit["action"] == "MOCK_INGESTION_COMMIT"
    assert audit["object_type"] == "ingestion_job"
    assert audit["revision_id"] == revision_id
    assert audit["customer_id"] is None
    assert audit["correlation_id"] == "m3-t3-commit-correlation"
    assert "claims" not in dict(audit["payload"])


def test_repeat_same_document_key_is_one_call_and_one_revision(
    client: TestClient, migrator_engine: Engine
) -> None:
    first = _post(client, "R1")
    second = _post(client, "R1")
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert first.json()["result_revision_id"] == second.json()["result_revision_id"]

    assert _scalar(migrator_engine, "SELECT count(*) FROM operations.ingestion_jobs") == 1
    assert _scalar(migrator_engine, "SELECT count(*) FROM operations.adapter_calls") == 1
    assert (
        _scalar(migrator_engine, "SELECT sum(invoke_count) FROM operations.adapter_calls")
        == 1
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = :key",
            key="mock-intake:R1",
        )
        == 1
    )


def test_another_document_key_is_a_new_revision(
    client: TestClient, migrator_engine: Engine
) -> None:
    r1 = _post(client, "R1").json()
    r2 = _post(client, "R2").json()
    assert r1["job_id"] != r2["job_id"]
    assert r1["result_revision_id"] != r2["result_revision_id"]

    sources = [
        row[0]
        for row in _rows(
            migrator_engine,
            "SELECT source_key FROM intelligence.reports "
            "WHERE source_key LIKE :prefix ORDER BY source_key",
            prefix=f"{SOURCE_PREFIX}%",
        )
    ]
    assert sources == ["mock-intake:R1", "mock-intake:R2"]
    digests = {
        row[0]
        for row in _rows(
            migrator_engine, "SELECT dedupe_key FROM operations.ingestion_jobs"
        )
    }
    assert len(digests) == 2


def test_unknown_keys_are_dropped_but_namespaced(
    client: TestClient, migrator_engine: Engine
) -> None:
    response = _post(client, "with-unknown-keys")
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "SUCCEEDED"

    event = _one(
        migrator_engine,
        "SELECT payload FROM operations.outbox_events WHERE job_id = :id",
        id=uuid.UUID(body["job_id"]),
    )
    payload = dict(event["payload"])
    assert payload["source_key"] == "mock-intake:with-unknown-keys"
    assert "provider_hint" not in payload
    assert "claims" not in payload and "needs" not in payload


def test_twenty_parallel_posts_commit_one_call_one_revision(
    client: TestClient, migrator_engine: Engine
) -> None:
    def post(_: int) -> Any:
        return _post(client, "R1")

    with ThreadPoolExecutor(max_workers=20) as pool:
        responses = list(pool.map(post, range(20)))

    statuses = [response.status_code for response in responses]
    assert statuses == [202] * 20, statuses
    bodies = [response.json() for response in responses]
    assert len({body["job_id"] for body in bodies}) == 1
    assert {body["status"] for body in bodies} == {"SUCCEEDED"}
    assert len({body["result_revision_id"] for body in bodies}) == 1

    assert _scalar(migrator_engine, "SELECT count(*) FROM operations.ingestion_jobs") == 1
    assert _scalar(migrator_engine, "SELECT count(*) FROM operations.adapter_calls") == 1
    assert (
        _scalar(migrator_engine, "SELECT sum(invoke_count) FROM operations.adapter_calls")
        == 1
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = :key",
            key="mock-intake:R1",
        )
        == 1
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM operations.outbox_events WHERE status = 'DONE'",
        )
        == 1
    )


def test_non_operator_is_forbidden_without_writes(
    client: TestClient, migrator_engine: Engine
) -> None:
    response = client.post(
        f"{BASE}/ingestions", json={"document_key": "R1"}, headers=ANALYST
    )
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    assert _scalar(migrator_engine, "SELECT count(*) FROM operations.ingestion_jobs") == 0


def test_get_job_and_unknown_job(client: TestClient) -> None:
    created = _post(client, "R2").json()
    fetched = client.get(f"{BASE}/ingestions/{created['job_id']}", headers=OPERATOR)
    assert fetched.status_code == 200
    assert fetched.json() == created

    missing = client.get(f"{BASE}/ingestions/{uuid.uuid4()}", headers=OPERATOR)
    assert missing.status_code == 404
    assert missing.json()["code"] == "NOT_FOUND"


def test_operator_guc_does_not_leak_out_of_the_request(
    client: TestClient, migrator_engine: Engine
) -> None:
    """P2-4: check the request pool, not a brand-new connection.

    A fresh engine can never carry a GUC, so that probe was unfalsifiable. All
    pooled connections are inspected instead: if a session-level SET leaked, it
    would be visible here even when RLS still returns zero rows.
    """
    assert _post(client, "R1").status_code == 202
    engine = client.app.state.engine
    assert engine is not None
    connections = [engine.connect() for _ in range(5)]
    try:
        for connection in connections:
            setting = connection.execute(
                text("SELECT current_setting('app.operator', true)")
            ).scalar_one()
            hidden = connection.execute(
                text("SELECT count(*) FROM operations.ingestion_jobs")
            ).scalar_one()
            assert setting in (None, "", "false"), (
                "SET app.operator leaked onto a pooled connection"
            )
            assert hidden == 0, "RLS did not hide operations rows on the pool"
    finally:
        for connection in connections:
            connection.close()
    assert _scalar(migrator_engine, "SELECT count(*) FROM operations.ingestion_jobs") == 1


def test_repeat_does_not_invoke_the_adapter_again(
    migrator_engine: Engine,
) -> None:
    port = _CountingPort()
    with _app_with_port(port) as counting_client:
        first = counting_client.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
        second = counting_client.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
    assert port.calls == 1
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert _scalar(migrator_engine, "SELECT sum(invoke_count) FROM operations.adapter_calls") == 1


class _FailingPort:
    def fetch(self, document_key: str) -> RawDocument:
        raise AdapterUnavailableError("provider said: secret upstream detail")


class _MalformedPort:
    def fetch(self, document_key: str) -> RawDocument:
        return RawDocument(document_key=document_key, content=b"title: only\n")


class _CountingPort:
    """Delegates to the mock and counts real adapter invocations."""

    def __init__(self) -> None:
        self.calls = 0

    def fetch(self, document_key: str) -> RawDocument:
        self.calls += 1
        return MockIntelligenceAdapter().fetch(document_key)


def _app_with_port(port: Any) -> TestClient:
    assert RUNTIME_URL
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        enable_operator_api=True,
        database_url=RUNTIME_URL,
    )
    app = create_operator_app(settings)
    app.state.intelligence_port = port
    return TestClient(app)


def test_adapter_failure_is_a_category_not_a_raw_error(migrator_engine: Engine) -> None:
    baseline = _scalar(
        migrator_engine,
        "SELECT used_units FROM operations.budget_accounts "
        "WHERE scope_key = 'mock-intelligence'",
    )
    with _app_with_port(_FailingPort()) as client:
        response = client.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "SERVICE_UNAVAILABLE"
    assert "secret upstream detail" not in response.text

    job = _one(
        migrator_engine,
        "SELECT status, error_category FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R1'",
    )
    assert job["status"] == "FAILED"
    assert job["error_category"] == "ADAPTER_UNAVAILABLE"
    call = _one(
        migrator_engine,
        "SELECT status, invoke_count FROM operations.adapter_calls "
        "WHERE job_id = (SELECT id FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R1')",
    )
    assert call["status"] == "FAILED"
    assert call["invoke_count"] == 0
    assert (
        _scalar(
            migrator_engine,
            "SELECT used_units FROM operations.budget_accounts "
            "WHERE scope_key = 'mock-intelligence'",
        )
        == baseline
    )
    ledger = _one(
        migrator_engine,
        "SELECT count(*) FILTER (WHERE reason = 'RESERVATION') AS reservations, "
        "count(*) FILTER (WHERE reason = 'REVERSAL') AS reversals, "
        "coalesce(sum(delta_units), 0) AS total "
        "FROM operations.budget_ledger_entries",
    )
    assert (ledger["reservations"], ledger["reversals"], ledger["total"]) == (1, 1, 0)


def test_malformed_document_is_rejected_without_a_retry(migrator_engine: Engine) -> None:
    baseline = _scalar(
        migrator_engine,
        "SELECT used_units FROM operations.budget_accounts "
        "WHERE scope_key = 'mock-intelligence'",
    )
    with _app_with_port(_MalformedPort()) as client:
        response = client.post(
            f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
        )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION"
    job = _one(
        migrator_engine,
        "SELECT status, error_category FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R1'",
    )
    assert job["status"] == "FAILED"
    assert job["error_category"] == "INVALID_PAYLOAD"
    assert (
        _scalar(
            migrator_engine,
            "SELECT used_units FROM operations.budget_accounts "
            "WHERE scope_key = 'mock-intelligence'",
        )
        == baseline
    )


def test_audit_payload_never_contains_the_raw_document(migrator_engine: Engine) -> None:
    rows = _rows(
        migrator_engine,
        "SELECT payload FROM governance.audit_events "
        "WHERE action = 'MOCK_INGESTION_COMMIT'",
    )
    for row in rows:
        serialized = json.dumps(dict(row[0]))
        assert "claims" not in serialized
        assert "needs" not in serialized
