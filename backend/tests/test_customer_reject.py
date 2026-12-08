"""REJECTED decision path: service, route, audit and concurrency (M3-02 T2)."""

from __future__ import annotations

import json
import os
import re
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
from app.modules.customers.approval_service import AUTHOR_ACTIONS
from app.modules.customers.importing import canonical_digest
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
    company = f"M3-02 reject {suffix}"
    connection.execute(
        text(
            "INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem) "
            "VALUES (:id, :name, 'aviation', ARRAY['Kazakhstan'], "
            "ARRAY['windows'], 'qradar')"
        ),
        {"id": org_id, "name": company},
    )
    # recompute_all iterates every organization and expects a profile. Keep the
    # PIR-only test tenants valid for later modules.
    profile = {
        "schema": "organization-context/v1",
        "company": company,
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": ["windows"],
        "siem": "qradar",
    }
    connection.execute(
        text(
            "INSERT INTO customers.profile_revisions "
            "(id, customer_id, revision_no, content, content_digest) "
            "VALUES (:id, :customer_id, 1, CAST(:content AS jsonb), :digest)"
        ),
        {
            "id": uuid.uuid4(),
            "customer_id": org_id,
            "content": json.dumps(profile),
            "digest": canonical_digest(profile),
        },
    )
    return org_id


def _add_user(
    connection: Any,
    suffix: str,
    key: str,
    roles: list[str],
    org_ids: list[uuid.UUID],
) -> tuple[uuid.UUID, dict[str, str]]:
    user_id = uuid.uuid4()
    email = f"m302-reject-{key}-{suffix}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :email)"
        ),
        {"id": user_id, "email": email},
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
                "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
                "VALUES (:id, :customer_id, 'read')"
            ),
            {"id": user_id, "customer_id": org_id},
        )
    return user_id, {"X-Dev-User": email}


def _pir_content(suffix: str, revision_no: int) -> dict[str, Any]:
    return {
        "schema": "priority-intel/v1",
        "customer": f"M3-02 reject {suffix}",
        "priorities": [f"priority {revision_no}"],
    }


def _append_pir(
    connection: Any,
    org_id: uuid.UUID,
    revision_no: int,
    content: dict[str, Any],
    author_id: uuid.UUID,
    *,
    author_audit: bool = True,
) -> uuid.UUID:
    revision_id = uuid.uuid4()
    digest = canonical_digest(content)
    connection.execute(
        text(
            "INSERT INTO customers.pir_revisions "
            "(id, customer_id, revision_no, content, content_digest, "
            "schema_marker, created_by) "
            "VALUES (:id, :customer_id, :revision_no, CAST(:content AS jsonb), "
            ":digest, 'priority-intel/v1', :created_by)"
        ),
        {
            "id": revision_id,
            "customer_id": org_id,
            "revision_no": revision_no,
            "content": json.dumps(content),
            "digest": digest,
            "created_by": author_id,
        },
    )
    if author_audit:
        connection.execute(
            text(
                "INSERT INTO governance.audit_events "
                "(id, actor_id, action, object_type, object_id, customer_id, "
                "revision_id, correlation_id) "
                "VALUES (:id, :actor_id, 'PIR_COMMIT', 'pir_revision', "
                ":object_id, :customer_id, :revision_id, 'fixture')"
            ),
            {
                "id": uuid.uuid4(),
                "actor_id": author_id,
                "object_id": revision_id,
                "customer_id": org_id,
                "revision_id": revision_id,
            },
        )
    return revision_id


def _decide(
    client: TestClient,
    org_id: uuid.UUID,
    revision_id: uuid.UUID,
    headers: dict[str, str],
    action: str,
    *,
    rationale: str = "independent review complete",
) -> Any:
    return client.post(
        f"{BASE}/customers/{org_id}/revisions/pir:{action}",
        headers=headers,
        json={"revision_id": str(revision_id), "rationale": rationale},
    )


@pytest.fixture()
def pir_setup(migrator_engine: Engine) -> Iterator[dict[str, Any]]:
    suffix = uuid.uuid4().hex[:10]
    with migrator_engine.begin() as connection:
        org_id = _create_org(connection, suffix)
        author_id, _ = _add_user(
            connection, suffix, "author", ["REVIEWER"], [org_id]
        )
        reviewer_id, reviewer = _add_user(
            connection, suffix, "reviewer", ["REVIEWER"], [org_id]
        )
        revision_id = _append_pir(
            connection, org_id, 1, _pir_content(suffix, 1), author_id
        )
    yield {
        "suffix": suffix,
        "org_id": org_id,
        "author_id": author_id,
        "reviewer_id": reviewer_id,
        "reviewer": reviewer,
        "revision_id": revision_id,
    }


