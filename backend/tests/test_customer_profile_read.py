"""Profile read, revision history and diff endpoints against PostgreSQL (M2-01).

The suite creates its own organization, users and revisions through the
migrator role, so it never depends on seed order or on real customer data.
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
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

pytestmark = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATOR_URL),
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)

BASE = "/api/analyst/v1"


def _migrator_engine() -> Engine:
    assert MIGRATOR_URL
    return create_engine(MIGRATOR_URL)


def _create_user(
    connection: Any, email: str, roles: list[str], customer_id: uuid.UUID
) -> uuid.UUID:
    user_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :display_name)"
        ),
        {"id": user_id, "email": email, "display_name": email},
    )
    for role in roles:
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:id, :role)"
            ),
            {"id": user_id, "role": role},
        )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
            "VALUES (:id, :customer_id, 'read')"
        ),
        {"id": user_id, "customer_id": customer_id},
    )
    return user_id


def _create_revision(
    connection: Any, customer_id: uuid.UUID, revision_no: int, content: dict[str, Any]
) -> uuid.UUID:
    revision_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO customers.profile_revisions "
            "(id, customer_id, revision_no, content, content_digest) "
            "VALUES (:id, :customer_id, :revision_no, CAST(:content AS jsonb), :digest)"
        ),
        {
            "id": revision_id,
            "customer_id": customer_id,
            "revision_no": revision_no,
            "content": json.dumps(content),
            "digest": canonical_digest(content),
        },
    )
    return revision_id


def _audit_author(
    connection: Any,
    customer_id: uuid.UUID,
    revision_id: uuid.UUID,
    actor_id: uuid.UUID,
    action: str = "PROFILE_IMPORT_COMMIT",
) -> None:
    connection.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, customer_id, revision_id, "
            "correlation_id) VALUES (:id, :actor_id, :action, 'profile_revision', "
            ":object_id, :customer_id, :revision_id, 'fixture')"
        ),
        {
            "id": uuid.uuid4(),
            "actor_id": actor_id,
            "action": action,
            "object_id": revision_id,
            "customer_id": customer_id,
            "revision_id": revision_id,
        },
    )


@pytest.fixture(scope="module")
def fixture_data() -> Iterator[dict[str, Any]]:
    assert MIGRATOR_URL
    suffix = uuid.uuid4().hex[:10]
    org_id = uuid.uuid4()
    empty_org_id = uuid.uuid4()
    content_v1: dict[str, Any] = {
        "schema": "organization-context/v1",
        "company": f"M2-01 Read {suffix}",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": ["windows"],
        "siem": "qradar",
    }
    content_v2 = dict(content_v1)
    content_v2["sector"] = "finance"
    content_v2["custom_extension"] = {"retention_days": 30}

    engine = _migrator_engine()
    try:
        with engine.begin() as connection:
            organizations = (
                (org_id, content_v1["company"]),
                (empty_org_id, f"M2-01 Empty {suffix}"),
            )
            for customer_id, name in organizations:
                connection.execute(
                    text(
                        "INSERT INTO customers.organizations "
                        "(id, name, sector, geo, platforms, siem) "
                        "VALUES (:id, :name, 'aviation', ARRAY['Kazakhstan'], "
                        "ARRAY['windows'], 'qradar')"
                    ),
                    {"id": customer_id, "name": name},
                )
            reader_email = f"m201-reader-{suffix}@test.local"
            reader_id = _create_user(connection, reader_email, ["ANALYST"], org_id)
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) "
                    "VALUES (:id, :customer_id, 'read')"
                ),
                {"id": reader_id, "customer_id": empty_org_id},
            )
            revision_v1 = _create_revision(connection, org_id, 1, content_v1)
            revision_v2 = _create_revision(connection, org_id, 2, content_v2)
            _audit_author(connection, org_id, revision_v2, reader_id)
    finally:
        engine.dispose()

    yield {
        "org_id": org_id,
        "empty_org_id": empty_org_id,
        "revision_v1": revision_v1,
        "revision_v2": revision_v2,
        "reader": {"X-Dev-User": reader_email},
        "limited": {"X-Dev-User": "limited@cyberjab.local"},
    }

    # Organizations without any profile revision would break recompute_all in
    # later suites; remove this materialized fixture (the reader stays).
    engine = _migrator_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM customers.organizations WHERE id = :id"),
                {"id": empty_org_id},
            )
    finally:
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


def test_profile_returns_current_revision_and_content(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    response = client.get(
        f"{BASE}/customers/{fixture_data['org_id']}/profile",
        headers=fixture_data["reader"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["customer_id"] == str(fixture_data["org_id"])
    assert body["current_revision"]["revision_no"] == 2
    assert body["current_revision"]["content"]["sector"] == "finance"
    assert body["current_revision"]["approval"] is None
    assert body["approved_revision"] is None


def test_profile_without_revisions_is_empty(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    response = client.get(
        f"{BASE}/customers/{fixture_data['empty_org_id']}/profile",
        headers=fixture_data["reader"],
    )
    assert response.status_code == 200
    assert response.json()["current_revision"] is None
    assert response.json()["approved_revision"] is None


def test_profile_revisions_are_ordered_and_attributed(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    response = client.get(
        f"{BASE}/customers/{fixture_data['org_id']}/profile-revisions",
        headers=fixture_data["reader"],
    )
    assert response.status_code == 200
    revisions = response.json()
    assert [revision["revision_no"] for revision in revisions] == [2, 1]
    assert revisions[0]["entity_type"] == "profile"
    assert revisions[0]["actor_email"] == fixture_data["reader"]["X-Dev-User"]
    assert revisions[1]["actor_email"] is None


def test_revision_detail_returns_content(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    response = client.get(
        f"{BASE}/customers/{fixture_data['org_id']}/revisions/profile/"
        f"{fixture_data['revision_v2']}",
        headers=fixture_data["reader"],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["content"]["custom_extension"] == {"retention_days": 30}
    assert body["content_digest"] == canonical_digest(body["content"])


def test_foreign_customer_is_not_found(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    for path in (
        f"{BASE}/customers/{fixture_data['org_id']}/profile",
        f"{BASE}/customers/{fixture_data['org_id']}/profile-revisions",
        f"{BASE}/customers/{fixture_data['org_id']}/history",
        f"{BASE}/customers/{fixture_data['org_id']}/revisions/profile/"
        f"{fixture_data['revision_v2']}",
    ):
        response = client.get(path, headers=fixture_data["limited"])
        assert response.status_code == 404, path
        assert response.json()["code"] == "NOT_FOUND"

    engine = _migrator_engine()
    try:
        with engine.connect() as connection:
            denials = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE action = 'CUSTOMER_ACCESS_DENIED' "
                    "AND attempted_customer_id = :customer_id "
                    "AND customer_id IS NULL"
                ),
                {"customer_id": fixture_data["org_id"]},
            ).scalar_one()
    finally:
        engine.dispose()
    assert denials == 4


def test_concurrent_denials_do_not_exhaust_the_pool(client: TestClient) -> None:
    """20 foreign reads (> pool 5+5) must all be 404 with one audit row each."""
    suffix = uuid.uuid4().hex[:10]
    org_id = uuid.uuid4()
    engine = _migrator_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) "
                    "VALUES (:id, :name, 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['windows'], 'qradar')"
                ),
                {"id": org_id, "name": f"M2-01 Denial {suffix}"},
            )
            _create_revision(
                connection,
                org_id,
                1,
                {
                    "schema": "organization-context/v1",
                    "company": f"M2-01 Denial {suffix}",
                    "sector": "aviation",
                },
            )
    finally:
        engine.dispose()

    limited = {"X-Dev-User": "limited@cyberjab.local"}

    def denial_count() -> int:
        counter = _migrator_engine()
        try:
            with counter.connect() as connection:
                return int(
                    connection.execute(
                        text(
                            "SELECT count(*) FROM governance.audit_events "
                            "WHERE action = 'CUSTOMER_ACCESS_DENIED' "
                            "AND attempted_customer_id = :customer_id"
                        ),
                        {"customer_id": org_id},
                    ).scalar_one()
                )
        finally:
            counter.dispose()

    before = denial_count()

    def call(_: int) -> int:
        response = client.get(
            f"{BASE}/customers/{org_id}/profile", headers=limited
        )
        return response.status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        statuses = list(pool.map(call, range(20)))

    assert statuses == [404] * 20
    assert denial_count() - before == 20

    analyst = {"X-Dev-User": "analyst@cyberjab.local"}
    customers = client.get(f"{BASE}/customers", headers=analyst)
    assert customers.status_code == 200
    customer_id = customers.json()[0]["id"]
    legal = client.get(f"{BASE}/customers/{customer_id}/profile", headers=analyst)
    assert legal.status_code == 200


def test_history_combines_revisions_and_audit(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    response = client.get(
        f"{BASE}/customers/{fixture_data['org_id']}/history",
        headers=fixture_data["reader"],
    )
    assert response.status_code == 200
    kinds = {entry["kind"] for entry in response.json()}
    assert kinds == {"revision", "audit"}
    audit = [entry for entry in response.json() if entry["kind"] == "audit"]
    assert audit[0]["action"] == "PROFILE_IMPORT_COMMIT"


def test_diff_is_deterministic_and_lists_unknown_keys(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    response = client.post(
        f"{BASE}/customers/{fixture_data['org_id']}/revisions/profile:diff",
        headers=fixture_data["reader"],
        json={
            "from_revision_id": str(fixture_data["revision_v1"]),
            "to_revision_id": str(fixture_data["revision_v2"]),
        },
    )
    assert response.status_code == 200
    body = response.json()
    fields = [(entry["field"], entry["op"]) for entry in body["entries"]]
    assert fields == [
        ("custom_extension.retention_days", "added"),
        ("sector", "changed"),
    ]
    assert body["unknown_keys"] == ["custom_extension"]
    assert body["from_digest"] != body["to_digest"]


def test_diff_defaults_to_current_revision(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    response = client.post(
        f"{BASE}/customers/{fixture_data['org_id']}/revisions/profile:diff",
        headers=fixture_data["reader"],
        json={"from_revision_id": str(fixture_data["revision_v1"])},
    )
    assert response.status_code == 200
    assert response.json()["to_revision_id"] == str(fixture_data["revision_v2"])


def test_unregistered_entity_and_missing_revision_are_not_found(
    client: TestClient, fixture_data: dict[str, Any]
) -> None:
    missing = uuid.uuid4()
    response = client.get(
        f"{BASE}/customers/{fixture_data['org_id']}/revisions/pir/{missing}",
        headers=fixture_data["reader"],
    )
    assert response.status_code == 404
    response = client.get(
        f"{BASE}/customers/{fixture_data['org_id']}/revisions/profile/{missing}",
        headers=fixture_data["reader"],
    )
    assert response.status_code == 404


def test_unauthenticated_request_is_rejected(client: TestClient) -> None:
    assert client.get(f"{BASE}/customers/{uuid.uuid4()}/profile").status_code == 401
