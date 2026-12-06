"""Relevance v2 reassessment: CAS, approved context, no-op and audit (M2-05)."""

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
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.main import create_app
from app.modules.customers.importing import canonical_digest
from app.modules.customers.inventory_service import (
    canonical_content,
)
from app.modules.customers.inventory_service import (
    normalize_content as normalize_inventory,
)
from app.modules.relevance.service import recompute_all
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")

pytestmark = pytest.mark.skipif(
    not (RUNTIME_URL and MIGRATOR_URL),
    reason="TEST_DATABASE_URL / TEST_DATABASE_URL_MIGRATOR are not set",
)

BASE = "/api/analyst/v1"
SYNTHETIC_PLATFORM = "m2-05-synthetic-platform"


def _engine() -> Engine:
    assert MIGRATOR_URL
    return create_engine(MIGRATOR_URL)


def _recompute() -> None:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with Session(engine) as session, session.begin():
            recompute_all(session)
    finally:
        engine.dispose()


def _add_user(
    connection: Any,
    suffix: str,
    key: str,
    roles: list[str],
    org_ids: list[uuid.UUID],
) -> tuple[uuid.UUID, dict[str, str]]:
    user_id = uuid.uuid4()
    email = f"m205-{key}-{suffix}@test.local"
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
            "ARRAY['m2-05-synthetic-platform'], 'qradar')"
        ),
        {"id": org_id, "name": f"M2-05 reassess {suffix} {key}"},
    )
    return org_id


def _profile_content(suffix: str) -> dict[str, Any]:
    return {
        "schema": "organization-context/v1",
        "company": f"Reassess {suffix}",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": [SYNTHETIC_PLATFORM],
        "siem": "qradar",
    }


def _append_profile(
    connection: Any,
    org_id: uuid.UUID,
    content: dict[str, Any],
    author_id: uuid.UUID,
    *,
    revision_no: int = 1,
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
    return revision_id


def _v1_factors() -> list[dict[str, str]]:
    return [
        {
            "factor": "platform",
            "state": "MATCH",
            "evidence_field": "platforms",
            "evidence_value": "windows",
            "explanation": "Seeded v1 factor.",
        },
        {
            "factor": "sector",
            "state": "MATCH",
            "evidence_field": "sector",
            "evidence_value": "aviation",
            "explanation": "Seeded v1 factor.",
        },
        {
            "factor": "geography",
            "state": "MATCH",
            "evidence_field": "geo",
            "evidence_value": "Kazakhstan",
            "explanation": "Seeded v1 factor.",
        },
        {
            "factor": "siem_inventory",
            "state": "UNKNOWN",
            "evidence_field": "siem",
            "evidence_value": "-",
            "explanation": "Seeded v1 factor.",
        },
    ]


def _seed_match(
    connection: Any,
    org_id: uuid.UUID,
    profile_revision_id: uuid.UUID,
    suffix: str,
) -> tuple[uuid.UUID, uuid.UUID]:
    report_id = uuid.uuid4()
    report_revision_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO intelligence.reports (id, source_key) VALUES (:id, :key)"
        ),
        {"id": report_id, "key": f"m2-05-report-{suffix}"},
    )
    connection.execute(
        text(
            "INSERT INTO intelligence.report_revisions "
            "(id, report_id, revision_no, title, summary, affected_platforms, "
            "applicability, sectors, geography, content_digest) "
            "VALUES (:id, :report_id, 1, :title, 'Synthetic advisory', "
            "ARRAY['m2-05-synthetic-platform'], 'exhaustive', ARRAY['aviation'], "
            "ARRAY['Kazakhstan'], :digest)"
        ),
        {
            "id": report_revision_id,
            "report_id": report_id,
            "title": f"Synthetic advisory {suffix}",
            "digest": canonical_digest({"report": suffix}),
        },
    )
    match_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    factors = _v1_factors()
    connection.execute(
        text(
            "INSERT INTO relevance.matches (id, customer_id, report_id) "
            "VALUES (:id, :customer_id, :report_id)"
        ),
        {"id": match_id, "customer_id": org_id, "report_id": report_id},
    )
    connection.execute(
        text(
            "INSERT INTO relevance.match_revisions "
            "(id, match_id, customer_id, report_id, report_revision_id, "
            "profile_revision_id, revision_no, rule_version, outcome, rationale, "
            "factors, content_digest, actor) "
            "VALUES (:id, :match_id, :customer_id, :report_id, :report_revision_id, "
            ":profile_revision_id, 1, 'relevance-v1', 'MATCH', 'Seeded v1 match', "
            "CAST(:factors AS jsonb), :digest, 'system')"
        ),
        {
            "id": revision_id,
            "match_id": match_id,
            "customer_id": org_id,
            "report_id": report_id,
            "report_revision_id": report_revision_id,
            "profile_revision_id": profile_revision_id,
            "factors": json.dumps(factors),
            "digest": canonical_digest({"seed": suffix}),
        },
    )
    connection.execute(
        text(
            "UPDATE relevance.matches SET current_revision_id = :revision_id "
            "WHERE id = :match_id"
        ),
        {"revision_id": revision_id, "match_id": match_id},
    )
    return match_id, report_id


