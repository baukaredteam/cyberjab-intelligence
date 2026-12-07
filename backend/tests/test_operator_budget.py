"""Budget reservation, reversal and operator surfaces against PostgreSQL (T4 AC1-3)."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.db import create_session_factory
from app.integrations.intelligence_port.mock_adapter import MockIntelligenceAdapter
from app.integrations.intelligence_port.port import (
    AdapterUnavailableError,
    RawDocument,
)
from app.operations.intake import submit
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
                "SET used_units = 0, limit_units = 1000 "
                "WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        )
        connection.execute(text("DELETE FROM operations.outbox_events"))
        connection.execute(text("DELETE FROM operations.adapter_calls"))
        connection.execute(text("DELETE FROM operations.ingestion_jobs"))

    # Operator revisions are append-only; the fixtures' trigger dance is the
    # established cleanup pattern.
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


def _set_limit(engine: Engine, limit: int) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET limit_units = :limit, "
                "used_units = 0 WHERE scope_key = :scope"
            ),
            {"limit": limit, "scope": SCOPE},
        )


def _post(client: TestClient, key: str) -> Any:
    return client.post(
        f"{BASE}/ingestions", json={"document_key": key}, headers=OPERATOR
    )


def _ledger(engine: Engine) -> dict[str, int]:
    row = _one(
        engine,
        "SELECT coalesce(sum(delta_units), 0) AS total, "
        "count(*) FILTER (WHERE reason = 'RESERVATION') AS reservations, "
        "count(*) FILTER (WHERE reason = 'REVERSAL') AS reversals, "
        "count(*) FILTER (WHERE reason = 'COMMIT') AS commits "
        "FROM operations.budget_ledger_entries",
    )
    return {
        "total": int(row["total"]),
        "reservations": int(row["reservations"]),
        "reversals": int(row["reversals"]),
        "commits": int(row["commits"]),
    }


def _used(engine: Engine) -> int:
    return int(
        _scalar(
            engine,
            "SELECT used_units FROM operations.budget_accounts WHERE scope_key = :scope",
            scope=SCOPE,
        )
    )


class _CountingPort:
    def __init__(self) -> None:
        self.calls = 0
        self._lock = threading.Lock()

    def fetch(self, document_key: str) -> RawDocument:
        with self._lock:
            self.calls += 1
        # The service projects the caller's key onto the fetched bytes, so one
        # fixture can stand in for any synthetic key.
        return MockIntelligenceAdapter().fetch("R1")


class _FailingPort:
    def fetch(self, document_key: str) -> RawDocument:
        raise AdapterUnavailableError("provider said: secret upstream detail")


class _BlockingPort:
    """Blocks inside fetch so the committed reservation can be observed."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def fetch(self, document_key: str) -> RawDocument:
        self.started.set()
        assert self.release.wait(timeout=10), "test never released the adapter"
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


def test_reservation_commits_before_the_adapter_and_balances(
    migrator_engine: Engine,
) -> None:
    port = _BlockingPort()
    with _app_with_port(port) as blocking_client, ThreadPoolExecutor(
        max_workers=1
    ) as pool:
        future = pool.submit(_post, blocking_client, "R1")
        assert port.started.wait(timeout=10), "the adapter was never called"

        # TX0 is already committed while the paid call is still in flight.
        job = _one(
            migrator_engine,
            "SELECT status FROM operations.ingestion_jobs "
            "WHERE idempotency_key = 'mock-intake:R1'",
        )
        assert job["status"] == "QUEUED"
        call = _one(
            migrator_engine,
            "SELECT status, invoke_count FROM operations.adapter_calls "
            "WHERE job_id = (SELECT id FROM operations.ingestion_jobs "
            "WHERE idempotency_key = 'mock-intake:R1')",
        )
        assert call["status"] == "RESERVED"
        assert call["invoke_count"] == 0
        assert _used(migrator_engine) == 1
        assert _ledger(migrator_engine)["total"] == 1
        assert _ledger(migrator_engine)["reservations"] == 1

        port.release.set()
        response = future.result(timeout=10)

    assert response.status_code == 202, response.text
    assert response.json()["status"] == "SUCCEEDED"
    assert _used(migrator_engine) == 1
    assert _ledger(migrator_engine) == {
        "total": 1,
        "reservations": 1,
        "reversals": 0,
        "commits": 0,
    }
    assert (
        _scalar(
            migrator_engine,
            "SELECT sum(invoke_count) FROM operations.adapter_calls",
        )
        == 1
    )