def test_reject_pir_writes_rejected_approval_and_audit(
    client: TestClient, migrator_engine: Engine, pir_setup: dict[str, Any]
) -> None:
    request_id = f"reject-{uuid.uuid4().hex[:12]}"
    response = _decide(
        client,
        pir_setup["org_id"],
        pir_setup["revision_id"],
        {**pir_setup["reviewer"], "X-Request-ID": request_id},
        "reject",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["approval"]["decision"] == "REJECTED"
    assert body["approval"]["active"] is False
    assert body["approval"]["approver_email"] == pir_setup["reviewer"]["X-Dev-User"]

    with migrator_engine.connect() as connection:
        approval = connection.execute(
            text(
                "SELECT decision, revision_no, content_digest, approver_id "
                "FROM customers.revision_approvals WHERE revision_id = :id"
            ),
            {"id": pir_setup["revision_id"]},
        ).mappings().one()
        audit = connection.execute(
            text(
                "SELECT action, actor_id, correlation_id "
                "FROM governance.audit_events "
                "WHERE revision_id = :id AND action = 'REVISION_REJECT'"
            ),
            {"id": pir_setup["revision_id"]},
        ).mappings().one()
    assert approval["decision"] == "REJECTED"
    assert approval["revision_no"] == 1
    assert approval["content_digest"] == canonical_digest(
        _pir_content(pir_setup["suffix"], 1)
    )
    assert approval["approver_id"] == pir_setup["reviewer_id"]
    assert audit["action"] == "REVISION_REJECT"
    assert audit["actor_id"] == pir_setup["reviewer_id"]
    assert audit["correlation_id"] == request_id

    pir = client.get(
        f"{BASE}/customers/{pir_setup['org_id']}/pir",
        headers=pir_setup["reviewer"],
    ).json()
    assert pir["current_revision"]["approval"]["decision"] == "REJECTED"
    assert pir["current_revision"]["approval"]["active"] is False
    assert pir["approved_revision"] is None


def test_new_revision_has_no_approval_and_rejected_history_survives(
    client: TestClient, migrator_engine: Engine, pir_setup: dict[str, Any]
) -> None:
    assert _decide(
        client,
        pir_setup["org_id"],
        pir_setup["revision_id"],
        pir_setup["reviewer"],
        "reject",
    ).status_code == 200
    with migrator_engine.begin() as connection:
        new_revision = _append_pir(
            connection,
            pir_setup["org_id"],
            2,
            _pir_content(pir_setup["suffix"], 2),
            pir_setup["author_id"],
        )
    pir = client.get(
        f"{BASE}/customers/{pir_setup['org_id']}/pir",
        headers=pir_setup["reviewer"],
    ).json()
    assert pir["current_revision"]["id"] == str(new_revision)
    assert pir["current_revision"]["approval"] is None
    assert pir["approved_revision"] is None
    history = client.get(
        f"{BASE}/customers/{pir_setup['org_id']}/pir-revisions",
        headers=pir_setup["reviewer"],
    ).json()
    rejected = next(item for item in history if item["id"] == str(pir_setup["revision_id"]))
    assert rejected["approval"]["decision"] == "REJECTED"
    assert rejected["approval"]["active"] is False


def test_self_reject_is_forbidden_without_rows(
    client: TestClient, migrator_engine: Engine
) -> None:
    suffix = uuid.uuid4().hex[:10]
    with migrator_engine.begin() as connection:
        org_id = _create_org(connection, suffix)
        reviewer_id, reviewer = _add_user(
            connection, suffix, "self", ["REVIEWER"], [org_id]
        )
        revision_id = _append_pir(
            connection, org_id, 1, _pir_content(suffix, 1), reviewer_id
        )
    response = _decide(client, org_id, revision_id, reviewer, "reject")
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
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE revision_id = :id AND action = 'REVISION_REJECT'"
                ),
                {"id": revision_id},
            ).scalar_one()
            == 0
        )


def test_authorless_revision_is_403_for_both_decisions(
    client: TestClient, migrator_engine: Engine
) -> None:
    suffix = uuid.uuid4().hex[:10]
    with migrator_engine.begin() as connection:
        org_id = _create_org(connection, suffix)
        author_id, _ = _add_user(
            connection, suffix, "author", ["REVIEWER"], [org_id]
        )
        _, reviewer = _add_user(
            connection, suffix, "reviewer", ["REVIEWER"], [org_id]
        )
        revision_id = _append_pir(
            connection, org_id, 1, _pir_content(suffix, 1), author_id,
            author_audit=False,
        )
    for action in ("approve", "reject"):
        response = _decide(client, org_id, revision_id, reviewer, action)
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "FORBIDDEN"


def test_stale_reject_is_409(
    client: TestClient, migrator_engine: Engine, pir_setup: dict[str, Any]
) -> None:
    with migrator_engine.begin() as connection:
        _append_pir(
            connection,
            pir_setup["org_id"],
            2,
            _pir_content(pir_setup["suffix"], 2),
            pir_setup["author_id"],
        )
    response = _decide(
        client,
        pir_setup["org_id"],
        pir_setup["revision_id"],
        pir_setup["reviewer"],
        "reject",
    )
    assert response.status_code == 409, response.text
    with migrator_engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM customers.revision_approvals "
                    "WHERE revision_id = :id"
                ),
                {"id": pir_setup["revision_id"]},
            ).scalar_one()
            == 0
        )