def _append_report_revision(
    connection: Any,
    report_id: uuid.UUID,
    *,
    revision_no: int,
    suffix: str,
    platforms: list[str] | None = None,
) -> uuid.UUID:
    revision_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO intelligence.report_revisions "
            "(id, report_id, revision_no, title, summary, affected_platforms, "
            "applicability, sectors, geography, content_digest) "
            "VALUES (:id, :report_id, :revision_no, :title, 'Synthetic update', "
            ":platforms, 'exhaustive', ARRAY['aviation'], "
            "ARRAY['Kazakhstan'], :digest)"
        ),
        {
            "id": revision_id,
            "report_id": report_id,
            "revision_no": revision_no,
            "title": f"Synthetic advisory {suffix} r{revision_no}",
            "platforms": platforms or ["m2-05-synthetic-platform"],
            "digest": canonical_digest(
                {"report": suffix, "revision": revision_no, "platforms": platforms}
            ),
        },
    )
    return revision_id


def _approve(
    client: TestClient,
    org_id: uuid.UUID,
    entity_type: str,
    revision_id: uuid.UUID,
    headers: dict[str, str],
) -> None:
    response = client.post(
        f"{BASE}/customers/{org_id}/revisions/{entity_type}:approve",
        headers=headers,
        json={"revision_id": str(revision_id), "rationale": "independent review"},
    )
    assert response.status_code == 200, response.text


def _pir(
    client: TestClient,
    org_id: uuid.UUID,
    headers: dict[str, str],
    reviewer: dict[str, str],
    *,
    expected_revision: int = 0,
) -> uuid.UUID:
    response = client.post(
        f"{BASE}/customers/{org_id}/pir",
        headers=headers,
        json={
            "content": {
                "requirements": [
                    {
                        "key": "R1",
                        "question": "Which events are retained?",
                        "priority": "P1",
                        "status": "OPEN",
                    }
                ]
            },
            "expected_revision": expected_revision,
        },
    )
    assert response.status_code == 200, response.text
    revision_id = uuid.UUID(response.json()["id"])
    _approve(client, org_id, "pir", revision_id, reviewer)
    return revision_id


def _inventory(
    client: TestClient,
    org_id: uuid.UUID,
    headers: dict[str, str],
    reviewer: dict[str, str],
    *,
    expected_revision: int = 0,
) -> uuid.UUID:
    response = client.post(
        f"{BASE}/customers/{org_id}/inventory",
        headers=headers,
        json={"content": _inventory_content(), "expected_revision": expected_revision},
    )
    assert response.status_code == 200, response.text
    revision_id = uuid.UUID(response.json()["id"])
    _approve(client, org_id, "inventory", revision_id, reviewer)
    return revision_id