def test_explicit_adapter_refusal_reverses_the_reservation(
    migrator_engine: Engine,
) -> None:
    with _app_with_port(_FailingPort()) as failing:
        response = _post(failing, "R1")
    assert response.status_code == 503
    assert "secret upstream detail" not in response.text

    assert _used(migrator_engine) == 0
    assert _ledger(migrator_engine) == {
        "total": 0,
        "reservations": 1,
        "reversals": 1,
        "commits": 0,
    }
    job = _one(
        migrator_engine,
        "SELECT status, error_category FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R1'",
    )
    assert job["status"] == "FAILED"
    assert job["error_category"] == "ADAPTER_UNAVAILABLE"
    assert (
        _scalar(
            migrator_engine,
            "SELECT sum(invoke_count) FROM operations.adapter_calls",
        )
        == 0
    )


def test_budget_exhausted_returns_failed_without_calling_the_adapter(
    migrator_engine: Engine,
) -> None:
    _set_limit(migrator_engine, 1)
    port = _CountingPort()
    with _app_with_port(port) as counting:
        first = _post(counting, "R1")
        second = _post(counting, "R2")

    assert first.status_code == 202, first.text
    assert first.json()["status"] == "SUCCEEDED"
    assert second.status_code == 202, second.text
    assert second.json()["status"] == "FAILED"
    assert second.json()["error_category"] == "BUDGET_EXHAUSTED"
    assert port.calls == 1, "a budget-exhausted POST must not touch the adapter"

    failed_call = _one(
        migrator_engine,
        "SELECT status, invoke_count FROM operations.adapter_calls "
        "WHERE job_id = (SELECT id FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R2')",
    )
    assert failed_call["status"] == "FAILED"
    assert failed_call["invoke_count"] == 0
    assert _used(migrator_engine) == 1
    assert _ledger(migrator_engine)["total"] == 1
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM operations.outbox_events "
            "WHERE job_id = (SELECT id FROM operations.ingestion_jobs "
            "WHERE idempotency_key = 'mock-intake:R2')",
        )
        == 0
    )


def test_twenty_parallel_reservations_at_limit_one_admit_exactly_one(
    migrator_engine: Engine,
) -> None:
    """AC3: 20 independent requests, limit 1, exactly one reservation.

    The HTTP contract exposes only three document keys, so the 20 independent
    requests are made through `submit()` with distinct synthetic keys and a
    fixture-backed port; this is the same service the route calls and exercises
    the real account lock, job uniqueness and ledger.
    """
    _set_limit(migrator_engine, 1)
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    factory = create_session_factory(engine)
    port = _CountingPort()
    identity = _operator_identity(migrator_engine)
    try:
        def run(index: int) -> Any:
            with factory() as session:
                return submit(
                    session,
                    identity=identity,
                    document_key=f"parallel-{index}",
                    port=port,
                )

        with ThreadPoolExecutor(max_workers=20) as pool:
            views = list(pool.map(run, range(20)))
    finally:
        engine.dispose()

    statuses = [view.status for view in views]
    categories = [view.error_category for view in views]
    assert statuses.count("SUCCEEDED") == 1, statuses
    assert statuses.count("FAILED") == 19, statuses
    assert categories.count("BUDGET_EXHAUSTED") == 19, categories
    assert port.calls == 1, "only the winning reservation may reach the adapter"
    assert _used(migrator_engine) == 1
    assert _ledger(migrator_engine)["reservations"] == 1
    assert _ledger(migrator_engine)["total"] == 1
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM operations.ingestion_jobs",
        )
        == 20
    )
    assert (
        _scalar(
            migrator_engine,
            "SELECT sum(invoke_count) FROM operations.adapter_calls",
        )
        == 1
    )


def _operator_identity(engine: Engine) -> Identity:
    row = _one(
        engine,
        "SELECT u.id, u.email, u.display_name FROM identity.users u "
        "JOIN identity.user_roles ur ON ur.user_id = u.id "
        "WHERE ur.role_name = 'OPERATOR' ORDER BY u.email LIMIT 1",
    )
    return Identity(
        user_id=row["id"],
        email=row["email"],
        display_name=row["display_name"],
        roles=("OPERATOR",),
        customer_ids=(),
    )


