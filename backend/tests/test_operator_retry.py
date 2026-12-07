"""Operator retry surface (P2-1): unlock only safe, terminal FAILED jobs."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from tests.test_operator_budget import (
    BASE,
    MIGRATOR_URL,
    OPERATOR,
    SCOPE,
    _app_with_port,
    _CountingPort,
    _FailingPort,
    _ledger,
    _one,
    _reset,
    _scalar,
    _used,
)

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)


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


def _post(client: TestClient, key: str) -> Any:
    return client.post(
        f"{BASE}/ingestions", json={"document_key": key}, headers=OPERATOR
    )


def _retry(client: TestClient, job_id: str) -> Any:
    return client.post(f"{BASE}/ingestions/{job_id}/retry", headers=OPERATOR)


def _raise_limit(engine: Engine, limit: int) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET limit_units = :limit "
                "WHERE scope_key = :scope"
            ),
            {"limit": limit, "scope": SCOPE},
        )


def _job(engine: Engine, job_id: str) -> Any:
    return _one(
        engine,
        "SELECT status, error_category, result_revision_id "
        "FROM operations.ingestion_jobs WHERE id = :id",
        id=job_id,
    )


def _retry_audits(engine: Engine, job_id: str) -> Any:
    return _scalar(
        engine,
        "SELECT count(*) FROM governance.audit_events "
        "WHERE object_id = :id AND action = 'OPERATOR_INGESTION_RETRY'",
        id=job_id,
    )


def test_retry_after_budget_exhausted_with_a_raised_limit(
    migrator_engine: Engine,
) -> None:
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET limit_units = 1 "
                "WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        )
    port = _CountingPort()
    with _app_with_port(port) as client:
        first = _post(client, "R1")
        second = _post(client, "R2")
        assert first.status_code == second.status_code == 202
        assert second.json()["status"] == "FAILED"
        assert second.json()["error_category"] == "BUDGET_EXHAUSTED"
        job_id = second.json()["job_id"]

        _raise_limit(migrator_engine, 2)
        retried = _retry(client, job_id)

    assert retried.status_code == 202, retried.text
    body = retried.json()
    assert body["job_id"] == job_id
    assert body["status"] == "SUCCEEDED"
    assert body["error_category"] is None
    assert port.calls == 2, "R1 plus the retried R2; the failed R2 did not call"

    job = _job(migrator_engine, job_id)
    assert job["status"] == "SUCCEEDED"
    assert job["result_revision_id"] is not None
    calls = _one(
        migrator_engine,
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE status = 'FAILED') AS failed, "
        "count(*) FILTER (WHERE status = 'SUCCEEDED') AS succeeded "
        "FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    assert (calls["total"], calls["failed"], calls["succeeded"]) == (2, 1, 1)
    assert _used(migrator_engine) == 2
    assert _ledger(migrator_engine) == {
        "total": 2,
        "reservations": 2,
        "reversals": 0,
        "commits": 0,
    }
    assert _retry_audits(migrator_engine, job_id) == 1


def test_retry_after_adapter_refusal_uses_a_new_reservation(
    migrator_engine: Engine,
) -> None:
    with _app_with_port(_FailingPort()) as failing:
        failed = _post(failing, "R1")
    assert failed.status_code == 503
    job_id = _scalar(
        migrator_engine,
        "SELECT id FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R1'",
    )
    assert _job(migrator_engine, job_id)["status"] == "FAILED"

    port = _CountingPort()
    with _app_with_port(port) as client:
        retried = _retry(client, str(job_id))
    assert retried.status_code == 202, retried.text
    assert retried.json()["status"] == "SUCCEEDED"
    assert port.calls == 1

    assert _used(migrator_engine) == 1
    assert _ledger(migrator_engine) == {
        "total": 1,
        "reservations": 2,
        "reversals": 1,
        "commits": 0,
    }
    assert (
        _scalar(
            migrator_engine,
            "SELECT coalesce(sum(invoke_count), 0) FROM operations.adapter_calls "
            "WHERE job_id = :id",
            id=job_id,
        )
        == 1
    )
    assert _retry_audits(migrator_engine, job_id) == 1


def test_two_failed_retries_return_every_reservation(
    migrator_engine: Engine,
) -> None:
    """P1-1: REVERSAL is per adapter_call, not per job."""
    with _app_with_port(_FailingPort()) as failing:
        initial = _post(failing, "R1")
        assert initial.status_code == 503
        job_id = _scalar(
            migrator_engine,
            "SELECT id FROM operations.ingestion_jobs "
            "WHERE idempotency_key = 'mock-intake:R1'",
        )
        first_retry = _retry(failing, str(job_id))
        second_retry = _retry(failing, str(job_id))

    assert first_retry.status_code == second_retry.status_code == 503
    assert _job(migrator_engine, job_id)["status"] == "FAILED"
    assert _used(migrator_engine) == 0
    assert _ledger(migrator_engine) == {
        "total": 0,
        "reservations": 3,
        "reversals": 3,
        "commits": 0,
    }
    calls = _one(
        migrator_engine,
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE status = 'FAILED') AS failed, "
        "coalesce(sum(invoke_count), 0) AS invoked "
        "FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    assert (calls["total"], calls["failed"], calls["invoked"]) == (3, 3, 0)
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R1'",
        )
        == 0
    )
    assert _retry_audits(migrator_engine, job_id) == 2


def test_retry_on_a_succeeded_job_is_a_conflict(migrator_engine: Engine) -> None:
    port = _CountingPort()
    with _app_with_port(port) as client:
        created = _post(client, "R1")
        assert created.json()["status"] == "SUCCEEDED"
        response = _retry(client, created.json()["job_id"])

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CONFLICT"
    assert port.calls == 1
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM operations.adapter_calls",
        )
        == 1
    )
    assert _used(migrator_engine) == 1


def test_retry_while_still_exhausted_fails_without_calling_the_adapter(
    migrator_engine: Engine,
) -> None:
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET limit_units = 1 "
                "WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        )
    port = _CountingPort()
    with _app_with_port(port) as client:
        assert _post(client, "R1").json()["status"] == "SUCCEEDED"
        exhausted = _post(client, "R2")
        job_id = exhausted.json()["job_id"]
        retried = _retry(client, job_id)

    assert retried.status_code == 202, retried.text
    assert retried.json()["status"] == "FAILED"
    assert retried.json()["error_category"] == "BUDGET_EXHAUSTED"
    assert port.calls == 1, "the retry must not reach the adapter while exhausted"
    assert _used(migrator_engine) == 1
    assert _ledger(migrator_engine) == {
        "total": 1,
        "reservations": 1,
        "reversals": 0,
        "commits": 0,
    }
    calls = _one(
        migrator_engine,
        "SELECT count(*) AS total, "
        "coalesce(sum(invoke_count), 0) AS invoked "
        "FROM operations.adapter_calls WHERE job_id = :id",
        id=job_id,
    )
    assert (calls["total"], calls["invoked"]) == (2, 0)
    assert _retry_audits(migrator_engine, job_id) == 1


def test_retry_is_rejected_for_reconciliation_jobs(migrator_engine: Engine) -> None:
    job_id = uuid.uuid4()
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO operations.ingestion_jobs "
                "(id, idempotency_key, dedupe_key, status, error_category) "
                "VALUES (:id, 'mock-intake:R1', :dedupe, "
                "'NEEDS_RECONCILIATION', 'AMBIGUOUS_RESULT')"
            ),
            {"id": job_id, "dedupe": "a" * 64},
        )
    with _app_with_port(_CountingPort()) as client:
        response = _retry(client, str(job_id))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CONFLICT"
    assert _retry_audits(migrator_engine, str(job_id)) == 0


def test_retry_unknown_job_is_not_found() -> None:
    with _app_with_port(_CountingPort()) as client:
        response = _retry(client, str(uuid.uuid4()))
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"
