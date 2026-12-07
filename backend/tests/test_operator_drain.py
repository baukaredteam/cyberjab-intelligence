"""Synchronous drain and manual reconciliation (T4 AC4, P2-6)."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.config import AppEnv
from app.core.errors import ForbiddenError
from app.integrations.intelligence_port.mock_adapter import MockIntelligenceAdapter
from app.interfaces.operator_api.drain_routes import ensure_drain_allowed
from app.operations.normalization import (
    dedupe_key,
    normalize,
    normalized_payload,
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
SOURCE_PREFIX = "mock-intake:"
SCOPE = "mock-intelligence"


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
def _clean_state(migrator_engine: Engine) -> Iterator[None]:
    _reset(migrator_engine)
    yield
    _reset(migrator_engine)


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM operations.budget_ledger_entries"))
        connection.execute(
            text(
                "UPDATE operations.budget_accounts "
                "SET used_units = 0, limit_units = 1000 WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        )
        connection.execute(text("DELETE FROM operations.outbox_events"))
        connection.execute(text("DELETE FROM operations.adapter_calls"))
        connection.execute(text("DELETE FROM operations.ingestion_jobs"))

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


def _scalar(engine: Engine, sql: str, **parameters: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), parameters).scalar_one()


def _one(engine: Engine, sql: str, **parameters: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), parameters).mappings().one()


def _report(key: str) -> tuple[dict[str, Any], str]:
    report = normalize(
        MockIntelligenceAdapter().fetch(key), document_key=key
    )
    return normalized_payload(report), dedupe_key(report)


def _seed_crash(
    engine: Engine,
    *,
    key: str,
    status: str = "QUEUED",
    with_event: bool = True,
    with_reservation: bool = True,
    age_seconds: int = 0,
) -> tuple[uuid.UUID, uuid.UUID]:
    payload, digest = _report(key)
    job_id = uuid.uuid4()
    call_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO operations.ingestion_jobs "
                "(id, idempotency_key, dedupe_key, status, created_at, finished_at) "
                "VALUES (:id, :key, :dedupe, :status, "
                "now() - (:age || ' seconds')::interval, "
                "CASE WHEN :is_queued THEN NULL ELSE now() END)"
            ),
            {
                "id": job_id,
                "key": f"{SOURCE_PREFIX}{key}",
                "dedupe": digest,
                "status": status,
                "age": age_seconds,
                "is_queued": status == "QUEUED",
            },
        )
        connection.execute(
            text(
                "INSERT INTO operations.adapter_calls "
                "(id, adapter_key, dedupe_key, job_id, status, invoke_count) "
                "VALUES (:id, 'mock-v1', :dedupe, :job_id, 'RESERVED', 0)"
            ),
            {"id": call_id, "dedupe": digest, "job_id": job_id},
        )
        if with_event:
            connection.execute(
                text(
                    "INSERT INTO operations.outbox_events "
                    "(id, job_id, event_type, dedupe_key, payload, status, attempts) "
                    "VALUES (:id, :job_id, 'INGESTION_COMMIT', :dedupe, "
                    "CAST(:payload AS jsonb), 'PENDING', 0)"
                ),
                {
                    "id": uuid.uuid4(),
                    "job_id": job_id,
                    "dedupe": digest,
                    "payload": json.dumps(payload, sort_keys=True),
                },
            )
        if with_reservation:
            account_id = connection.execute(
                text(
                    "SELECT id FROM operations.budget_accounts "
                    "WHERE scope_key = :scope"
                ),
                {"scope": SCOPE},
            ).scalar_one()
            connection.execute(
                text(
                    "UPDATE operations.budget_accounts SET used_units = used_units + 1 "
                    "WHERE id = :id"
                ),
                {"id": account_id},
            )
            connection.execute(
                text(
                    "INSERT INTO operations.budget_ledger_entries "
                    "(id, account_id, job_id, adapter_call_id, delta_units, reason) "
                    "VALUES (:id, :account_id, :job_id, :call_id, 1, 'RESERVATION')"
                ),
                {
                    "id": uuid.uuid4(),
                    "account_id": account_id,
                    "job_id": job_id,
                    "call_id": call_id,
                },
            )
    return job_id, call_id


def _seed_poison_jobs(engine: Engine, count: int) -> None:
    """Old NEEDS_RECONCILIATION jobs with no payload, to fill a naive page."""
    with engine.begin() as connection:
        for index in range(count):
            job_id = uuid.uuid4()
            digest = hashlib.sha256(f"poison-{index}".encode()).hexdigest()
            connection.execute(
                text(
                    "INSERT INTO operations.ingestion_jobs "
                    "(id, idempotency_key, dedupe_key, status, error_category, "
                    "created_at, finished_at) "
                    "VALUES (:id, :key, :dedupe, 'NEEDS_RECONCILIATION', "
                    "'AMBIGUOUS_RESULT', now() - interval '10 minutes', now())"
                ),
                {
                    "id": job_id,
                    "key": f"{SOURCE_PREFIX}poison-{index}",
                    "dedupe": digest,
                },
            )
            connection.execute(
                text(
                    "INSERT INTO operations.adapter_calls "
                    "(id, adapter_key, dedupe_key, job_id, status, invoke_count) "
                    "VALUES (:id, 'mock-v1', :dedupe, :job_id, 'FAILED', 0)"
                ),
                {"id": uuid.uuid4(), "dedupe": digest, "job_id": job_id},
            )


def _drain(
    client: TestClient, *, headers: dict[str, str] | None = None, **parameters: Any
) -> Any:
    return client.post(
        f"{BASE}/ingestions/drain",
        headers={**OPERATOR, **(headers or {})},
        params=parameters,
    )


def _job(engine: Engine, job_id: uuid.UUID) -> Any:
    return _one(
        engine,
        "SELECT status, error_category, result_revision_id "
        "FROM operations.ingestion_jobs WHERE id = :id",
        id=job_id,
    )


def _call(engine: Engine, call_id: uuid.UUID) -> Any:
    return _one(
        engine,
        "SELECT status, invoke_count FROM operations.adapter_calls WHERE id = :id",
        id=call_id,
    )


def test_drain_marks_a_reserved_job_without_calling_the_adapter(
    client: TestClient, migrator_engine: Engine
) -> None:
    job_id, call_id = _seed_crash(migrator_engine, key="R2")
    response = _drain(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["processed"] >= 1
    assert body["failed"] >= 1

    job = _job(migrator_engine, job_id)
    assert job["status"] == "NEEDS_RECONCILIATION"
    assert job["error_category"] == "AMBIGUOUS_RESULT"
    call = _call(migrator_engine, call_id)
    assert call["status"] == "RESERVED"
    assert call["invoke_count"] == 0
    assert (
        _scalar(
            migrator_engine,
            "SELECT status FROM operations.outbox_events WHERE job_id = :id",
            id=job_id,
        )
        == "PENDING"
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT used_units FROM operations.budget_accounts WHERE scope_key = :scope",
            scope=SCOPE,
        )
        == 1
    )


def test_second_drain_reconciles_from_the_payload_without_invoke_count_growth(
    client: TestClient, migrator_engine: Engine
) -> None:
    job_id, call_id = _seed_crash(migrator_engine, key="R2")
    first = _drain(client)
    assert first.json()["failed"] >= 1

    second = _drain(client, headers={"X-Request-ID": "drain-audit-correlation"})
    assert second.status_code == 200, second.text
    assert second.json()["succeeded"] >= 1

    job = _job(migrator_engine, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["result_revision_id"] is not None
    call = _call(migrator_engine, call_id)
    assert call["status"] == "SUCCEEDED"
    assert call["invoke_count"] == 0, "reconciliation is not a second invocation"
    assert (
        _scalar(
            migrator_engine,
            "SELECT status FROM operations.outbox_events WHERE job_id = :id",
            id=job_id,
        )
        == "DONE"
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R2'",
        )
        == 1
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT used_units FROM operations.budget_accounts WHERE scope_key = :scope",
            scope=SCOPE,
        )
        == 1
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT coalesce(sum(delta_units), 0) FROM operations.budget_ledger_entries",
        )
        == 1
    )

    audit = _one(
        migrator_engine,
        "SELECT actor_id, revision_id, correlation_id, payload "
        "FROM governance.audit_events "
        "WHERE object_id = :id AND action = 'MOCK_INGESTION_COMMIT' "
        "ORDER BY occurred_at DESC LIMIT 1",
        id=job_id,
    )
    operator_id = _scalar(
        migrator_engine,
        "SELECT id FROM identity.users WHERE email = 'operator@cyberjab.local'",
    )
    assert audit["actor_id"] == operator_id
    assert audit["revision_id"] == job["result_revision_id"]
    assert audit["correlation_id"] == "drain-audit-correlation"
    assert dict(audit["payload"])["reconciled"] is True

    third = _drain(client)
    assert third.json() == {"processed": 0, "succeeded": 0, "failed": 0, "skipped": 0}


def test_drain_ignores_done_events_and_is_idempotent(
    client: TestClient, migrator_engine: Engine
) -> None:
    created = client.post(
        f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
    )
    assert created.status_code == 202, created.text
    assert created.json()["status"] == "SUCCEEDED"

    first = _drain(client)
    second = _drain(client)
    assert first.json() == {"processed": 0, "succeeded": 0, "failed": 0, "skipped": 0}
    assert second.json() == first.json()
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM operations.outbox_events WHERE status = 'DONE'",
        )
        == 1
    )


def test_stale_queued_job_without_an_event_is_marked_but_not_guessed(
    client: TestClient, migrator_engine: Engine
) -> None:
    job_id, call_id = _seed_crash(
        migrator_engine, key="R2", with_event=False, age_seconds=120
    )
    first = _drain(client)
    assert first.json()["failed"] >= 1
    assert _job(migrator_engine, job_id)["status"] == "NEEDS_RECONCILIATION"

    second = _drain(client)
    # No payload means no safe recovery: the job stays for a human and is not
    # selected again, so it cannot starve a recoverable job in a later page.
    assert second.json() == {
        "processed": 0,
        "succeeded": 0,
        "failed": 0,
        "skipped": 0,
    }
    assert _job(migrator_engine, job_id)["status"] == "NEEDS_RECONCILIATION"
    assert _call(migrator_engine, call_id)["invoke_count"] == 0


def test_post_race_commit_is_finalized_without_a_second_revision_or_audit(
    client: TestClient, migrator_engine: Engine
) -> None:
    """P2-4: stale sweep wins the status race after TX2 already committed."""
    created = client.post(
        f"{BASE}/ingestions", json={"document_key": "R1"}, headers=OPERATOR
    )
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["status"] == "SUCCEEDED"
    job_id = uuid.UUID(body["job_id"])
    revision_id = uuid.UUID(body["result_revision_id"])
    _, expected_digest = _report("R1")

    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE operations.ingestion_jobs "
                "SET status = 'NEEDS_RECONCILIATION', "
                "error_category = 'AMBIGUOUS_RESULT', "
                "result_revision_id = NULL, finished_at = now(), "
                "dedupe_key = :provisional "
                "WHERE id = :id"
            ),
            {"id": job_id, "provisional": "f" * 64},
        )

    revisions_before = _scalar(
        migrator_engine,
        "SELECT count(*) FROM intelligence.report_revisions rr "
        "JOIN intelligence.reports r ON r.id = rr.report_id "
        "WHERE r.source_key = 'mock-intake:R1'",
    )
    audits_before = _scalar(
        migrator_engine,
        "SELECT count(*) FROM governance.audit_events "
        "WHERE object_id = :id AND action = 'MOCK_INGESTION_COMMIT'",
        id=job_id,
    )

    response = _drain(client)
    assert response.status_code == 200, response.text
    assert response.json()["succeeded"] >= 1

    job = _job(migrator_engine, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["error_category"] is None
    assert job["result_revision_id"] == revision_id
    assert (
        _scalar(
            migrator_engine,
            "SELECT dedupe_key FROM operations.ingestion_jobs WHERE id = :id",
            id=job_id,
        )
        == expected_digest
    )
    call_id = _scalar(
        migrator_engine,
        "SELECT id FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    assert _call(migrator_engine, call_id)["invoke_count"] == 1
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R1'",
        )
        == revisions_before
        == 1
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM governance.audit_events "
            "WHERE object_id = :id AND action = 'MOCK_INGESTION_COMMIT'",
            id=job_id,
        )
        == audits_before
        == 1
    )
    assert _drain(client).json() == {
        "processed": 0,
        "succeeded": 0,
        "failed": 0,
        "skipped": 0,
    }


def test_poison_jobs_without_payload_do_not_starve_a_recoverable_job(
    client: TestClient, migrator_engine: Engine
) -> None:
    """P3-2: a full page of payload-less rows must not hide a recoverable one."""
    _seed_poison_jobs(migrator_engine, 20)
    job_id, _ = _seed_crash(
        migrator_engine, key="R2", status="NEEDS_RECONCILIATION"
    )
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE operations.outbox_events SET status = 'FAILED' "
                "WHERE job_id = :id"
            ),
            {"id": job_id},
        )

    response = _drain(client, limit=20)
    assert response.status_code == 200, response.text
    assert response.json()["succeeded"] >= 1
    assert _job(migrator_engine, job_id)["status"] == "SUCCEEDED"


def test_reconciliation_records_commit_when_no_reservation_exists(
    client: TestClient, migrator_engine: Engine
) -> None:
    job_id, call_id = _seed_crash(
        migrator_engine, key="R2", status="NEEDS_RECONCILIATION", with_reservation=False
    )
    response = _drain(client)
    assert response.status_code == 200, response.text
    assert response.json()["succeeded"] >= 1

    assert _job(migrator_engine, job_id)["status"] == "SUCCEEDED"
    assert _call(migrator_engine, call_id)["invoke_count"] == 0
    ledger = _one(
        migrator_engine,
        "SELECT coalesce(sum(delta_units), 0) AS total, "
        "count(*) FILTER (WHERE reason = 'COMMIT') AS commits "
        "FROM operations.budget_ledger_entries",
    )
    assert ledger["commits"] == 1
    assert ledger["total"] == 1
    assert (
        _scalar(
            migrator_engine,
            "SELECT used_units FROM operations.budget_accounts WHERE scope_key = :scope",
            scope=SCOPE,
        )
        == 1
    )


def test_drain_is_forbidden_in_production() -> None:
    with pytest.raises(ForbiddenError):
        ensure_drain_allowed(AppEnv.PRODUCTION)
    ensure_drain_allowed(AppEnv.DEVELOPMENT)
    ensure_drain_allowed(AppEnv.TEST)


def test_drain_limit_is_bounded(client: TestClient) -> None:
    assert _drain(client, limit=51).status_code == 422
    assert _drain(client, limit=0).status_code == 422