def test_surfaces_report_units_jobs_and_adapter_calls(
    client: TestClient, migrator_engine: Engine
) -> None:
    _set_limit(migrator_engine, 5)
    created = _post(client, "R1").json()
    assert created["status"] == "SUCCEEDED"

    budget = client.get(f"{BASE}/budget", headers=OPERATOR)
    assert budget.status_code == 200, budget.text
    body = budget.json()
    assert body["limit_units"] == 5
    assert body["used_units"] == 1
    assert body["period_start"] < body["period_end"]
    assert set(body) == {"period_start", "period_end", "limit_units", "used_units"}

    jobs = client.get(f"{BASE}/jobs?limit=1&offset=0", headers=OPERATOR)
    assert jobs.status_code == 200, jobs.text
    assert len(jobs.json()) == 1
    assert jobs.json()[0]["job_id"] == created["job_id"]

    calls = client.get(f"{BASE}/adapter-calls", headers=OPERATOR)
    assert calls.status_code == 200, calls.text
    assert calls.json() == [
        {"status": "SUCCEEDED", "invoke_count": 1, "error_category": None}
    ]

    assert client.get(f"{BASE}/jobs?limit=51", headers=OPERATOR).status_code == 422
    assert client.get(f"{BASE}/jobs?offset=-1", headers=OPERATOR).status_code == 422


def test_app_cannot_raise_its_own_budget_limit(migrator_engine: Engine) -> None:
    """P3-1: only the used_units column is writable by the runtime role."""
    assert RUNTIME_URL
    runtime = create_engine(RUNTIME_URL)
    try:
        with runtime.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET LOCAL app.operator = 'true'"))
                with pytest.raises(DBAPIError) as error:
                    connection.execute(
                        text(
                            "UPDATE operations.budget_accounts "
                            "SET limit_units = limit_units + 100000 "
                            "WHERE scope_key = :scope"
                        ),
                        {"scope": SCOPE},
                    )
                assert getattr(error.value.orig, "sqlstate", None) == "42501"
            finally:
                transaction.rollback()

        with runtime.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(text("SET LOCAL app.operator = 'true'"))
                result = connection.execute(
                    text(
                        "UPDATE operations.budget_accounts "
                        "SET used_units = used_units + 0 "
                        "WHERE scope_key = :scope"
                    ),
                    {"scope": SCOPE},
                )
                assert result.rowcount == 1
            finally:
                transaction.rollback()
    finally:
        runtime.dispose()
    assert (
        _scalar(
            migrator_engine,
            "SELECT limit_units FROM operations.budget_accounts "
            "WHERE scope_key = :scope",
            scope=SCOPE,
        )
        == 1000
    )


def test_finalization_failure_is_recovered_and_never_retries_the_adapter(
    migrator_engine: Engine,
) -> None:
    """P2-3/P2-5: TX2 failure is durable, classified and test-covered."""
    port = _CountingPort()
    helper = (
        "operations.commit_report_revision("
        "text, text, text, text[], text, text[], text[], text, text)"
    )
    with migrator_engine.begin() as connection:
        connection.execute(text(f"REVOKE EXECUTE ON FUNCTION {helper} FROM cyberjab_app"))
    try:
        with _app_with_port(port) as failing:
            first = _post(failing, "R1")
            repeat = _post(failing, "R1")
    finally:
        with migrator_engine.begin() as connection:
            connection.execute(text(f"GRANT EXECUTE ON FUNCTION {helper} TO cyberjab_app"))

    assert first.status_code == 202, first.text
    assert first.json()["status"] == "NEEDS_RECONCILIATION"
    assert first.json()["error_category"] == "CONFIGURATION_ERROR"
    assert repeat.json() == first.json()
    assert port.calls == 1, "a repeat must not call the adapter"

    job = _one(
        migrator_engine,
        "SELECT status, error_category FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R1'",
    )
    assert job["status"] == "NEEDS_RECONCILIATION"
    assert job["error_category"] == "CONFIGURATION_ERROR"
    call = _one(
        migrator_engine,
        "SELECT status, invoke_count FROM operations.adapter_calls "
        "WHERE job_id = (SELECT id FROM operations.ingestion_jobs "
        "WHERE idempotency_key = 'mock-intake:R1')",
    )
    assert call["status"] == "RESERVED"
    assert call["invoke_count"] == 0
    assert _used(migrator_engine) == 1
    assert _ledger(migrator_engine)["total"] == 1
    assert (
        _scalar(
            migrator_engine,
            "SELECT count(*) FROM intelligence.report_revisions rr "
            "JOIN intelligence.reports r ON r.id = rr.report_id "
            "WHERE r.source_key = 'mock-intake:R1'",
        )
        == 0
    )