def test_twenty_parallel_rejects_have_one_winner(
    client: TestClient, migrator_engine: Engine, pir_setup: dict[str, Any]
) -> None:
    def reject(_: int) -> Any:
        return _decide(
            client,
            pir_setup["org_id"],
            pir_setup["revision_id"],
            pir_setup["reviewer"],
            "reject",
        )

    with ThreadPoolExecutor(max_workers=20) as pool:
        responses = list(pool.map(reject, range(20)))
    statuses = [response.status_code for response in responses]
    assert statuses.count(200) == 1, statuses
    assert statuses.count(409) == 19, statuses
    assert all(status in {200, 409} for status in statuses)
    with migrator_engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM customers.revision_approvals "
                    "WHERE revision_id = :id"
                ),
                {"id": pir_setup["revision_id"]},
            ).scalar_one()
            == 1
        )


def test_second_decision_is_409_both_directions(
    client: TestClient, migrator_engine: Engine
) -> None:
    for first, second in (("reject", "approve"), ("approve", "reject")):
        suffix = uuid.uuid4().hex[:10]
        with migrator_engine.begin() as connection:
            org_id = _create_org(connection, suffix)
            author_id, _ = _add_user(
                connection, suffix, "author", ["REVIEWER"], [org_id]
            )
            _, reviewer = _add_user(
                connection, suffix, "reviewer", ["REVIEWER"], [org_id]
            )
            revision_id = _append_pir(
                connection, org_id, 1, _pir_content(suffix, 1), author_id
            )
        assert _decide(client, org_id, revision_id, reviewer, first).status_code == 200
        assert _decide(client, org_id, revision_id, reviewer, second).status_code == 409


def test_role_scope_and_payload_validation(
    client: TestClient, migrator_engine: Engine, pir_setup: dict[str, Any]
) -> None:
    suffix = uuid.uuid4().hex[:10]
    with migrator_engine.begin() as connection:
        other_org = _create_org(connection, f"other-{suffix}")
        _, steward = _add_user(
            connection, suffix, "steward", ["CUSTOMER_STEWARD"],
            [pir_setup["org_id"]],
        )
        _, outsider = _add_user(
            connection, suffix, "outsider", ["REVIEWER"], [other_org]
        )
    assert _decide(
        client, pir_setup["org_id"], pir_setup["revision_id"], steward, "reject"
    ).status_code == 403
    assert _decide(
        client, pir_setup["org_id"], pir_setup["revision_id"], outsider, "reject"
    ).status_code == 404
    assert _decide(
        client, pir_setup["org_id"], pir_setup["revision_id"],
        pir_setup["reviewer"], "reject", rationale="",
    ).status_code == 422
    injected = client.post(
        f"{BASE}/customers/{pir_setup['org_id']}/revisions/pir:reject",
        headers=pir_setup["reviewer"],
        json={
            "revision_id": str(pir_setup["revision_id"]),
            "rationale": "ok",
            "customer_id": str(pir_setup["org_id"]),
        },
    )
    assert injected.status_code == 422


def test_reject_audit_failure_rolls_back(
    migrator_engine: Engine, pir_setup: dict[str, Any]
) -> None:
    with migrator_engine.begin() as connection:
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
            response = _decide(
                tolerant,
                pir_setup["org_id"],
                pir_setup["revision_id"],
                pir_setup["reviewer"],
                "reject",
            )
        assert response.status_code == 500
        with migrator_engine.connect() as connection:
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM customers.revision_approvals "
                        "WHERE revision_id = :id"
                    ),
                    {"id": pir_setup["revision_id"]},
                ).scalar_one()
                == 0
            )
    finally:
        with migrator_engine.begin() as connection:
            connection.execute(
                text("GRANT INSERT ON governance.audit_events TO cyberjab_app")
            )


def test_sql_policy_actions_match_author_actions_per_entity(
    migrator_engine: Engine,
) -> None:
    with migrator_engine.connect() as connection:
        definition = str(
            connection.execute(
                text(
                    "SELECT with_check FROM pg_policies "
                    "WHERE schemaname = 'customers' "
                    "AND tablename = 'revision_approvals' "
                    "AND policyname = 'revision_approvals_insert'"
                )
            ).scalar_one()
        )

    def branch(entity: str) -> set[str]:
        match = re.search(
            rf"WHEN '{entity}'::text\s+THEN\s+ARRAY\[(.*?)\]",
            definition,
            flags=re.IGNORECASE | re.DOTALL,
        )
        assert match is not None, f"policy has no {entity} branch"
        return set(re.findall(r"'([A-Z][A-Z_]+)'", match.group(1)))

    for entity, actions in AUTHOR_ACTIONS.items():
        assert branch(entity) == set(actions), entity

    quoted = set(re.findall(r"'([A-Z][A-Z_]+)'", definition))
    expected = {action for actions in AUTHOR_ACTIONS.values() for action in actions}
    assert quoted == expected
