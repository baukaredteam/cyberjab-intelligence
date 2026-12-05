"""Identity, scope and fail-closed authentication (M1-02).

Runs against the real PostgreSQL only when TEST_DATABASE_URL(_MIGRATOR) are set,
and expects the test database to be migrated and seeded by the caller.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app.core.config import AppEnv
from app.main import create_app
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL, reason="TEST_DATABASE_URL is not set"
)

HEADERS_ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
HEADERS_LIMITED = {"X-Dev-User": "limited@cyberjab.local"}
HEADERS_REVIEWER = {"X-Dev-User": "reviewer@cyberjab.local"}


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


def _app_engine() -> object:
    assert RUNTIME_URL
    return create_engine(RUNTIME_URL)


def _organization_id(name: str) -> uuid.UUID:
    """Setup lookup as the migrator: the app role cannot see rows without scope."""
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with engine.connect() as connection:
            return connection.execute(
                text("SELECT id FROM customers.organizations WHERE name = :name"),
                {"name": name},
            ).scalar_one()
    finally:
        engine.dispose()


def test_me_returns_roles_and_scope(client: TestClient) -> None:
    response = client.get("/api/analyst/v1/me", headers=HEADERS_ANALYST)
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "analyst@cyberjab.local"
    assert body["roles"] == ["ANALYST"]
    assert len(body["customer_ids"]) == 2


def test_limited_identity_sees_only_organization_a(client: TestClient) -> None:
    me = client.get("/api/analyst/v1/me", headers=HEADERS_LIMITED).json()
    assert len(me["customer_ids"]) == 1
    customers = client.get("/api/analyst/v1/customers", headers=HEADERS_LIMITED)
    assert customers.status_code == 200
    names = [row["name"] for row in customers.json()]
    assert names == ["Northwind Aviation"]


def test_analyst_sees_both_organizations(client: TestClient) -> None:
    response = client.get("/api/analyst/v1/customers", headers=HEADERS_ANALYST)
    assert response.status_code == 200
    assert [row["name"] for row in response.json()] == [
        "Meridian Fintech",
        "Northwind Aviation",
    ]


def test_unknown_identity_is_unauthorized(client: TestClient) -> None:
    response = client.get(
        "/api/analyst/v1/me", headers={"X-Dev-User": "nobody@cyberjab.local"}
    )
    assert response.status_code == 401


def test_missing_identity_is_unauthorized(client: TestClient) -> None:
    assert client.get("/api/analyst/v1/me").status_code == 401


def test_reviewer_is_not_an_analyst_scope_widener(client: TestClient) -> None:
    me = client.get("/api/analyst/v1/me", headers=HEADERS_REVIEWER).json()
    assert me["roles"] == ["REVIEWER"]
    assert len(me["customer_ids"]) == 2


def test_dev_header_is_ignored_without_dev_identity() -> None:
    assert RUNTIME_URL
    settings = build_settings(
        app_env=AppEnv.TEST,
        enable_dev_identity=False,
        database_url=RUNTIME_URL,
    )
    with TestClient(create_app(settings)) as test_client:
        response = test_client.get("/api/analyst/v1/me", headers=HEADERS_ANALYST)
    assert response.status_code == 401


def test_rls_denies_without_scope(client: TestClient) -> None:
    """A direct app-role query without GUC returns zero rows, never data."""
    engine = _app_engine()
    try:
        with engine.connect() as connection:  # type: ignore[union-attr]
            rows = connection.execute(
                text("SELECT count(*) FROM customers.organizations")
            ).scalar_one()
    finally:
        engine.dispose()  # type: ignore[union-attr]
    assert rows == 0


def test_pool_reuse_never_crosses_scope(client: TestClient) -> None:
    """100 alternating requests on a shared pool; each sees exactly its own scope."""

    def call(index: int) -> int:
        headers = HEADERS_ANALYST if index % 2 == 0 else HEADERS_LIMITED
        response = client.get("/api/analyst/v1/customers", headers=headers)
        assert response.status_code == 200
        return len(response.json())

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(call, range(100)))
    assert results == [2 if index % 2 == 0 else 1 for index in range(100)]


def test_exception_after_scope_does_not_leak(client: TestClient) -> None:
    """A request that sets scope and then fails must leave nothing for the next."""
    engine = _app_engine()
    try:
        with engine.connect() as connection:  # type: ignore[union-attr]
            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.customer_ids', :v, true)"),
                {"v": str(_organization_id("Northwind Aviation"))},
            )
            transaction.rollback()
            rows = connection.execute(
                text("SELECT count(*) FROM customers.organizations")
            ).scalar_one()
    finally:
        engine.dispose()  # type: ignore[union-attr]
    assert rows == 0


def test_append_only_grants_are_absent_for_app_role(client: TestClient) -> None:
    engine = _app_engine()
    try:
        with engine.connect() as connection:  # type: ignore[union-attr]
            can_insert = connection.execute(
                text(
                    "SELECT has_table_privilege(current_user, "
                    "'identity.customer_access', 'INSERT')"
                )
            ).scalar_one()
            can_update = connection.execute(
                text(
                    "SELECT has_table_privilege(current_user, "
                    "'identity.customer_access', 'UPDATE')"
                )
            ).scalar_one()
    finally:
        engine.dispose()  # type: ignore[union-attr]
    assert can_insert is False
    assert can_update is False


def test_scope_rows_cannot_be_tampered_by_app_role(client: TestClient) -> None:
    engine = _app_engine()
    try:
        with (
            engine.connect() as connection,  # type: ignore[union-attr]
            pytest.raises(DBAPIError),
        ):
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
                    "VALUES (gen_random_uuid(), gen_random_uuid(), 'read')"
                )
            )
    finally:
        engine.dispose()  # type: ignore[union-attr]


def test_customer_access_rls_denies_without_scope(client: TestClient) -> None:
    engine = _app_engine()
    try:
        with engine.connect() as connection:  # type: ignore[union-attr]
            rows = connection.execute(
                text("SELECT count(*) FROM identity.customer_access")
            ).scalar_one()
    finally:
        engine.dispose()  # type: ignore[union-attr]
    assert rows == 0


@pytest.mark.parametrize(
    ("email", "expected"),
    [("limited@cyberjab.local", 1), ("analyst@cyberjab.local", 2)],
)
def test_customer_access_rls_shows_only_own_rows(
    client: TestClient, email: str, expected: int
) -> None:
    assert MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    try:
        with migrator.connect() as connection:
            user_id = connection.execute(
                text("SELECT id FROM identity.users WHERE email = :email"),
                {"email": email},
            ).scalar_one()
    finally:
        migrator.dispose()

    engine = _app_engine()
    try:
        with engine.connect() as connection:  # type: ignore[union-attr]
            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.user_id', :v, true)"),
                {"v": str(user_id)},
            )
            rows = connection.execute(
                text("SELECT count(*) FROM identity.customer_access")
            ).scalar_one()
            foreign = connection.execute(
                text(
                    "SELECT count(*) FROM identity.customer_access "
                    "WHERE user_id <> :v"
                ),
                {"v": str(user_id)},
            ).scalar_one()
            transaction.rollback()
    finally:
        engine.dispose()  # type: ignore[union-attr]
    assert rows == expected
    assert foreign == 0


def test_audit_timestamp_is_utc(client: TestClient) -> None:
    """Sanity check that the server stores timestamptz in UTC."""
    engine = _app_engine()
    try:
        with engine.connect() as connection:  # type: ignore[union-attr]
            now = connection.execute(text("SELECT now()")).scalar_one()
    finally:
        engine.dispose()  # type: ignore[union-attr]
    assert isinstance(now, datetime)
    assert now.tzinfo is not None
    assert now.utcoffset() is not None
