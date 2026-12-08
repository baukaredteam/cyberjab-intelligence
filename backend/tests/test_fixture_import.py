"""Fixture import: idempotency, revisions and immutability (M1-03).

Runs against the real PostgreSQL when TEST_DATABASE_URL(_MIGRATOR) are set.
The test database must be migrated by the caller.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.modules.customers.importing import (
    fixture_actor_id,
    import_profile,
    parse_profile_file,
)
from app.modules.intelligence.importing import import_report, parse_report_file

MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL or not RUNTIME_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def runtime_engine() -> Iterator[Engine]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    yield engine
    engine.dispose()


def _fixture_actor(engine: Engine) -> uuid.UUID:
    with Session(engine) as session:
        actor_id = fixture_actor_id(session)
    assert actor_id is not None, "fixture-importer is missing; run seed.py"
    return actor_id


def _import_all(engine: Engine) -> list[tuple[str, bool]]:
    results: list[tuple[str, bool]] = []
    actor_id = _fixture_actor(engine)
    with Session(engine) as session, session.begin():
        for path in sorted((FIXTURES / "organizations").glob("*.yaml")):
            _, created = import_profile(
                session, parse_profile_file(path), actor_id=actor_id
            )
            results.append((path.name, created))
        for path in sorted((FIXTURES / "reports").glob("*.yaml")):
            _, created = import_report(session, parse_report_file(path))
            results.append((path.name, created))
    return results


def _counts(engine: Engine) -> tuple[int, int, int, int]:
    queries = (
        "SELECT count(*) FROM customers.organizations",
        "SELECT count(*) FROM customers.profile_revisions",
        "SELECT count(*) FROM intelligence.reports",
        "SELECT count(*) FROM intelligence.report_revisions",
    )
    with engine.connect() as connection:
        values = tuple(
            connection.execute(text(query)).scalar_one() for query in queries
        )
    return values  # type: ignore[return-value]


def test_import_is_idempotent(migrator_engine: Engine) -> None:
    _import_all(migrator_engine)
    first = _counts(migrator_engine)
    second_run = _import_all(migrator_engine)
    assert _counts(migrator_engine) == first
    assert all(not created for _, created in second_run)
    assert first[0] >= 2 and first[2] >= 2


def test_fixture_import_writes_one_author_audit_per_revision(
    migrator_engine: Engine,
) -> None:
    _import_all(migrator_engine)
    actor_id = _fixture_actor(migrator_engine)
    companies = [
        parse_profile_file(path)["company"]
        for path in sorted((FIXTURES / "organizations").glob("*.yaml"))
    ]
    with migrator_engine.connect() as connection:
        revision_ids = connection.execute(
            text(
                "SELECT r.id FROM customers.profile_revisions r "
                "JOIN customers.organizations o ON o.id = r.customer_id "
                "WHERE o.name = ANY(:names)"
            ),
            {"names": companies},
        ).scalars().all()
        before = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events "
                "WHERE action = 'PROFILE_IMPORT_COMMIT' AND actor_id = :actor"
            ),
            {"actor": actor_id},
        ).scalar_one()
    assert revision_ids
    with migrator_engine.connect() as connection:
        for revision_id in revision_ids:
            count = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE revision_id = :id AND action = 'PROFILE_IMPORT_COMMIT' "
                    "AND actor_id = :actor"
                ),
                {"id": revision_id, "actor": actor_id},
            ).scalar_one()
            assert count == 1

    second = _import_all(migrator_engine)
    assert all(not created for _, created in second)
    with migrator_engine.connect() as connection:
        after = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events "
                "WHERE action = 'PROFILE_IMPORT_COMMIT' AND actor_id = :actor"
            ),
            {"actor": actor_id},
        ).scalar_one()
        revision_count = connection.execute(
            text(
                "SELECT count(*) FROM customers.profile_revisions r "
                "JOIN customers.organizations o ON o.id = r.customer_id "
                "WHERE o.name = ANY(:names)"
            ),
            {"names": companies},
        ).scalar_one()
    assert after == before
    assert revision_count == len(revision_ids)


def test_report_identity_is_stable(migrator_engine: Engine) -> None:
    with Session(migrator_engine) as session:
        first_id, _ = import_report(session, parse_report_file(FIXTURES / "reports" / "R1.yaml"))
        session.commit()
        second_id, _ = import_report(session, parse_report_file(FIXTURES / "reports" / "R1.yaml"))
        session.commit()
    assert first_id == second_id


def test_changed_body_creates_a_new_revision(migrator_engine: Engine) -> None:
    data = parse_report_file(FIXTURES / "reports" / "R2.yaml")
    with Session(migrator_engine) as session:
        transaction = session.begin()
        report_id, _ = import_report(session, data)
        session.flush()
        before = session.execute(
            text("SELECT count(*) FROM intelligence.report_revisions WHERE report_id = :id"),
            {"id": report_id},
        ).scalar_one()
        changed = {**data, "summary": data["summary"] + f" (changed {uuid.uuid4()})"}
        _, created = import_report(session, changed)
        session.flush()
        after = session.execute(
            text("SELECT count(*) FROM intelligence.report_revisions WHERE report_id = :id"),
            {"id": report_id},
        ).scalar_one()
        transaction.rollback()
    assert created is True
    assert after == before + 1


def test_revision_rows_cannot_be_updated_or_deleted(migrator_engine: Engine) -> None:
    with migrator_engine.connect() as connection:
        for table in (
            "customers.profile_revisions",
            "intelligence.report_revisions",
            "intelligence.source_refs",
        ):
            with pytest.raises(DBAPIError):
                connection.execute(text(f"UPDATE {table} SET created_at = now()"))
            connection.rollback()
            with pytest.raises(DBAPIError):
                connection.execute(text(f"DELETE FROM {table}"))
            connection.rollback()


def test_profile_revisions_are_scoped(
    migrator_engine: Engine, runtime_engine: Engine
) -> None:
    org_id = migrator_engine.connect().execute(
        text("SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'")
    ).scalar_one()
    with runtime_engine.connect() as connection:
        transaction = connection.begin()
        unscoped = connection.execute(
            text("SELECT count(*) FROM customers.profile_revisions")
        ).scalar_one()
        connection.execute(
            text("SELECT set_config('app.customer_ids', :v, true)"),
            {"v": str(org_id)},
        )
        scoped = connection.execute(
            text("SELECT count(*) FROM customers.profile_revisions")
        ).scalar_one()
        transaction.rollback()
    assert unscoped == 0
    assert scoped >= 1


def test_shared_reports_are_not_directly_readable(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as connection:
        for table in ("intelligence.reports", "intelligence.report_revisions"):
            allowed = connection.execute(
                text("SELECT has_table_privilege(current_user, :t, 'SELECT')"),
                {"t": table},
            ).scalar_one()
            assert allowed is False