def _inventory_content(marker: str = "v1") -> dict[str, Any]:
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
            {
                "name": "event.outcome",
                "scope": "source:windows-security",
                "source": "siem_confirmation",
                "status_code": "verified",
                "gap_reason": None,
                "last_validated_at": "2026-12-06T10:00:00+00:00",
            },
            {
                "name": "event.action",
                "scope": "source:windows-security",
                "source": "customer_yaml",
                "status_code": "declared",
                "gap_reason": f"yaml {marker}",
                "last_validated_at": None,
            },
            {
                "name": "event.action",
                "scope": "source:linux-audit",
                "source": "customer_yaml",
                "status_code": "source_sampled",
                "gap_reason": "one-day sample",
                "last_validated_at": None,
            },
        ],
    }


def _setup(
    client: TestClient,
    *,
    full_context: bool = True,
    profile_approved: bool = True,
    foreign: bool = False,
) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:10]
    engine = _engine()
    try:
        with engine.begin() as connection:
            org_id = _create_org(connection, suffix)
            foreign_org_id = (
                _create_org(connection, suffix, "foreign") if foreign else None
            )
            steward_id, steward = _add_user(
                connection, suffix, "steward", ["CUSTOMER_STEWARD"], [org_id]
            )
            analyst_id, analyst = _add_user(
                connection, suffix, "analyst", ["ANALYST"], [org_id]
            )
            _, reviewer = _add_user(
                connection, suffix, "reviewer", ["REVIEWER"], [org_id]
            )
            outsider = None
            if foreign_org_id is not None:
                _, outsider = _add_user(
                    connection,
                    suffix,
                    "outsider",
                    ["ANALYST"],
                    [foreign_org_id],
                )
            profile_revision_id = _append_profile(
                connection,
                org_id,
                _profile_content(suffix),
                steward_id,
            )
            if foreign_org_id is not None:
                _append_profile(
                    connection,
                    foreign_org_id,
                    _profile_content(f"{suffix}-foreign"),
                    steward_id,
                )
            match_id, report_id = _seed_match(
                connection, org_id, profile_revision_id, suffix
            )
    finally:
        engine.dispose()

    if profile_approved:
        _approve(client, org_id, "profile", profile_revision_id, reviewer)
    pir_revision_id = None
    inventory_revision_id = None
    if full_context:
        pir_revision_id = _pir(client, org_id, steward, reviewer)
        inventory_revision_id = _inventory(client, org_id, steward, reviewer)

    return {
        "suffix": suffix,
        "org_id": org_id,
        "steward_id": steward_id,
        "analyst_id": analyst_id,
        "analyst": analyst,
        "reviewer": reviewer,
        "outsider": outsider,
        "profile_revision_id": profile_revision_id,
        "pir_revision_id": pir_revision_id,
        "inventory_revision_id": inventory_revision_id,
        "match_id": match_id,
        "report_id": report_id,
    }


def _reassess(
    client: TestClient,
    match_id: uuid.UUID,
    headers: dict[str, str],
    expected_revision: int,
    **extra: str,
) -> Any:
    return client.post(
        f"{BASE}/matches/{match_id}/reassess",
        headers={**headers, **extra},
        json={"expected_revision": expected_revision},
    )


def _reassess_audits(org_id: uuid.UUID) -> list[dict[str, Any]]:
    engine = _engine()
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT payload, revision_id, correlation_id "
                    "FROM governance.audit_events "
                    "WHERE customer_id = :customer_id AND action = 'MATCH_REASSESS' "
                    "ORDER BY occurred_at, id"
                ),
                {"customer_id": org_id},
            ).mappings().all()
    finally:
        engine.dispose()
    return [dict(row) for row in rows]


