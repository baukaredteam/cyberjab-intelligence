"""Approval derivation, author separation and RLS for revision approvals (M2-01)."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.main import create_app
from app.modules.customers.importing import canonical_digest, import_profile
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

pytestmark = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATOR_URL),
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)

BASE = "/api/analyst/v1"


def _engine() -> Engine:
    assert MIGRATOR_URL
    return create_engine(MIGRATOR_URL)


def _append_revision(
    connection: Any, org_id: uuid.UUID, revision_no: int, content: dict[str, Any]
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
            "customer_id": org_id,
            "revision_no": revision_no,
            "content": json.dumps(content),
            "digest": canonical_digest(content),
        },
    )
    return revision_id


def _create_org(
    connection: Any, suffix: str, contents: list[dict[str, Any]]
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    org_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem) "
            "VALUES (:id, :name, 'aviation', ARRAY['Kazakhstan'], ARRAY['windows'], 'qradar')"
        ),
        {"id": org_id, "name": f"M2-01 Approval {suffix}"},
    )
    revisions = [
        _append_revision(connection, org_id, revision_no, content)
        for revision_no, content in enumerate(contents, start=1)
    ]
    return org_id, revisions


def _add_user(
    connection: Any,
    suffix: str,
    key: str,
    roles: list[str],
    org_ids: list[uuid.UUID],
) -> tuple[uuid.UUID, dict[str, str]]:
    user_id = uuid.uuid4()
    email = f"m201-{key}-{suffix}@test.local"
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
    for org_id in org_ids:
        connection.execute(
            text(
                "INSERT INTO identity.customer_access "
                "(user_id, customer_id, access_level) "
                "VALUES (:id, :customer_id, 'read')"
            ),
            {"id": user_id, "customer_id": org_id},
        )
    return user_id, {"X-Dev-User": email}


def _content(suffix: str, revision_no: int) -> dict[str, Any]:
    return {
        "schema": "organization-context/v1",
        "company": f"Approval {suffix}",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": ["windows"],
        "siem": "qradar",
        "revision_marker": revision_no,
    }


def _audit_author(
    connection: Any, customer_id: uuid.UUID, revision_id: uuid.UUID, actor_id: uuid.UUID
) -> None:
    connection.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, customer_id, revision_id, "
            "correlation_id) VALUES (:id, :actor_id, 'PROFILE_IMPORT_COMMIT', "
            "'profile_revision', :object_id, :customer_id, :revision_id, 'fixture')"
        ),
        {
            "id": uuid.uuid4(),
            "actor_id": actor_id,
            "object_id": revision_id,
            "customer_id": customer_id,
            "revision_id": revision_id,
        },
    )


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


def _approve(
    client: TestClient,
    org_id: uuid.UUID,
    revision_id: uuid.UUID,
    headers: dict[str, str],
    rationale: str = "independent review complete",
) -> Any:
    return client.post(
        f"{BASE}/customers/{org_id}/revisions/profile:approve",
        headers=headers,
        json={"revision_id": str(revision_id), "rationale": rationale},
    )


def test_approve_current_revision_writes_audit_with_request_id(
    client: TestClient,
) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(
                connection, suffix, [_content(suffix, 1), _content(suffix, 2)]
            )
            author_id, _ = _add_user(
                connection, suffix, "author", ["REVIEWER"], [org_id]
            )
            _, approver = _add_user(
                connection, suffix, "approver", ["REVIEWER"], [org_id]
            )
            _audit_author(connection, org_id, revisions[-1], author_id)
    finally:
        engine.dispose()

    request_id = f"m201-{uuid.uuid4().hex}"
    response = _approve(
        client,
        org_id,
        revisions[-1],
        {**approver, "X-Request-ID": request_id},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["approval"]["decision"] == "APPROVED"
    assert body["approval"]["active"] is True
    assert body["approval"]["approver_email"] == approver["X-Dev-User"]

    profile = client.get(f"{BASE}/customers/{org_id}/profile", headers=approver).json()
    assert profile["current_revision"]["approval"]["active"] is True
    assert profile["approved_revision"]["id"] == str(revisions[-1])

    engine = _engine()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT payload, actor_id, revision_id "
                    "FROM governance.audit_events "
                    "WHERE correlation_id = :request_id AND action = 'REVISION_APPROVE'"
                ),
                {"request_id": request_id},
            ).mappings().one()
    finally:
        engine.dispose()
    assert row["revision_id"] == revisions[-1]
    assert row["payload"]["entity_type"] == "profile"
    assert row["payload"]["revision_no"] == 2
    assert row["actor_id"] is not None


def test_history_keeps_author_and_approver_separate(client: TestClient) -> None:
    """Regression: REVISION_APPROVE must not overwrite the revision author."""
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(connection, suffix, [_content(suffix, 1)])
            author_id, author = _add_user(
                connection, suffix, "author", ["REVIEWER"], [org_id]
            )
            _, approver = _add_user(
                connection, suffix, "approver", ["REVIEWER"], [org_id]
            )
            _audit_author(connection, org_id, revisions[0], author_id)
    finally:
        engine.dispose()

    assert _approve(client, org_id, revisions[0], approver).status_code == 200

    history = client.get(
        f"{BASE}/customers/{org_id}/history", headers=approver
    ).json()
    revisions_out = [
        entry
        for entry in history
        if entry["kind"] == "revision" and entry["revision_no"] == 1
    ]
    assert len(revisions_out) == 1
    revision_entry = revisions_out[0]
    assert revision_entry["actor_email"] == author["X-Dev-User"]
    assert revision_entry["approval"]["decision"] == "APPROVED"
    assert revision_entry["approval"]["approver_email"] == approver["X-Dev-User"]
    assert revision_entry["approval"]["active"] is True

    approve_events = [
        entry
        for entry in history
        if entry["kind"] == "audit" and entry["action"] == "REVISION_APPROVE"
    ]
    assert len(approve_events) == 1
    assert approve_events[0]["actor_email"] == approver["X-Dev-User"]

    listed = client.get(
        f"{BASE}/customers/{org_id}/profile-revisions", headers=approver
    ).json()
    assert listed[0]["actor_email"] == author["X-Dev-User"]


def test_self_approval_is_forbidden(client: TestClient) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(connection, suffix, [_content(suffix, 1)])
            author_id, author = _add_user(
                connection, suffix, "self", ["REVIEWER"], [org_id]
            )
            _audit_author(connection, org_id, revisions[0], author_id)
    finally:
        engine.dispose()

    response = _approve(client, org_id, revisions[0], author)
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_cross_customer_approval_is_not_found(client: TestClient) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(connection, suffix, [_content(suffix, 1)])
            _, approver = _add_user(
                connection, f"{suffix}-a", "approver", ["REVIEWER"], []
            )
    finally:
        engine.dispose()

    response = _approve(client, org_id, revisions[0], approver)
    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_stale_repeat_and_invalidated_approval(client: TestClient) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(
                connection, suffix, [_content(suffix, 1), _content(suffix, 2)]
            )
            author_id, _ = _add_user(
                connection, suffix, "author", ["REVIEWER"], [org_id]
            )
            _, approver = _add_user(
                connection, suffix, "approver", ["REVIEWER"], [org_id]
            )
            for revision_id in revisions:
                _audit_author(connection, org_id, revision_id, author_id)
    finally:
        engine.dispose()

    stale = _approve(client, org_id, revisions[0], approver)
    assert stale.status_code == 409

    approved = _approve(client, org_id, revisions[1], approver)
    assert approved.status_code == 200
    repeated = _approve(client, org_id, revisions[1], approver)
    assert repeated.status_code == 409

    engine = _engine()
    try:
        with engine.begin() as connection:
            _append_revision(connection, org_id, 3, _content(suffix, 3))
    finally:
        engine.dispose()

    revisions_out = client.get(
        f"{BASE}/customers/{org_id}/profile-revisions", headers=approver
    ).json()
    assert [revision["revision_no"] for revision in revisions_out] == [3, 2, 1]
    assert revisions_out[1]["approval"]["active"] is False
    assert revisions_out[2]["approval"] is None

    profile = client.get(f"{BASE}/customers/{org_id}/profile", headers=approver).json()
    assert profile["current_revision"]["revision_no"] == 3
    assert profile["approved_revision"] is None


def test_import_profile_waits_for_the_revision_lock() -> None:
    """The write path must take the same advisory lock as approve."""
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    holder = None
    try:
        with engine.begin() as connection:
            org_id, _ = _create_org(connection, suffix, [_content(suffix, 1)])
        holder = engine.connect()
        transaction = holder.begin()
        holder.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"revision-approval:{org_id}:profile"},
        )
        profile = _content(suffix, 2)
        profile["company"] = f"M2-01 Approval {suffix}"

        def run_import() -> None:
            with Session(engine) as session, session.begin():
                import_profile(session, profile, allow_authorless=True)

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(run_import)
            time.sleep(0.3)
            assert not future.done()
            transaction.commit()
            future.result(timeout=10)

        with engine.connect() as connection:
            revisions = connection.execute(
                text(
                    "SELECT count(*) FROM customers.profile_revisions "
                    "WHERE customer_id = :customer_id"
                ),
                {"customer_id": org_id},
            ).scalar_one()
        assert revisions == 2
    finally:
        if holder is not None:
            holder.close()
        engine.dispose()


def test_approve_is_stale_when_a_revision_commits_under_the_lock(
    client: TestClient,
) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    holder = None
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(
                connection, suffix, [_content(suffix, 1), _content(suffix, 2)]
            )
            _, approver = _add_user(
                connection, suffix, "approver", ["REVIEWER"], [org_id]
            )
        holder = engine.connect()
        transaction = holder.begin()
        holder.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"revision-approval:{org_id}:profile"},
        )
        _append_revision(holder, org_id, 3, _content(suffix, 3))

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_approve, client, org_id, revisions[1], approver)
            time.sleep(0.3)
            assert not future.done()
            transaction.commit()
            response = future.result(timeout=10)

        assert response.status_code == 409
        with engine.connect() as connection:
            approvals = connection.execute(
                text(
                    "SELECT count(*) FROM customers.revision_approvals "
                    "WHERE revision_id = :revision_id"
                ),
                {"revision_id": revisions[1]},
            ).scalar_one()
        assert approvals == 0
    finally:
        if holder is not None:
            holder.close()
        engine.dispose()


def test_role_and_payload_validation(client: TestClient) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(connection, suffix, [_content(suffix, 1)])
            _, analyst = _add_user(
                connection, suffix, "analyst", ["ANALYST"], [org_id]
            )
            _, reviewer = _add_user(
                connection, suffix, "reviewer", ["REVIEWER"], [org_id]
            )
    finally:
        engine.dispose()

    forbidden = _approve(client, org_id, revisions[0], analyst)
    assert forbidden.status_code == 403

    injected = client.post(
        f"{BASE}/customers/{org_id}/revisions/profile:approve",
        headers=reviewer,
        json={
            "revision_id": str(revisions[0]),
            "rationale": "ok",
            "customer_id": str(org_id),
        },
    )
    assert injected.status_code == 422

    empty = _approve(client, org_id, revisions[0], reviewer, rationale="")
    assert empty.status_code == 422


def test_audit_failure_rolls_back_the_approval(client: TestClient) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(connection, suffix, [_content(suffix, 1)])
            author_id, _ = _add_user(
                connection, suffix, "author", ["REVIEWER"], [org_id]
            )
            _, approver = _add_user(
                connection, suffix, "approver", ["REVIEWER"], [org_id]
            )
            _audit_author(connection, org_id, revisions[0], author_id)
        with engine.begin() as connection:
            connection.execute(
                text("REVOKE INSERT ON governance.audit_events FROM cyberjab_app")
            )
        try:
            assert RUNTIME_URL
            tolerant = TestClient(
                create_app(
                    build_settings(
                        app_env=AppEnv.DEVELOPMENT,
                        enable_dev_identity=True,
                        database_url=RUNTIME_URL,
                    )
                ),
                raise_server_exceptions=False,
            )
            with tolerant:
                response = _approve(tolerant, org_id, revisions[0], approver)
            assert response.status_code == 500
            with engine.connect() as connection:
                stored = connection.execute(
                    text(
                        "SELECT count(*) FROM customers.revision_approvals "
                        "WHERE revision_id = :revision_id"
                    ),
                    {"revision_id": revisions[0]},
                ).scalar_one()
            assert stored == 0
        finally:
            with engine.begin() as connection:
                connection.execute(
                    text("GRANT INSERT ON governance.audit_events TO cyberjab_app")
                )
    finally:
        engine.dispose()


def test_approval_rows_are_immutable_for_every_role(client: TestClient) -> None:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id, revisions = _create_org(connection, suffix, [_content(suffix, 1)])
            author_id, _ = _add_user(
                connection, suffix, "author", ["REVIEWER"], [org_id]
            )
            _, approver = _add_user(
                connection, suffix, "approver", ["REVIEWER"], [org_id]
            )
            _audit_author(connection, org_id, revisions[0], author_id)
        assert _approve(client, org_id, revisions[0], approver).status_code == 200
        with engine.connect() as connection:
            approval_id = connection.execute(
                text(
                    "SELECT id FROM customers.revision_approvals "
                    "WHERE revision_id = :revision_id"
                ),
                {"revision_id": revisions[0]},
            ).scalar_one()
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "UPDATE customers.revision_approvals "
                        "SET rationale = 'tampered' WHERE id = :id"
                    ),
                    {"id": approval_id},
                )
            connection.rollback()
        with engine.connect() as connection:
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "DELETE FROM customers.revision_approvals WHERE id = :id"
                    ),
                    {"id": approval_id},
                )
            connection.rollback()
    finally:
        engine.dispose()


def test_revision_approvals_have_forced_rls_and_append_only_grants() -> None:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    try:
        with engine.connect() as connection:
            flags = connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls FROM pg_roles "
                    "WHERE rolname = current_user"
                )
            ).one()
            privileges = connection.execute(
                text(
                    "SELECT has_table_privilege(current_user, "
                    "'customers.revision_approvals', 'SELECT'), "
                    "has_table_privilege(current_user, "
                    "'customers.revision_approvals', 'INSERT'), "
                    "has_table_privilege(current_user, "
                    "'customers.revision_approvals', 'UPDATE'), "
                    "has_table_privilege(current_user, "
                    "'customers.revision_approvals', 'DELETE')"
                )
            ).one()
            rls = connection.execute(
                text(
                    "SELECT c.relrowsecurity, c.relforcerowsecurity "
                    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'customers' AND c.relname = 'revision_approvals'"
                )
            ).one()
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "UPDATE customers.revision_approvals "
                        "SET rationale = 'tampered' WHERE false"
                    )
                )
    finally:
        engine.dispose()

    assert flags.rolsuper is False
    assert flags.rolbypassrls is False
    assert privileges[0] is True
    assert privileges[1] is True
    assert privileges[2] is False
    assert privileges[3] is False
    assert rls.relrowsecurity is True
    assert rls.relforcerowsecurity is True
