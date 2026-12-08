"""Fixture-author regression: importer audit, reviewer decision and backfill."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.main import create_app
from app.modules.customers.importing import (
    backfill_fixture_authors,
    import_profile,
    require_fixture_actor,
)
from tests.conftest import build_settings

MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL or not RUNTIME_URL,
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)

BASE = "/api/analyst/v1"


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert RUNTIME_URL
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        database_url=RUNTIME_URL,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def _create_org(connection: Any, suffix: str) -> uuid.UUID:
    org_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem) "
            "VALUES (:id, :name, 'aviation', ARRAY['Kazakhstan'], "
            "ARRAY['windows'], 'qradar')"
        ),
        {"id": org_id, "name": f"M3-02 fixture {suffix}"},
    )
    return org_id


def _add_reviewer(
    connection: Any, suffix: str, org_id: uuid.UUID
) -> tuple[uuid.UUID, dict[str, str]]:
    user_id = uuid.uuid4()
    email = f"m302-fixture-{suffix}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :email)"
        ),
        {"id": user_id, "email": email},
    )
    connection.execute(
        text(
            "INSERT INTO identity.user_roles (user_id, role_name) "
            "VALUES (:id, 'REVIEWER')"
        ),
        {"id": user_id},
    )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
            "VALUES (:id, :customer_id, 'read')"
        ),
        {"id": user_id, "customer_id": org_id},
    )
    return user_id, {"X-Dev-User": email}


def _profile(suffix: str) -> dict[str, Any]:
    return {
        "schema": "organization-context/v1",
        "company": f"M3-02 fixture {suffix}",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": ["windows"],
        "siem": "qradar",
    }


def _import(
    engine: Engine,
    profile: dict[str, Any],
    *,
    actor_id: uuid.UUID | None = None,
    allow_authorless: bool = False,
) -> tuple[uuid.UUID, uuid.UUID, bool]:
    with Session(engine) as session, session.begin():
        if actor_id is None and not allow_authorless:
            actor_id = require_fixture_actor(session)
        org_id, created = import_profile(
            session,
            profile,
            actor_id=actor_id,
            allow_authorless=allow_authorless,
        )
        revision_id = session.execute(
            text(
                "SELECT id FROM customers.profile_revisions "
                "WHERE customer_id = :customer_id ORDER BY revision_no DESC LIMIT 1"
            ),
            {"customer_id": org_id},
        ).scalar_one()
    return org_id, revision_id, created


def _decision(
    client: TestClient,
    org_id: uuid.UUID,
    revision_id: uuid.UUID,
    headers: dict[str, str],
    action: str,
) -> Any:
    return client.post(
        f"{BASE}/customers/{org_id}/revisions/profile:{action}",
        headers=headers,
        json={"revision_id": str(revision_id), "rationale": "fixture author test"},
    )


def _audit_count(engine: Engine, revision_id: uuid.UUID, action: str) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE revision_id = :id AND action = :action"
                ),
                {"id": revision_id, "action": action},
            ).scalar_one()
        )


def test_importer_writes_author_audit_and_reviewer_can_decide(
    client: TestClient, migrator_engine: Engine
) -> None:
    suffix = uuid.uuid4().hex[:10]
    profile = _profile(suffix)
    org_id, revision_id, created = _import(migrator_engine, profile)
    assert created
    assert _audit_count(migrator_engine, revision_id, "PROFILE_IMPORT_COMMIT") == 1

    with migrator_engine.begin() as connection:
        _, headers = _add_reviewer(connection, suffix, org_id)
    response = _decision(client, org_id, revision_id, headers, "approve")
    assert response.status_code == 200, response.text
    approval = response.json()["approval"]
    assert approval["decision"] == "APPROVED"
    assert approval["active"] is True

    # The unchanged-digest import must not append a revision or an audit row.
    _, revision_again, created_again = _import(migrator_engine, profile)
    assert created_again is False
    assert revision_again == revision_id
    assert _audit_count(migrator_engine, revision_id, "PROFILE_IMPORT_COMMIT") == 1


def test_author_cannot_decide_own_fixture_revision(
    client: TestClient, migrator_engine: Engine
) -> None:
    suffix = uuid.uuid4().hex[:10]
    with migrator_engine.begin() as connection:
        org_id = _create_org(connection, suffix)
        reviewer_id, headers = _add_reviewer(connection, suffix, org_id)
    profile = _profile(suffix)
    _, revision_id, _ = _import(
        migrator_engine, profile, actor_id=reviewer_id
    )
    assert _decision(client, org_id, revision_id, headers, "approve").status_code == 403
    assert _decision(client, org_id, revision_id, headers, "reject").status_code == 403
    with migrator_engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM customers.revision_approvals "
                    "WHERE revision_id = :id"
                ),
                {"id": revision_id},
            ).scalar_one()
            == 0
        )


def test_authorless_fixture_revision_is_403_not_500(
    client: TestClient, migrator_engine: Engine
) -> None:
    suffix = uuid.uuid4().hex[:10]
    profile = _profile(suffix)
    org_id, revision_id, _ = _import(
        migrator_engine, profile, allow_authorless=True
    )
    with migrator_engine.begin() as connection:
        _, headers = _add_reviewer(connection, suffix, org_id)
    for action in ("approve", "reject"):
        response = _decision(client, org_id, revision_id, headers, action)
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "FORBIDDEN"
    with migrator_engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM customers.revision_approvals "
                    "WHERE revision_id = :id"
                ),
                {"id": revision_id},
            ).scalar_one()
            == 0
        )


def test_backfill_is_truthful_and_idempotent(migrator_engine: Engine) -> None:
    suffix = uuid.uuid4().hex[:10]
    profile = _profile(suffix)
    _, revision_id, _ = _import(
        migrator_engine, profile, allow_authorless=True
    )
    assert _audit_count(migrator_engine, revision_id, "PROFILE_IMPORT_COMMIT") == 0
    with migrator_engine.connect() as connection:
        before = connection.execute(
            text(
                "SELECT created_at, content_digest FROM customers.profile_revisions "
                "WHERE id = :id"
            ),
            {"id": revision_id},
        ).mappings().one()
    with Session(migrator_engine) as session, session.begin():
        actor_id = require_fixture_actor(session)
        inserted = backfill_fixture_authors(
            session,
            actor_id,
            allowed_organization_names=[profile["company"]],
            allow_non_fixture=True,
        )
    assert inserted >= 1
    with migrator_engine.connect() as connection:
        audit = connection.execute(
            text(
                "SELECT actor_id, occurred_at, correlation_id, payload "
                "FROM governance.audit_events "
                "WHERE revision_id = :id AND action = 'PROFILE_IMPORT_COMMIT'"
            ),
            {"id": revision_id},
        ).mappings().one()
        after = connection.execute(
            text(
                "SELECT created_at, content_digest FROM customers.profile_revisions "
                "WHERE id = :id"
            ),
            {"id": revision_id},
        ).mappings().one()
    assert audit["actor_id"] == actor_id
    assert audit["occurred_at"] == before["created_at"]
    assert audit["correlation_id"] == "backfill-m3-02-fixture-author"
    assert dict(audit["payload"])["backfilled"] is True
    assert after == before

    with Session(migrator_engine) as session, session.begin():
        assert (
            backfill_fixture_authors(
                session,
                actor_id,
                allowed_organization_names=[profile["company"]],
                allow_non_fixture=True,
            )
            == 0
        )
    assert _audit_count(migrator_engine, revision_id, "PROFILE_IMPORT_COMMIT") == 1


def test_missing_fixture_actor_is_a_hard_precondition(
    migrator_engine: Engine,
) -> None:
    """No fallback user INSERT: absent seed actor is a clear refusal."""
    with migrator_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(
                text(
                    "UPDATE identity.users SET email = :missing "
                    "WHERE email = 'fixture-importer@cyberjab.local'"
                ),
                {"missing": f"missing-{uuid.uuid4().hex}@test.local"},
            )
            with Session(bind=connection) as session:
                users_before = session.execute(
                    text("SELECT count(*) FROM identity.users")
                ).scalar_one()
                audit_before = session.execute(
                    text("SELECT count(*) FROM governance.audit_events")
                ).scalar_one()
                with pytest.raises(RuntimeError, match=r"run seed\.py"):
                    require_fixture_actor(session)
                assert (
                    session.execute(
                        text("SELECT count(*) FROM identity.users")
                    ).scalar_one()
                    == users_before
                )
                assert (
                    session.execute(
                        text("SELECT count(*) FROM governance.audit_events")
                    ).scalar_one()
                    == audit_before
                )
        finally:
            transaction.rollback()


def test_backfill_refuses_authorless_outside_fixture_organizations(
    migrator_engine: Engine,
) -> None:
    suffix = uuid.uuid4().hex[:10]
    profile = _profile(suffix)
    _, revision_id, _ = _import(
        migrator_engine, profile, allow_authorless=True
    )
    with Session(migrator_engine) as session, session.begin():
        actor_id = require_fixture_actor(session)
        with pytest.raises(ValueError, match="outside fixture organizations"):
            backfill_fixture_authors(
                session,
                actor_id,
                allowed_organization_names=[
                    "Meridian Fintech",
                    "Northwind Aviation",
                    "Orion Synthetic Logistics",
                ],
            )
    assert _audit_count(migrator_engine, revision_id, "PROFILE_IMPORT_COMMIT") == 0