def _counts(org_id: uuid.UUID) -> tuple[int, int, int]:
    engine = _engine()
    try:
        with engine.connect() as connection:
            revisions = connection.execute(
                text(
                    "SELECT count(*) FROM relevance.match_revisions "
                    "WHERE customer_id = :customer_id"
                ),
                {"customer_id": org_id},
            ).scalar_one()
            audits = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id = :customer_id AND action = 'MATCH_REASSESS'"
                ),
                {"customer_id": org_id},
            ).scalar_one()
            denials = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE action = 'CUSTOMER_ACCESS_DENIED' "
                    "AND attempted_customer_id = :customer_id"
                ),
                {"customer_id": org_id},
            ).scalar_one()
    finally:
        engine.dispose()
    return int(revisions), int(audits), int(denials)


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


def test_reassess_links_exact_approved_revisions_and_audits(client: TestClient) -> None:
    data = _setup(client)
    request_id = f"m205-{uuid.uuid4().hex}"

    response = _reassess(
        client,
        data["match_id"],
        data["analyst"],
        1,
        **{"X-Request-ID": request_id},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision_no"] == 2
    assert body["rule_version"] == "relevance-v2"
    assert body["outcome"] == "MATCH"
    assert body["actor"] == "system"
    assert body["profile_revision_id"] == str(data["profile_revision_id"])
    assert body["pir_revision_id"] == str(data["pir_revision_id"])
    assert body["inventory_revision_id"] == str(data["inventory_revision_id"])
    assert body["reassessment_required"] is False
    assert len(body["content_digest"]) == 64

    engine = _engine()
    try:
        with engine.connect() as connection:
            revisions = connection.execute(
                text(
                    "SELECT revision_no, rule_version, actor, pir_revision_id, "
                    "inventory_revision_id FROM relevance.match_revisions "
                    "WHERE match_id = :match_id ORDER BY revision_no"
                ),
                {"match_id": data["match_id"]},
            ).mappings().all()
            pointers = connection.execute(
                text(
                    "SELECT current_revision_id, effective_revision_id "
                    "FROM relevance.matches WHERE id = :match_id"
                ),
                {"match_id": data["match_id"]},
            ).mappings().one()
            audit = connection.execute(
                text(
                    "SELECT actor_id, correlation_id, payload "
                    "FROM governance.audit_events "
                    "WHERE action = 'MATCH_REASSESS' AND customer_id = :customer_id"
                ),
                {"customer_id": data["org_id"]},
            ).mappings().one()
    finally:
        engine.dispose()

    assert [row["rule_version"] for row in revisions] == [
        "relevance-v1",
        "relevance-v2",
    ]
    assert revisions[1]["actor"] == "system"
    assert revisions[1]["pir_revision_id"] == data["pir_revision_id"]
    assert revisions[1]["inventory_revision_id"] == data["inventory_revision_id"]
    assert str(pointers["current_revision_id"]) == body["revision_id"]
    assert str(pointers["effective_revision_id"]) == body["revision_id"]
    assert audit["actor_id"] == data["analyst_id"]
    assert audit["correlation_id"] == request_id
    assert audit["payload"]["match_id"] == str(data["match_id"])
    assert audit["payload"]["rule_version"] == "relevance-v2"

    detail = client.get(
        f"{BASE}/intelligence/{data['report_id']}/matches/{data['org_id']}",
        headers=data["analyst"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["revision_id"] == body["revision_id"]

    history = client.get(
        f"{BASE}/matches/{data['match_id']}/revisions", headers=data["analyst"]
    )
    assert history.status_code == 200, history.text
    entries = history.json()
    assert [entry["revision_no"] for entry in entries] == [2, 1]
    assert entries[0]["current"] is True
    assert entries[1]["rule_version"] == "relevance-v1"


def test_reassess_with_the_same_key_is_a_noop(client: TestClient) -> None:
    data = _setup(client)
    first = _reassess(client, data["match_id"], data["analyst"], 1)
    assert first.status_code == 200, first.text
    second = _reassess(client, data["match_id"], data["analyst"], 2)
    assert second.status_code == 200, second.text
    assert second.json()["revision_id"] == first.json()["revision_id"]
    assert second.json()["revision_no"] == 2
    assert _counts(data["org_id"])[0] == 2
    assert _counts(data["org_id"])[1] == 1


def test_stale_expected_revision_conflicts_without_a_write(client: TestClient) -> None:
    data = _setup(client)
    assert _reassess(client, data["match_id"], data["analyst"], 1).status_code == 200
    stale = _reassess(client, data["match_id"], data["analyst"], 1)
    assert stale.status_code == 409
    assert stale.json()["code"] == "CONFLICT"
    assert _counts(data["org_id"])[0] == 2
    assert _counts(data["org_id"])[1] == 1


def test_missing_approved_context_is_unknown_and_never_no_match(
    client: TestClient,
) -> None:
    data = _setup(client, full_context=False)
    response = _reassess(client, data["match_id"], data["analyst"], 1)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "UNKNOWN"
    assert body["rule_version"] == "relevance-v2"
    assert body["profile_revision_id"] == str(data["profile_revision_id"])
    assert body["pir_revision_id"] is None
    assert body["inventory_revision_id"] is None
    assert body["reassessment_required"] is True
    assert all(factor["state"] == "UNKNOWN" for factor in body["factors"])

    needs_context = client.get(
        f"{BASE}/intelligence/needs-context",
        params={"customer_id": str(data["org_id"])},
        headers=data["analyst"],
    )
    assert needs_context.status_code == 200, needs_context.text
    assert str(data["report_id"]) in {item["report_id"] for item in needs_context.json()}


def test_unapproved_profile_keeps_reassessment_required_until_forced(
    client: TestClient,
) -> None:
    """P1-1: a v2 UNKNOWN must not borrow an unapproved profile revision."""
    data = _setup(client, profile_approved=False)
    first = _reassess(client, data["match_id"], data["analyst"], 1)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["outcome"] == "UNKNOWN"
    assert body["profile_revision_id"] is None
    assert body["reassessment_required"] is True

    _approve(
        client,
        data["org_id"],
        "profile",
        data["profile_revision_id"],
        data["reviewer"],
    )
    detail = client.get(
        f"{BASE}/intelligence/{data['report_id']}/matches/{data['org_id']}",
        headers=data["analyst"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["revision_no"] == 2
    assert detail.json()["reassessment_required"] is True

    second = _reassess(client, data["match_id"], data["analyst"], 2)
    assert second.status_code == 200, second.text
    assert second.json()["revision_no"] == 3
    assert second.json()["outcome"] == "MATCH"
    assert second.json()["profile_revision_id"] == str(data["profile_revision_id"])
    assert second.json()["reassessment_required"] is False


def test_reassess_reports_report_revision_updates(client: TestClient) -> None:
    data = _setup(client)
    first = _reassess(client, data["match_id"], data["analyst"], 1)
    assert first.status_code == 200, first.text

    engine = _engine()
    try:
        with engine.begin() as connection:
            report_revision = _append_report_revision(
                connection,
                data["report_id"],
                revision_no=2,
                suffix=f"{data['suffix']}-p22",
                platforms=["m2-05-other-platform"],
            )
    finally:
        engine.dispose()

    detail = client.get(
        f"{BASE}/intelligence/{data['report_id']}/matches/{data['org_id']}",
        headers=data["analyst"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["reassessment_required"] is True

    second = _reassess(client, data["match_id"], data["analyst"], 2)
    assert second.status_code == 200, second.text
    assert second.json()["revision_no"] == 3
    assert second.json()["report_revision_id"] == str(report_revision)
    assert second.json()["outcome"] == "NO_MATCH"
    assert second.json()["reassessment_required"] is False


def test_reassess_does_not_trap_reverted_context_in_a_409(
    client: TestClient,
) -> None:
    """Path A: draft → UNKNOWN → approve → MATCH → draft must stay actionable."""
    data = _setup(client)
    assert _reassess(client, data["match_id"], data["analyst"], 1).status_code == 200

    engine = _engine()
    try:
        with engine.begin() as connection:
            profile_two = _append_profile(
                connection,
                data["org_id"],
                {**_profile_content(data["suffix"]), "revision_marker": 2},
                data["steward_id"],
                revision_no=2,
            )
    finally:
        engine.dispose()

    unknown = _reassess(client, data["match_id"], data["analyst"], 2)
    assert unknown.status_code == 200, unknown.text
    assert unknown.json()["revision_no"] == 3
    assert unknown.json()["outcome"] == "UNKNOWN"
    assert unknown.json()["profile_revision_id"] is None

    _approve(client, data["org_id"], "profile", profile_two, data["reviewer"])
    matched = _reassess(client, data["match_id"], data["analyst"], 3)
    assert matched.status_code == 200, matched.text
    assert matched.json()["revision_no"] == 4
    assert matched.json()["outcome"] == "MATCH"
    assert matched.json()["profile_revision_id"] == str(profile_two)

    engine = _engine()
    try:
        with engine.begin() as connection:
            profile_three = _append_profile(
                connection,
                data["org_id"],
                {**_profile_content(data["suffix"]), "revision_marker": 3},
                data["steward_id"],
                revision_no=3,
            )
    finally:
        engine.dispose()

    detail = client.get(
        f"{BASE}/intelligence/{data['report_id']}/matches/{data['org_id']}",
        headers=data["analyst"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["head_revision_no"] == 4
    assert detail.json()["reassessment_required"] is True

    audits_before = _reassess_audits(data["org_id"])
    assert len(audits_before) == 3

    reverted = _reassess(client, data["match_id"], data["analyst"], 4)
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["revision_no"] == 3
    assert reverted.json()["head_revision_no"] == 4
    assert reverted.json()["profile_revision_id"] is None
    assert reverted.json()["reassessment_required"] is True

    audits_after = _reassess_audits(data["org_id"])
    assert len(audits_after) == len(audits_before) + 1
    no_op_audit = audits_after[-1]["payload"]
    assert no_op_audit["no_op"] is True
    assert no_op_audit["effective_after"] == reverted.json()["revision_id"]
    assert no_op_audit["effective_before"] != no_op_audit["effective_after"]

    repeated = _reassess(client, data["match_id"], data["analyst"], 4)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["revision_no"] == 3
    assert len(_reassess_audits(data["org_id"])) == len(audits_after)

    _approve(client, data["org_id"], "profile", profile_three, data["reviewer"])
    recovered = _reassess(client, data["match_id"], data["analyst"], 4)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["revision_no"] == 5
    assert recovered.json()["outcome"] == "MATCH"
    assert recovered.json()["profile_revision_id"] == str(profile_three)
    assert recovered.json()["reassessment_required"] is False


def test_legacy_recompute_keeps_effective_and_head_aligned(
    client: TestClient,
) -> None:
    """Path B: old recompute_relevance.py must not leave detail on a stale head."""
    data = _setup(client)
    assert _reassess(client, data["match_id"], data["analyst"], 1).status_code == 200

    engine = _engine()
    try:
        with engine.begin() as connection:
            report_revision = _append_report_revision(
                connection,
                data["report_id"],
                revision_no=2,
                suffix=f"{data['suffix']}-p1b",
                platforms=["m2-05-other-platform"],
            )
    finally:
        engine.dispose()

    _recompute()

    detail = client.get(
        f"{BASE}/intelligence/{data['report_id']}/matches/{data['org_id']}",
        headers=data["analyst"],
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["revision_no"] == 3
    assert body["head_revision_no"] == 3
    assert body["effective_revision_no"] == 3
    assert body["rule_version"] == "relevance-v1"
    assert body["reassessment_required"] is True

    recovered = _reassess(client, data["match_id"], data["analyst"], 3)
    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["revision_no"] == 4
    assert recovered.json()["report_revision_id"] == str(report_revision)
    assert recovered.json()["outcome"] == "NO_MATCH"


def test_cross_customer_match_is_not_found_and_logs_a_denial(
    client: TestClient,
) -> None:
    data = _setup(client, foreign=True)
    outsider = data["outsider"]
    assert outsider is not None
    response = _reassess(client, data["match_id"], outsider, 1)
    assert response.status_code == 404
    assert _counts(data["org_id"])[:2] == (1, 0)
    assert _counts(data["org_id"])[2] == 1


def test_new_approval_marks_reassessment_without_recomputing(
    client: TestClient,
) -> None:
    data = _setup(client)
    first = _reassess(client, data["match_id"], data["analyst"], 1)
    assert first.status_code == 200, first.text

    engine = _engine()
    try:
        with engine.begin() as connection:
            new_profile = _append_profile(
                connection,
                data["org_id"],
                {**_profile_content(data["suffix"]), "revision_marker": 2},
                data["steward_id"],
                revision_no=2,
            )
    finally:
        engine.dispose()
    _approve(client, data["org_id"], "profile", new_profile, data["reviewer"])

    detail = client.get(
        f"{BASE}/intelligence/{data['report_id']}/matches/{data['org_id']}",
        headers=data["analyst"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["revision_no"] == 2
    assert detail.json()["reassessment_required"] is True
    assert _counts(data["org_id"])[:2] == (2, 1)

    second = _reassess(client, data["match_id"], data["analyst"], 2)
    assert second.status_code == 200, second.text
    assert second.json()["revision_no"] == 3
    assert second.json()["profile_revision_id"] == str(new_profile)
    assert second.json()["reassessment_required"] is False


def test_twenty_parallel_cas_writers_produce_one_revision(client: TestClient) -> None:
    data = _setup(client)

    def run(_: int) -> int:
        return _reassess(client, data["match_id"], data["analyst"], 1).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        statuses = list(pool.map(run, range(20)))
    assert statuses.count(200) == 1
    assert statuses.count(409) == 19
    revisions, audits, _ = _counts(data["org_id"])
    assert revisions == 2
    assert audits == 1


def test_match_tables_have_forced_rls_and_append_only_grants() -> None:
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
            for table in ("relevance.match_revisions", "relevance.match_reasons"):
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
                        "WHERE n.nspname = 'relevance' AND c.relname = :name"
                    ),
                    {"name": table.split(".", 1)[1]},
                ).one()
                with pytest.raises(DBAPIError):
                    connection.execute(
                        text(
                            f"UPDATE {table} SET content_digest = 'tampered' "
                            "WHERE false"
                        )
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

            pointer_update = connection.execute(
                text(
                    "SELECT has_column_privilege(current_user, "
                    "'relevance.matches', 'current_revision_id', 'UPDATE'), "
                    "has_column_privilege(current_user, "
                    "'relevance.matches', 'effective_revision_id', 'UPDATE'), "
                    "has_table_privilege(current_user, 'relevance.matches', 'DELETE')"
                )
            ).one()
    finally:
        engine.dispose()
    assert flags.rolsuper is False
    assert flags.rolbypassrls is False
    assert pointer_update == (True, True, False)


def test_inventory_digest_ignores_order_but_detects_real_changes() -> None:
    content = normalize_inventory(_inventory_content())
    reordered = {
        **content,
        "fields": list(reversed(content["fields"])),
        "siem": list(reversed(content["siem"])),
    }
    reordered = normalize_inventory(reordered)
    assert canonical_digest(canonical_content(content)) == canonical_digest(
        canonical_content(reordered)
    )

    fields = _inventory_content()["fields"]
    changed = normalize_inventory(
        {
            **_inventory_content(),
            "fields": [
                *fields[:1],
                {**fields[1], "gap_reason": "new gap"},
                *fields[2:],
            ],
        }
    )
    assert canonical_digest(canonical_content(content)) != canonical_digest(
        canonical_content(changed)
    )
