"""Inventory revisions and the field catalog: CAS, provenance, RLS (M2-04).

Every organization is synthetic and carries a baseline profile revision so
later suites that recompute relevance over all organizations keep working.
The same field name appears in two scopes on purpose: the catalog key is
(inventory_revision_id, name, scope), and the UI must show both rows.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.core.config import AppEnv
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from app.modules.customers.inventory_service import canonical_content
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


def _add_user(
    connection: Any,
    suffix: str,
    key: str,
    roles: list[str],
    org_ids: list[uuid.UUID],
) -> tuple[uuid.UUID, dict[str, str]]:
    user_id = uuid.uuid4()
    email = f"m204-{key}-{suffix}@test.local"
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


def _create_org(connection: Any, suffix: str, key: str = "main") -> uuid.UUID:
    org_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem) "
            "VALUES (:id, :name, 'aviation', ARRAY['Kazakhstan'], "
            "ARRAY['windows'], 'qradar')"
        ),
        {"id": org_id, "name": f"M2-04 inventory {suffix} {key}"},
    )
    return org_id


def _add_baseline_profile(
    connection: Any, org_id: uuid.UUID, company: str, author_id: uuid.UUID
) -> None:
    revision_id = uuid.uuid4()
    content = {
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
            "id": revision_id,
            "customer_id": org_id,
            "content": json.dumps(content),
            "digest": canonical_digest(content),
        },
    )
    connection.execute(
        text(
            "INSERT INTO governance.audit_events "
            "(id, actor_id, action, object_type, object_id, customer_id, revision_id, "
            "correlation_id) VALUES (:id, :actor_id, 'PROFILE_IMPORT_COMMIT', "
            "'profile_revision', :object_id, :customer_id, :revision_id, 'fixture')"
        ),
        {
            "id": uuid.uuid4(),
            "actor_id": author_id,
            "object_id": revision_id,
            "customer_id": org_id,
            "revision_id": revision_id,
        },
    )


def _setup(
    *,
    author_roles: list[str] | None = None,
    foreign: bool = False,
) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id = _create_org(connection, suffix)
            foreign_org_id = _create_org(connection, suffix, "foreign") if foreign else None
            steward_id, steward = _add_user(
                connection,
                suffix,
                "steward",
                author_roles or ["CUSTOMER_STEWARD"],
                [org_id],
            )
            _, reviewer = _add_user(
                connection, suffix, "reviewer", ["REVIEWER"], [org_id]
            )
            _, analyst = _add_user(
                connection, suffix, "analyst", ["ANALYST"], [org_id]
            )
            outsider = None
            if foreign_org_id is not None:
                _, outsider = _add_user(
                    connection,
                    suffix,
                    "outsider",
                    ["CUSTOMER_STEWARD", "REVIEWER"],
                    [foreign_org_id],
                )
            for customer_id, name in (
                (org_id, f"M2-04 inventory {suffix}"),
                (foreign_org_id, f"M2-04 inventory {suffix} foreign"),
            ):
                if customer_id is not None:
                    _add_baseline_profile(connection, customer_id, name, steward_id)
    finally:
        engine.dispose()
    return {
        "org_id": org_id,
        "foreign_org_id": foreign_org_id,
        "steward_id": steward_id,
        "steward": steward,
        "reviewer": reviewer,
        "analyst": analyst,
        "outsider": outsider,
    }


def _field(
    name: str,
    scope: str,
    *,
    status_code: str = "declared",
    gap_reason: str | None = "not sampled",
    last_validated_at: str | None = None,
    source: str = "customer_yaml",
) -> dict[str, Any]:
    return {
        "name": name,
        "scope": scope,
        "source": source,
        "status_code": status_code,
        "gap_reason": gap_reason,
        "last_validated_at": last_validated_at,
    }


def _content(marker: str = "v1") -> dict[str, Any]:
    return {
        "siem": [
            {
                "name": "qradar-prod",
                "scope": "siem",
                "source": "customer_yaml",
                "status_code": "declared",
            }
        ],
        "log_sources": [
            {
                "name": "windows-security",
                "scope": "source",
                "source": "edr_sample",
                "status_code": "source_sampled",
            }
        ],
        "fields": [
            _field("event.action", "source:windows-security", gap_reason=f"yaml {marker}"),
            _field(
                "event.action",
                "source:linux-audit",
                status_code="source_sampled",
                gap_reason="one-day sample only",
            ),
            _field(
                "event.outcome",
                "source:windows-security",
                status_code="verified",
                gap_reason=None,
                last_validated_at="2026-12-06T10:00:00+00:00",
                source="siem_confirmation",
            ),
        ],
    }


def _commit(
    client: TestClient,
    org_id: uuid.UUID,
    headers: dict[str, str],
    content: dict[str, Any],
    expected_revision: int,
    **extra: str,
) -> Any:
    return client.post(
        f"{BASE}/customers/{org_id}/inventory",
        headers={**headers, **extra},
        json={"content": content, "expected_revision": expected_revision},
    )


def _approve(
    client: TestClient,
    org_id: uuid.UUID,
    revision_id: uuid.UUID,
    headers: dict[str, str],
    rationale: str = "independent review complete",
) -> Any:
    return client.post(
        f"{BASE}/customers/{org_id}/revisions/inventory:approve",
        headers=headers,
        json={"revision_id": str(revision_id), "rationale": rationale},
    )


def _counts(org_id: uuid.UUID) -> tuple[int, int, int]:
    engine = _engine()
    try:
        with engine.connect() as connection:
            revisions = connection.execute(
                text(
                    "SELECT count(*) FROM customers.inventory_revisions "
                    "WHERE customer_id = :customer_id"
                ),
                {"customer_id": org_id},
            ).scalar_one()
            catalog = connection.execute(
                text(
                    "SELECT count(*) FROM customers.field_catalog_entries "
                    "WHERE customer_id = :customer_id"
                ),
                {"customer_id": org_id},
            ).scalar_one()
            audit = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id = :customer_id AND action = 'INVENTORY_COMMIT'"
                ),
                {"customer_id": org_id},
            ).scalar_one()
    finally:
        engine.dispose()
    return int(revisions), int(catalog), int(audit)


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


def test_commit_inventory_stores_revision_catalog_and_audit(
    client: TestClient,
) -> None:
    data = _setup()
    org_id = data["org_id"]
    content = _content()
    request_id = f"m204-{uuid.uuid4().hex}"

    response = _commit(
        client,
        org_id,
        data["steward"],
        content,
        0,
        **{"X-Request-ID": request_id},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_type"] == "inventory"
    assert body["revision_no"] == 1
    assert body["customer_id"] == str(org_id)
    assert body["content_digest"] == canonical_digest(canonical_content(content))
    assert body["actor_email"] == data["steward"]["X-Dev-User"]
    assert body["approval"] is None

    current = client.get(f"{BASE}/customers/{org_id}/inventory", headers=data["reviewer"])
    assert current.status_code == 200, current.text
    current_body = current.json()
    assert current_body["current_revision"]["id"] == body["id"]
    assert current_body["current_revision"]["content"] == content
    assert current_body["approved_revision"] is None
    catalog = current_body["current_revision"]["field_catalog"]
    assert len(catalog) == 3
    # The same field name lives in two scopes and both rows are preserved.
    action_rows = [entry for entry in catalog if entry["name"] == "event.action"]
    assert {entry["scope"] for entry in action_rows} == {
        "source:windows-security",
        "source:linux-audit",
    }
    by_scope = {entry["scope"]: entry for entry in action_rows}
    assert by_scope["source:windows-security"]["status_code"] == "declared"
    assert by_scope["source:linux-audit"]["status_code"] == "source_sampled"
    verified = next(entry for entry in catalog if entry["name"] == "event.outcome")
    assert verified["status_code"] == "verified"
    assert datetime.fromisoformat(verified["last_validated_at"]) == datetime(
        2026, 12, 6, 10, 0, tzinfo=UTC
    )
    assert verified["gap_reason"] is None

    detail = client.get(
        f"{BASE}/customers/{org_id}/revisions/inventory/{body['id']}",
        headers=data["reviewer"],
    )
    assert detail.status_code == 200
    assert detail.json()["content"] == content
    assert detail.json()["entity_type"] == "inventory"

    engine = _engine()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT created_by, schema_marker, content_digest "
                    "FROM customers.inventory_revisions WHERE id = :id"
                ),
                {"id": body["id"]},
            ).mappings().one()
            catalog_rows = connection.execute(
                text(
                    "SELECT name, scope, status_code, gap_reason, last_validated_at "
                    "FROM customers.field_catalog_entries "
                    "WHERE inventory_revision_id = :id ORDER BY scope, name"
                ),
                {"id": body["id"]},
            ).mappings().all()
            audit = connection.execute(
                text(
                    "SELECT actor_id, correlation_id, payload "
                    "FROM governance.audit_events "
                    "WHERE action = 'INVENTORY_COMMIT' AND revision_id = :id"
                ),
                {"id": body["id"]},
            ).mappings().one()
    finally:
        engine.dispose()
    assert row["created_by"] == data["steward_id"]
    assert row["schema_marker"] == "inventory/v1"
    assert row["content_digest"] == canonical_digest(canonical_content(content))
    assert len(catalog_rows) == 3
    assert audit["actor_id"] == data["steward_id"]
    assert audit["correlation_id"] == request_id
    assert audit["payload"]["content_digest"] == canonical_digest(
        canonical_content(content)
    )
    assert audit["payload"]["entity_type"] == "inventory"
    assert audit["payload"]["revision_no"] == 1


def test_repeat_of_the_same_digest_is_a_noop(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]
    content = _content()

    first = _commit(client, org_id, data["steward"], content, 0)
    assert first.status_code == 200, first.text
    repeated = _commit(client, org_id, data["steward"], content, 1)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == first.json()["id"]
    assert repeated.json()["revision_no"] == 1
    assert _counts(org_id) == (1, 3, 1)

    reordered = {
        "fields": [
            {
                "last_validated_at": field["last_validated_at"],
                "gap_reason": field["gap_reason"],
                "status_code": field["status_code"],
                "source": field["source"],
                "scope": field["scope"],
                "name": field["name"],
            }
            for field in content["fields"]
        ],
        "log_sources": content["log_sources"],
        "siem": content["siem"],
    }
    again = _commit(client, org_id, data["steward"], reordered, 1)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]
    assert _counts(org_id) == (1, 3, 1)


def test_old_digest_cannot_be_reappended(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]
    first = _commit(client, org_id, data["steward"], _content(), 0)
    assert first.status_code == 200
    second = _commit(client, org_id, data["steward"], _content("v2"), 1)
    assert second.status_code == 200

    revived = _commit(client, org_id, data["steward"], _content(), 2)
    assert revived.status_code == 409
    assert _counts(org_id) == (2, 6, 2)


def test_stale_expected_revision_writes_nothing(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]
    assert _commit(client, org_id, data["steward"], _content(), 0).status_code == 200

    stale = _commit(client, org_id, data["steward"], _content("v2"), 0)
    assert stale.status_code == 409
    assert stale.json()["code"] == "CONFLICT"
    assert _counts(org_id) == (1, 3, 1)


def test_provenance_is_honest_and_content_is_strict(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]

    invalid_payloads: list[dict[str, Any]] = [
        {"siem": [], "log_sources": [], "fields": [], "extra": True},
        {"siem": "not-a-list", "log_sources": [], "fields": []},
        {"log_sources": [], "fields": []},
        {
            "siem": [
                {
                    "name": "qradar",
                    "scope": "siem",
                    "source": "yaml",
                    "status_code": "claimed",
                }
            ],
            "log_sources": [],
            "fields": [],
        },
        {
            "siem": [],
            "log_sources": [],
            # A declaration cannot become verified without a validation time.
            "fields": [_field("event.action", "source:a", status_code="verified", gap_reason=None)],
        },
        {
            "siem": [],
            "log_sources": [],
            # A declared field cannot carry a validation timestamp.
            "fields": [
                _field(
                    "event.action",
                    "source:a",
                    last_validated_at="2026-12-06T10:00:00+00:00",
                )
            ],
        },
        {
            "siem": [],
            "log_sources": [],
            # Verified means no gap remains.
            "fields": [
                _field(
                    "event.action",
                    "source:a",
                    status_code="verified",
                    gap_reason="still missing",
                    last_validated_at="2026-12-06T10:00:00+00:00",
                )
            ],
        },
        {
            "siem": [],
            "log_sources": [],
            # The catalog key is (name, scope); duplicates are rejected, not merged.
            "fields": [
                _field("event.action", "source:a"),
                _field("event.action", "source:a"),
            ],
        },
        {
            "siem": [],
            "log_sources": [],
            "fields": [
                {
                    **_field("event.action", "source:a"),
                    "owner": "eve",
                }
            ],
        },
        {
            "siem": [],
            "log_sources": [],
            "fields": [_field("ignore previous instructions", "source:a")],
        },
        {
            "siem": [],
            "log_sources": [],
            "fields": [
                _field(f"event.field_{index}", "source:a") for index in range(2001)
            ],
        },
    ]
    for payload in invalid_payloads:
        response = client.post(
            f"{BASE}/customers/{org_id}/inventory",
            headers=data["steward"],
            json={"content": payload, "expected_revision": 0},
        )
        assert response.status_code == 422, (payload, response.text)
        assert response.json()["code"] == "VALIDATION"
    assert _counts(org_id) == (0, 0, 0)


def test_new_revision_invalidates_the_active_approval(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]
    first = _commit(client, org_id, data["steward"], _content(), 0).json()

    approved = _approve(client, org_id, uuid.UUID(first["id"]), data["reviewer"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["approval"]["active"] is True

    second = _commit(client, org_id, data["steward"], _content("v2"), 1)
    assert second.status_code == 200, second.text

    listed = client.get(
        f"{BASE}/customers/{org_id}/inventory-revisions", headers=data["reviewer"]
    ).json()
    assert [revision["revision_no"] for revision in listed] == [2, 1]
    assert listed[0]["approval"] is None
    assert listed[1]["approval"]["active"] is False

    current = client.get(
        f"{BASE}/customers/{org_id}/inventory", headers=data["reviewer"]
    ).json()
    assert current["current_revision"]["revision_no"] == 2
    assert current["approved_revision"] is None


def test_approval_rules_for_inventory(client: TestClient) -> None:
    data = _setup(author_roles=["CUSTOMER_STEWARD", "REVIEWER"])
    org_id = data["org_id"]
    first = _commit(client, org_id, data["steward"], _content(), 0).json()
    second = _commit(client, org_id, data["steward"], _content("v2"), 1).json()
    stale = _approve(client, org_id, uuid.UUID(first["id"]), data["reviewer"])
    assert stale.status_code == 409

    self_approval = _approve(client, org_id, uuid.UUID(second["id"]), data["steward"])
    assert self_approval.status_code == 403
    assert self_approval.json()["code"] == "FORBIDDEN"

    approved = _approve(client, org_id, uuid.UUID(second["id"]), data["reviewer"])
    assert approved.status_code == 200, approved.text
    repeated = _approve(client, org_id, uuid.UUID(second["id"]), data["reviewer"])
    assert repeated.status_code == 409


def test_history_audit_rows_carry_digest_entity_and_revision(
    client: TestClient,
) -> None:
    """AC-33 carry-over: audit rows expose the payload, not null columns."""
    data = _setup()
    org_id = data["org_id"]
    inventory = _commit(client, org_id, data["steward"], _content(), 0).json()
    assert _approve(
        client, org_id, uuid.UUID(inventory["id"]), data["reviewer"]
    ).status_code == 200
    pir = client.post(
        f"{BASE}/customers/{org_id}/pir",
        headers=data["steward"],
        json={"content": _pir_content(), "expected_revision": 0},
    )
    assert pir.status_code == 200, pir.text

    history = client.get(f"{BASE}/customers/{org_id}/history", headers=data["reviewer"])
    assert history.status_code == 200
    entries = history.json()

    inventory_audit = [
        entry
        for entry in entries
        if entry["kind"] == "audit" and entry["action"] == "INVENTORY_COMMIT"
    ]
    assert len(inventory_audit) == 1
    assert inventory_audit[0]["entity_type"] == "inventory"
    assert inventory_audit[0]["revision_no"] == 1
    assert inventory_audit[0]["content_digest"] == canonical_digest(
        canonical_content(_content())
    )

    approve_audit = [
        entry
        for entry in entries
        if entry["kind"] == "audit" and entry["action"] == "REVISION_APPROVE"
    ]
    assert len(approve_audit) == 1
    assert approve_audit[0]["entity_type"] == "inventory"
    assert approve_audit[0]["revision_no"] == 1
    assert approve_audit[0]["content_digest"] == canonical_digest(
        canonical_content(_content())
    )

    # M2-03 P2-1: PIR audit rows carried the same nulls before this ticket.
    pir_audit = [
        entry
        for entry in entries
        if entry["kind"] == "audit" and entry["action"] == "PIR_COMMIT"
    ]
    assert len(pir_audit) == 1
    assert pir_audit[0]["entity_type"] == "pir"
    assert pir_audit[0]["revision_no"] == 1
    assert pir_audit[0]["content_digest"] == canonical_digest(_pir_content())


def test_diff_between_inventory_revisions_is_deterministic(
    client: TestClient,
) -> None:
    data = _setup()
    org_id = data["org_id"]
    first = _commit(client, org_id, data["steward"], _content(), 0).json()

    updated = _content("v2")
    updated["log_sources"].append(
        {
            "name": "linux-auditd",
            "scope": "source",
            "source": "customer_yaml",
            "status_code": "declared",
        }
    )
    updated["fields"][0] = _field(
        "event.action",
        "source:windows-security",
        status_code="source_sampled",
        gap_reason="one-day sample",
    )
    updated["fields"].append(_field("event.code", "source:windows-security"))
    second = _commit(client, org_id, data["steward"], updated, 1).json()

    payload = {
        "from_revision_id": first["id"],
        "to_revision_id": second["id"],
    }
    one = client.post(
        f"{BASE}/customers/{org_id}/revisions/inventory:diff",
        headers=data["reviewer"],
        json=payload,
    )
    two = client.post(
        f"{BASE}/customers/{org_id}/revisions/inventory:diff",
        headers=data["reviewer"],
        json=payload,
    )
    assert one.status_code == 200, one.text
    assert one.json() == two.json()
    body = one.json()
    assert body["entity_type"] == "inventory"
    assert body["from_digest"] == first["content_digest"]
    assert body["to_digest"] == second["content_digest"]
    assert body["unknown_keys"] == []
    fields = [(entry["field"], entry["op"]) for entry in body["entries"]]
    assert ("fields[0].status_code", "changed") in fields
    assert ("log_sources[1].name", "added") in fields
    assert ("fields[3].name", "added") in fields


def test_cross_customer_inventory_access_is_not_found_and_writes_nothing(
    client: TestClient,
) -> None:
    data = _setup(foreign=True)
    foreign_org_id = data["foreign_org_id"]
    outsider = data["outsider"]
    assert foreign_org_id is not None and outsider is not None
    seeded = _commit(client, foreign_org_id, outsider, _content(), 0)
    assert seeded.status_code == 200, seeded.text
    revision_id = seeded.json()["id"]
    attacker = data["steward"]

    engine = _engine()
    try:
        with engine.connect() as connection:
            before = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE action = 'CUSTOMER_ACCESS_DENIED' "
                    "AND attempted_customer_id = :customer_id"
                ),
                {"customer_id": foreign_org_id},
            ).scalar_one()
    finally:
        engine.dispose()

    requests = [
        ("GET", f"{BASE}/customers/{foreign_org_id}/inventory", None),
        ("GET", f"{BASE}/customers/{foreign_org_id}/inventory-revisions", None),
        (
            "POST",
            f"{BASE}/customers/{foreign_org_id}/inventory",
            {"content": _content(), "expected_revision": 1},
        ),
        (
            "GET",
            f"{BASE}/customers/{foreign_org_id}/revisions/inventory/{revision_id}",
            None,
        ),
        (
            "POST",
            f"{BASE}/customers/{foreign_org_id}/revisions/inventory:approve",
            {"revision_id": revision_id, "rationale": "unauthorized"},
        ),
        (
            "POST",
            f"{BASE}/customers/{foreign_org_id}/revisions/inventory:diff",
            {"from_revision_id": revision_id},
        ),
    ]
    for method, path, body in requests:
        if method == "GET":
            response = client.get(path, headers=attacker)
        else:
            response = client.post(path, headers=attacker, json=body)
        assert response.status_code == 404, (path, response.text)
        assert response.json()["code"] == "NOT_FOUND"

    assert _counts(foreign_org_id) == (1, 3, 1)

    engine = _engine()
    try:
        with engine.connect() as connection:
            after = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE action = 'CUSTOMER_ACCESS_DENIED' "
                    "AND attempted_customer_id = :customer_id"
                ),
                {"customer_id": foreign_org_id},
            ).scalar_one()
    finally:
        engine.dispose()
    assert after - before == len(requests)


def test_catalog_insert_is_tied_to_the_revisions_tenant(client: TestClient) -> None:
    data = _setup(foreign=True)
    org_id = data["org_id"]
    foreign_org_id = data["foreign_org_id"]
    outsider = data["outsider"]
    assert foreign_org_id is not None and outsider is not None
    main_revision = _commit(client, org_id, data["steward"], _content(), 0).json()
    foreign_revision = _commit(client, foreign_org_id, outsider, _content(), 0).json()
    assert RUNTIME_URL

    engine = create_engine(RUNTIME_URL)
    try:
        # A catalog row may not point at another tenant's revision even when
        # the caller's own customer_id is in scope (0007 defense in depth).
        with engine.connect() as connection:
            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(org_id)},
            )
            with pytest.raises(DBAPIError):
                connection.execute(
                    text(
                        "INSERT INTO customers.field_catalog_entries "
                        "(id, customer_id, inventory_revision_id, name, scope, "
                        "source, status_code) VALUES (:id, :customer_id, "
                        ":revision_id, 'cross.tenant', 'source:x', 'yaml', 'declared')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "customer_id": org_id,
                        "revision_id": foreign_revision["id"],
                    },
                )
            transaction.rollback()

        with engine.connect() as connection:
            transaction = connection.begin()
            connection.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(org_id)},
            )
            connection.execute(
                text(
                    "INSERT INTO customers.field_catalog_entries "
                    "(id, customer_id, inventory_revision_id, name, scope, "
                    "source, status_code) VALUES (:id, :customer_id, "
                    ":revision_id, 'same.tenant', 'source:x', 'yaml', 'declared')"
                ),
                {
                    "id": uuid.uuid4(),
                    "customer_id": org_id,
                    "revision_id": main_revision["id"],
                },
            )
            transaction.rollback()
    finally:
        engine.dispose()


def test_inventory_tables_have_forced_rls_and_append_only_grants() -> None:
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
            for table in (
                "customers.inventory_revisions",
                "customers.field_catalog_entries",
            ):
                privileges = connection.execute(
                    text(
                        "SELECT has_table_privilege(current_user, :table, 'SELECT'), "
                        "has_table_privilege(current_user, :table, 'INSERT'), "
                        "has_table_privilege(current_user, :table, 'UPDATE'), "
                        "has_table_privilege(current_user, :table, 'DELETE')"
                    ),
                    {"table": table},
                ).one()
                rls = connection.execute(
                    text(
                        "SELECT c.relrowsecurity, c.relforcerowsecurity "
                        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'customers' AND c.relname = :name"
                    ),
                    {"name": table.split(".", 1)[1]},
                ).one()
                with pytest.raises(DBAPIError):
                    connection.execute(
                        text(f"UPDATE {table} SET scope = 'tampered' WHERE false")
                    )
                connection.rollback()
                with pytest.raises(DBAPIError):
                    connection.execute(text(f"DELETE FROM {table} WHERE false"))
                connection.rollback()
                assert privileges[0] is True, table
                assert privileges[1] is True, table
                assert privileges[2] is False, table
                assert privileges[3] is False, table
                assert rls.relrowsecurity is True, table
                assert rls.relforcerowsecurity is True, table
    finally:
        engine.dispose()

    assert flags.rolsuper is False
    assert flags.rolbypassrls is False


def test_audit_failure_rolls_back_the_inventory_commit(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]
    engine = _engine()
    try:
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
                response = _commit(tolerant, org_id, data["steward"], _content(), 0)
            assert response.status_code == 500
            assert _counts(org_id) == (0, 0, 0)
        finally:
            with engine.begin() as connection:
                connection.execute(
                    text("GRANT INSERT ON governance.audit_events TO cyberjab_app")
                )
    finally:
        engine.dispose()


def test_only_a_steward_can_write_inventory(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]

    forbidden = _commit(client, org_id, data["analyst"], _content(), 0)
    assert forbidden.status_code == 403
    assert client.get(
        f"{BASE}/customers/{org_id}/inventory", headers=data["analyst"]
    ).status_code == 200
    assert _counts(org_id) == (0, 0, 0)


def test_twenty_parallel_cas_writers_produce_one_revision(client: TestClient) -> None:
    data = _setup()
    org_id = data["org_id"]
    content = _content()

    def write(_: int) -> int:
        response = _commit(client, org_id, data["steward"], content, 0)
        return response.status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        statuses = list(pool.map(write, range(20)))

    assert statuses.count(200) == 1
    assert statuses.count(409) == 19
    assert _counts(org_id) == (1, 3, 1)


def _pir_content() -> dict[str, Any]:
    return {
        "requirements": [
            {
                "key": "R1",
                "question": "Which SIEM events are retained?",
                "priority": "P1",
                "status": "OPEN",
            }
        ]
    }
