"""M4-D database tests: terminal deferral, Toronto windows, composite accounting.

The tests need the migrated test database (`TEST_DATABASE_URL` for the runtime
role, `TEST_DATABASE_URL_MIGRATOR` for fixtures) and are skipped otherwise.
Every fixture is reset before and after the test.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.auth import Identity
from app.core.db import create_session_factory
from app.core.errors import ConflictError
from app.integrations.intelligence_port.port import RawDocument
from app.operations import budget, intake

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
SCOPE = "mock-intelligence"

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)


class _NoCallPort:
    def fetch(self, document_key: str) -> RawDocument:
        raise AssertionError("a deferred job must never reach the adapter")


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def runtime_factory() -> Iterator[sessionmaker[Session]]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    yield create_session_factory(engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_state(migrator_engine: Engine) -> Iterator[None]:
    _reset(migrator_engine)
    yield
    _reset(migrator_engine)


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM operations.provider_reset_windows"))
        connection.execute(text("DELETE FROM operations.budget_ledger_entries"))
        connection.execute(
            text(
                "UPDATE operations.budget_accounts "
                "SET used_units = 0, limit_units = 1000, reset_at = NULL "
                "WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        )
        connection.execute(text("DELETE FROM operations.outbox_events"))
        connection.execute(text("DELETE FROM operations.adapter_calls"))
        connection.execute(text("DELETE FROM operations.ingestion_jobs"))


def _account_id(engine: Engine) -> uuid.UUID:
    with engine.connect() as connection:
        raw = connection.execute(
            text("SELECT id FROM operations.budget_accounts WHERE scope_key = :scope"),
            {"scope": SCOPE},
        ).scalar_one()
    return uuid.UUID(str(raw))


def _make_job(engine: Engine, source_key: str) -> tuple[uuid.UUID, uuid.UUID]:
    job_id, call_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO operations.ingestion_jobs "
                "(id, idempotency_key, dedupe_key, status) "
                "VALUES (:id, :key, :dedupe, 'QUEUED')"
            ),
            {"id": job_id, "key": source_key, "dedupe": f"pending:{source_key}"},
        )
        connection.execute(
            text(
                "INSERT INTO operations.adapter_calls "
                "(id, adapter_key, dedupe_key, job_id, status, invoke_count) "
                "VALUES (:id, 'mock-v1', :dedupe, :job, 'RESERVED', 0)"
            ),
            {"id": call_id, "dedupe": f"pending:{source_key}", "job": job_id},
        )
    return job_id, call_id


def _operator_identity(engine: Engine) -> Identity:
    with engine.connect() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT u.id, u.email, u.display_name FROM identity.users u "
                    "JOIN identity.user_roles ur ON ur.user_id = u.id "
                    "WHERE ur.role_name = 'OPERATOR' ORDER BY u.email LIMIT 1"
                )
            )
            .mappings()
            .one()
        )
    return Identity(
        user_id=row["id"],
        email=row["email"],
        display_name=row["display_name"],
        roles=("OPERATOR",),
        customer_ids=(),
    )


def test_terminal_refusal_defers_without_a_new_reservation(
    migrator_engine: Engine, runtime_factory: sessionmaker[Session]
) -> None:
    job_id, call_id = _make_job(migrator_engine, "m4d:terminal")

    with runtime_factory() as session, session.begin():
        intake.set_operator_scope(session)
        reservation = budget.reserve(
            session, job_id=job_id, adapter_call_id=call_id
        )
    assert reservation is not None

    moment = datetime.now(UTC)
    expected_reset = budget.next_reset_at(moment)
    with runtime_factory() as session, session.begin():
        intake.set_operator_scope(session)
        outcome = budget.defer_terminal(
            session,
            job_id=job_id,
            adapter_call_id=call_id,
            budget_reservation_id=reservation,
            terminal_error="CREDITS_REQUIRED",
            moment=moment,
        )

    assert outcome.reset_at == expected_reset
    assert outcome.terminal_error == "CREDITS_REQUIRED"
    assert outcome.cancelled_units == 1

    with migrator_engine.connect() as connection:
        job = (
            connection.execute(
                text(
                    "SELECT status, error_category, deferred_until "
                    "FROM operations.ingestion_jobs WHERE id = :id"
                ),
                {"id": job_id},
            )
            .mappings()
            .one()
        )
        call = (
            connection.execute(
                text("SELECT status FROM operations.adapter_calls WHERE id = :id"),
                {"id": call_id},
            )
            .mappings()
            .one()
        )
        ledger = (
            connection.execute(
                text(
                    "SELECT reason, delta_units, terminal_error "
                    "FROM operations.budget_ledger_entries ORDER BY created_at, id"
                )
            )
            .mappings()
            .all()
        )
        used = connection.execute(
            text(
                "SELECT used_units, reset_at FROM operations.budget_accounts "
                "WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        ).one()

    assert job["status"] == "FAILED"
    assert job["error_category"] == budget.OPERATOR_CATEGORY
    assert job["deferred_until"] == expected_reset
    assert call["status"] == "FAILED"
    assert used[0] == 0
    assert used[1] == expected_reset
    assert [row["reason"] for row in ledger] == ["RESERVATION", "REVERSAL"]
    assert [row["delta_units"] for row in ledger] == [1, -1]
    assert ledger[0]["terminal_error"] == "NONE"
    assert ledger[1]["terminal_error"] == "CREDITS_REQUIRED"

    identity = _operator_identity(migrator_engine)
    with pytest.raises(ConflictError), runtime_factory() as session:
        intake.retry(
            session,
            identity=identity,
            job_id=job_id,
            port=_NoCallPort(),
        )

    with migrator_engine.connect() as connection:
        reservations = connection.execute(
            text(
                "SELECT count(*) FROM operations.budget_ledger_entries "
                "WHERE reason = 'RESERVATION'"
            )
        ).scalar_one()
    assert reservations == 1, "a deferred job must not reserve again"


def test_two_calls_across_midnight_close_the_first_window(
    migrator_engine: Engine, runtime_factory: sessionmaker[Session]
) -> None:
    account_id = _account_id(migrator_engine)
    with migrator_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO operations.budget_ledger_entries "
                "(id, account_id, delta_units, reason, created_at) "
                "VALUES (:id, :account, 1, 'RESERVATION', :created)"
            ),
            {
                "id": uuid.uuid4(),
                "account": account_id,
                "created": datetime(2026, 12, 7, 22, 0, tzinfo=UTC),
            },
        )
        connection.execute(
            text(
                "INSERT INTO operations.budget_ledger_entries "
                "(id, account_id, delta_units, reason, created_at) "
                "VALUES (:id, :account, 1, 'RESERVATION', :created)"
            ),
            {
                "id": uuid.uuid4(),
                "account": account_id,
                "created": datetime(2026, 12, 8, 6, 0, tzinfo=UTC),
            },
        )
        connection.execute(
            text(
                "UPDATE operations.budget_accounts SET used_units = 2 "
                "WHERE id = :id"
            ),
            {"id": account_id},
        )

    with runtime_factory() as session, session.begin():
        intake.set_operator_scope(session)
        first = budget.ensure_reset_window(
            session, moment=datetime(2026, 12, 8, 3, 0, tzinfo=UTC)
        )
    assert first == datetime(2026, 12, 8, 5, 0, tzinfo=UTC)

    with runtime_factory() as session, session.begin():
        intake.set_operator_scope(session)
        second = budget.ensure_reset_window(
            session, moment=datetime(2026, 12, 8, 6, 0, tzinfo=UTC)
        )
    assert second == datetime(2026, 12, 9, 5, 0, tzinfo=UTC)

    with migrator_engine.connect() as connection:
        windows = (
            connection.execute(
                text(
                    "SELECT reset_at, timezone, used_units "
                    "FROM operations.provider_reset_windows"
                )
            )
            .mappings()
            .all()
        )
        account_reset = connection.execute(
            text(
                "SELECT reset_at FROM operations.budget_accounts "
                "WHERE scope_key = :scope"
            ),
            {"scope": SCOPE},
        ).scalar_one()

    assert len(windows) == 1
    assert windows[0]["reset_at"] == datetime(2026, 12, 8, 5, 0, tzinfo=UTC)
    assert windows[0]["timezone"] == "America/Toronto"
    assert windows[0]["used_units"] == 1
    assert account_reset == datetime(2026, 12, 9, 5, 0, tzinfo=UTC)


def test_a_composite_batch_is_one_ledger_row(
    migrator_engine: Engine, runtime_factory: sessionmaker[Session]
) -> None:
    job_id, call_id = _make_job(migrator_engine, "m4d:composite")

    with runtime_factory() as session, session.begin():
        intake.set_operator_scope(session)
        reservation = budget.reserve_composite(
            session,
            job_id=job_id,
            adapter_call_id=call_id,
            tool_family="get_threat",
            cost_code="threat-batch",
            item_count=20,
            moment=datetime(2030, 1, 1, 3, 0, tzinfo=UTC),
        )
    assert reservation is not None

    with migrator_engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    "SELECT delta_units, composite, tool_family, cost_code "
                    "FROM operations.budget_ledger_entries"
                )
            )
            .mappings()
            .all()
        )
        totals = connection.execute(
            text(
                "SELECT (SELECT sum(delta_units) "
                "FROM operations.budget_ledger_entries) AS ledger_sum, "
                "(SELECT used_units FROM operations.budget_accounts "
                "WHERE scope_key = :scope) AS used"
            ),
            {"scope": SCOPE},
        ).one()

    assert len(rows) == 1
    assert rows[0]["delta_units"] == 1
    assert rows[0]["composite"] is True
    assert rows[0]["tool_family"] == "get_threat"
    assert rows[0]["cost_code"] == "threat-batch"
    assert totals[0] == totals[1] == 1

    with runtime_factory() as session, session.begin():
        intake.set_operator_scope(session)
        with pytest.raises(ValueError):
            budget.reserve_composite(
                session,
                job_id=job_id,
                adapter_call_id=call_id,
                tool_family="get_threat",
                cost_code="threat-batch",
                item_count=21,
            )
