"""Human match override: immutable revision, CAS, staleness and audit (M2-06)."""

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
SYNTHETIC_PLATFORM = "m2-06-synthetic-platform"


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
    email = f"m206-{key}-{suffix}@test.local"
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
            "ARRAY['m2-06-synthetic-platform'], 'qradar')"
        ),
        {"id": org_id, "name": f"M2-06 override {suffix} {key}"},
    )
    return org_id


def _profile_content(suffix: str, marker: int = 1) -> dict[str, Any]:
    return {
        "schema": "organization-context/v1",
        "company": f"Override {suffix}",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": [SYNTHETIC_PLATFORM],
        "siem": "qradar",
        "revision_marker": marker,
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
        {"id": report_id, "key": f"m2-06-report-{suffix}"},
    )
    connection.execute(
        text(
            "INSERT INTO intelligence.report_revisions "
            "(id, report_id, revision_no, title, summary, affected_platforms, "
            "applicability, sectors, geography, content_digest) "
            "VALUES (:id, :report_id, 1, :title, 'Synthetic advisory', "
            "ARRAY['m2-06-synthetic-platform'], 'exhaustive', ARRAY['aviation'], "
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
            "factors": json.dumps(_v1_factors()),
            "digest": canonical_digest({"seed": suffix}),
        },
    )
    connection.execute(
        text(
            "UPDATE relevance.matches SET current_revision_id = :revision_id, "
            "effective_revision_id = :revision_id WHERE id = :match_id"
        ),
        {"revision_id": revision_id, "match_id": match_id},
    )
    return match_id, report_id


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
            "expected_revision": 0,
        },
    )
    assert response.status_code == 200, response.text
    revision_id = uuid.UUID(response.json()["id"])
    _approve(client, org_id, "pir", revision_id, reviewer)
    return revision_id


def _inventory_content() -> dict[str, Any]:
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
            }
        ],
    }


def _inventory(
    client: TestClient,
    org_id: uuid.UUID,
    headers: dict[str, str],
    reviewer: dict[str, str],
) -> uuid.UUID:
    response = client.post(
        f"{BASE}/customers/{org_id}/inventory",
        headers=headers,
        json={"content": _inventory_content(), "expected_revision": 0},
    )
    assert response.status_code == 200, response.text
    revision_id = uuid.UUID(response.json()["id"])
    _approve(client, org_id, "inventory", revision_id, reviewer)
    return revision_id


def _setup(client: TestClient, *, foreign: bool = False) -> dict[str, Any]:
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
            _, analyst = _add_user(
                connection, suffix, "analyst", ["ANALYST"], [org_id]
            )
            _, viewer = _add_user(connection, suffix, "viewer", [], [org_id])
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
                connection, org_id, _profile_content(suffix), steward_id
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

    _approve(client, org_id, "profile", profile_revision_id, reviewer)
    pir_revision_id = _pir(client, org_id, steward, reviewer)
    inventory_revision_id = _inventory(client, org_id, steward, reviewer)

    return {
        "suffix": suffix,
        "org_id": org_id,
        "steward_id": steward_id,
        "analyst": analyst,
        "viewer": viewer,
        "reviewer": reviewer,
        "outsider": outsider,
        "profile_revision_id": profile_revision_id,
        "pir_revision_id": pir_revision_id,
        "inventory_revision_id": inventory_revision_id,
        "match_id": match_id,
        "report_id": report_id,
    }


def _override(
    client: TestClient,
    match_id: uuid.UUID,
    headers: dict[str, str],
    expected_revision: int,
    *,
    outcome: str = "NO_MATCH",
    rationale: str = "Analyst verified the customer is not affected.",
    **extra: str,
) -> Any:
    return client.post(
        f"{BASE}/matches/{match_id}/override",
        headers={**headers, **extra},
        json={
            "expected_revision": expected_revision,
            "outcome": outcome,
            "rationale": rationale,
        },
    )


def _reassess(
    client: TestClient,
    match_id: uuid.UUID,
    headers: dict[str, str],
    expected_revision: int,
) -> Any:
    return client.post(
        f"{BASE}/matches/{match_id}/reassess",
        headers=headers,
        json={"expected_revision": expected_revision},
    )


def _detail(
    client: TestClient, data: dict[str, Any], headers: dict[str, str]
) -> Any:
    return client.get(
        f"{BASE}/intelligence/{data['report_id']}/matches/{data['org_id']}",
        headers=headers,
    )


def _revisions(client: TestClient, data: dict[str, Any], headers: dict[str, str]) -> Any:
    return client.get(f"{BASE}/matches/{data['match_id']}/revisions", headers=headers)


def _audits(org_id: uuid.UUID, action: str) -> list[dict[str, Any]]:
    engine = _engine()
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT payload, revision_id, correlation_id, actor_id "
                    "FROM governance.audit_events "
                    "WHERE customer_id = :customer_id AND action = :action "
                    "ORDER BY occurred_at, id"
                ),
                {"customer_id": org_id, "action": action},
            ).mappings().all()
    finally:
        engine.dispose()
    return [dict(row) for row in rows]


def _counts(org_id: uuid.UUID) -> tuple[int, int, int, int]:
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
            human = connection.execute(
                text(
                    "SELECT count(*) FROM relevance.match_revisions "
                    "WHERE customer_id = :customer_id AND actor = 'human'"
                ),
                {"customer_id": org_id},
            ).scalar_one()
            audits = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id = :customer_id AND action = 'MATCH_OVERRIDE'"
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
    return int(revisions), int(human), int(audits), int(denials)


def _pointers(match_id: uuid.UUID) -> dict[str, Any]:
    engine = _engine()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT current_revision_id, effective_revision_id "
                    "FROM relevance.matches WHERE id = :match_id"
                ),
                {"match_id": match_id},
            ).mappings().one()
    finally:
        engine.dispose()
    return dict(row)


def _human_row(match_id: uuid.UUID) -> dict[str, Any]:
    engine = _engine()
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT id, revision_no, actor, outcome, rationale, "
                    "content_digest, overrides_revision_id, factors, created_at, "
                    "profile_revision_id, pir_revision_id, inventory_revision_id "
                    "FROM relevance.match_revisions "
                    "WHERE match_id = :match_id AND actor = 'human' "
                    "ORDER BY revision_no DESC LIMIT 1"
                ),
                {"match_id": match_id},
            ).mappings().one()
    finally:
        engine.dispose()
    return dict(row)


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


def test_override_creates_immutable_human_revision_with_audit(
    client: TestClient,
) -> None:
    data = _setup(client)
    request_id = f"m206-{uuid.uuid4().hex}"

    response = _override(
        client,
        data["match_id"],
        data["analyst"],
        1,
        outcome="NO_MATCH",
        rationale="Analyst verified the customer is not affected.",
        **{"X-Request-ID": request_id},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision_no"] == 2
    assert body["actor"] == "human"
    assert body["outcome"] == "NO_MATCH"
    assert body["rationale"] == "Analyst verified the customer is not affected."
    assert body["rule_version"] == "relevance-v2"
    assert body["reassessment_required"] is False
    assert body["override_stale"] is False
    assert body["profile_revision_id"] == str(data["profile_revision_id"])
    assert body["pir_revision_id"] == str(data["pir_revision_id"])
    assert body["inventory_revision_id"] == str(data["inventory_revision_id"])

    history = _revisions(client, data, data["analyst"])
    assert history.status_code == 200, history.text
    entries = history.json()
    assert [entry["revision_no"] for entry in entries] == [2, 1]
    assert entries[0]["actor"] == "human"
    assert entries[0]["current"] is True
    assert entries[0]["overrides_revision_id"] == entries[1]["id"]

    pointers = _pointers(data["match_id"])
    assert str(pointers["current_revision_id"]) == body["revision_id"]
    assert str(pointers["effective_revision_id"]) == body["revision_id"]

    audit = _audits(data["org_id"], "MATCH_OVERRIDE")
    assert len(audit) == 1
    assert audit[0]["revision_id"] == uuid.UUID(body["revision_id"])
    assert audit[0]["correlation_id"] == request_id
    payload = audit[0]["payload"]
    assert payload["match_id"] == str(data["match_id"])
    assert payload["outcome"] == "NO_MATCH"
    assert payload["rationale"] == "Analyst verified the customer is not affected."
    assert payload["overrides_revision_id"] == entries[1]["id"]

    detail = _detail(client, data, data["analyst"])
    assert detail.status_code == 200, detail.text
    assert detail.json()["revision_id"] == body["revision_id"]
    assert detail.json()["actor"] == "human"


@pytest.mark.parametrize("rationale", ["", "   ", "\n\t "])
def test_override_rejects_a_blank_rationale(
    client: TestClient, rationale: str
) -> None:
    data = _setup(client)
    response = _override(
        client,
        data["match_id"],
        data["analyst"],
        1,
        rationale=rationale,
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION"
    assert _counts(data["org_id"]) == (1, 0, 0, 0)


def test_override_requires_the_rationale_field(client: TestClient) -> None:
    data = _setup(client)
    response = client.post(
        f"{BASE}/matches/{data['match_id']}/override",
        headers=data["analyst"],
        json={"expected_revision": 1, "outcome": "MATCH"},
    )
    assert response.status_code == 422, response.text
    assert _counts(data["org_id"]) == (1, 0, 0, 0)


def test_stale_expected_revision_conflicts_without_a_write(
    client: TestClient,
) -> None:
    data = _setup(client)
    assert _override(client, data["match_id"], data["analyst"], 1).status_code == 200
    stale = _override(client, data["match_id"], data["analyst"], 1)
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "CONFLICT"
    assert _counts(data["org_id"]) == (2, 1, 1, 0)


def test_reassess_preserves_the_human_decision(client: TestClient) -> None:
    data = _setup(client)
    override = _override(client, data["match_id"], data["analyst"], 1)
    assert override.status_code == 200, override.text
    human = _human_row(data["match_id"])
    assert human["outcome"] == "NO_MATCH"

    reassessed = _reassess(client, data["match_id"], data["analyst"], 2)
    assert reassessed.status_code == 200, reassessed.text
    body = reassessed.json()
    # The human decision stays effective even though a system revision is the head.
    assert body["revision_id"] == str(human["id"])
    assert body["revision_no"] == 2
    assert body["actor"] == "human"
    assert body["head_revision_no"] == 3
    assert body["effective_revision_no"] == 2
    assert body["reassessment_required"] is False

    after = _human_row(data["match_id"])
    assert after["content_digest"] == human["content_digest"]
    assert after["rationale"] == human["rationale"]
    assert after["created_at"] == human["created_at"]
    assert after["outcome"] == human["outcome"]

    pointers = _pointers(data["match_id"])
    assert str(pointers["effective_revision_id"]) == str(human["id"])
    assert str(pointers["current_revision_id"]) != str(human["id"])

    history = _revisions(client, data, data["analyst"])
    assert history.status_code == 200, history.text
    entries = history.json()
    assert [entry["revision_no"] for entry in entries] == [3, 2, 1]
    assert entries[0]["actor"] == "system"
    assert entries[0]["current"] is False
    assert entries[1]["actor"] == "human"
    assert entries[1]["current"] is True
    assert len(_audits(data["org_id"], "MATCH_REASSESS")) == 1

    # A second identical reassessment is a no-op and does not displace the human.
    repeated = _reassess(client, data["match_id"], data["analyst"], 3)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["revision_id"] == str(human["id"])
    assert _counts(data["org_id"]) == (3, 1, 1, 0)


def test_context_change_marks_the_human_override_stale_until_reconfirmed(
    client: TestClient,
) -> None:
    data = _setup(client)
    first = _override(client, data["match_id"], data["analyst"], 1, outcome="MATCH")
    assert first.status_code == 200, first.text
    human_one = uuid.UUID(first.json()["revision_id"])
    assert first.json()["override_stale"] is False

    engine = _engine()
    try:
        with engine.begin() as connection:
            new_profile = _append_profile(
                connection,
                data["org_id"],
                _profile_content(data["suffix"], marker=2),
                data["steward_id"],
                revision_no=2,
            )
    finally:
        engine.dispose()
    _approve(client, data["org_id"], "profile", new_profile, data["reviewer"])

    stale = _detail(client, data, data["analyst"])
    assert stale.status_code == 200, stale.text
    assert stale.json()["revision_id"] == str(human_one)
    assert stale.json()["actor"] == "human"
    assert stale.json()["override_stale"] is True
    assert stale.json()["reassessment_required"] is True

    reassessed = _reassess(client, data["match_id"], data["analyst"], 2)
    assert reassessed.status_code == 200, reassessed.text
    body = reassessed.json()
    assert body["actor"] == "system"
    assert body["profile_revision_id"] == str(new_profile)
    assert body["override_stale"] is True
    assert body["reassessment_required"] is False

    engine = _engine()
    try:
        with engine.connect() as connection:
            preserved = connection.execute(
                text(
                    "SELECT rationale, outcome, created_at FROM relevance.match_revisions "
                    "WHERE id = :id"
                ),
                {"id": human_one},
            ).mappings().one()
    finally:
        engine.dispose()
    assert preserved["outcome"] == "MATCH"
    assert preserved["rationale"] == "Analyst verified the customer is not affected."

    reconfirmed = _override(
        client,
        data["match_id"],
        data["analyst"],
        3,
        outcome="NO_MATCH",
        rationale="Context changed; the analyst reconfirmed the decision.",
    )
    assert reconfirmed.status_code == 200, reconfirmed.text
    assert reconfirmed.json()["actor"] == "human"
    assert reconfirmed.json()["revision_no"] == 4
    assert reconfirmed.json()["profile_revision_id"] == str(new_profile)
    assert reconfirmed.json()["override_stale"] is False
    assert reconfirmed.json()["reassessment_required"] is False


def test_override_on_stale_context_is_409_until_reassessed(
    client: TestClient,
) -> None:
    """P2-1: never bind new context ids to factors from the old context."""
    data = _setup(client)
    first = _override(client, data["match_id"], data["analyst"], 1, outcome="MATCH")
    assert first.status_code == 200, first.text
    human_one = _human_row(data["match_id"])
    assert human_one["profile_revision_id"] == data["profile_revision_id"]
    platform_before = next(
        factor for factor in human_one["factors"] if factor["factor"] == "platform"
    )
    assert platform_before["evidence_value"] == "windows"

    engine = _engine()
    try:
        with engine.begin() as connection:
            new_profile = _append_profile(
                connection,
                data["org_id"],
                {
                    **_profile_content(data["suffix"], marker=2),
                    "platforms": ["m2-06-other-platform"],
                },
                data["steward_id"],
                revision_no=2,
            )
    finally:
        engine.dispose()
    _approve(client, data["org_id"], "profile", new_profile, data["reviewer"])

    counts_before = _counts(data["org_id"])
    stale = _override(client, data["match_id"], data["analyst"], 2, outcome="MATCH")
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "CONFLICT"
    assert stale.json()["message"] == "Context changed; reassess before overriding"
    assert _counts(data["org_id"]) == counts_before

    unchanged = _human_row(data["match_id"])
    assert unchanged["id"] == human_one["id"]
    assert unchanged["profile_revision_id"] == data["profile_revision_id"]
    assert unchanged["factors"] == human_one["factors"]

    reassessed = _reassess(client, data["match_id"], data["analyst"], 2)
    assert reassessed.status_code == 200, reassessed.text
    system = reassessed.json()
    assert system["actor"] == "system"
    assert system["revision_no"] == 3
    assert system["outcome"] == "NO_MATCH"
    system_platform = next(
        factor for factor in system["factors"] if factor["factor"] == "platform"
    )
    assert system_platform["state"] == "NO_MATCH"
    assert system_platform["evidence_value"] == "m2-06-other-platform"

    reconfirmed = _override(
        client,
        data["match_id"],
        data["analyst"],
        3,
        outcome="MATCH",
        rationale="The analyst decided the new platform declaration changes the outcome.",
    )
    assert reconfirmed.status_code == 200, reconfirmed.text
    assert reconfirmed.json()["actor"] == "human"
    assert reconfirmed.json()["revision_no"] == 4
    assert reconfirmed.json()["profile_revision_id"] == str(new_profile)
    assert reconfirmed.json()["override_stale"] is False
    human_two = _human_row(data["match_id"])
    platform_after = next(
        factor for factor in human_two["factors"] if factor["factor"] == "platform"
    )
    assert platform_after["state"] == "NO_MATCH"
    assert platform_after["evidence_value"] == "m2-06-other-platform"
    assert _counts(data["org_id"]) == (4, 2, 2, 0)


def test_roleless_caller_cannot_override(client: TestClient) -> None:
    data = _setup(client)
    response = _override(client, data["match_id"], data["viewer"], 1)
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "FORBIDDEN"
    assert _counts(data["org_id"]) == (1, 0, 0, 0)


def test_twenty_parallel_overrides_produce_one_revision(client: TestClient) -> None:
    data = _setup(client)

    def run(_: int) -> int:
        return _override(client, data["match_id"], data["analyst"], 1).status_code

    with ThreadPoolExecutor(max_workers=20) as pool:
        statuses = list(pool.map(run, range(20)))
    assert statuses.count(200) == 1
    assert statuses.count(409) == 19
    assert _counts(data["org_id"]) == (2, 1, 1, 0)


def test_cross_customer_override_is_not_found_and_logs_a_denial(
    client: TestClient,
) -> None:
    data = _setup(client, foreign=True)
    outsider = data["outsider"]
    assert outsider is not None
    response = _override(client, data["match_id"], outsider, 1)
    assert response.status_code == 404, response.text
    assert _counts(data["org_id"]) == (1, 0, 0, 1)

    history = _revisions(client, data, outsider)
    assert history.status_code == 404, history.text
    assert _counts(data["org_id"]) == (1, 0, 0, 2)


def test_override_path_keeps_forced_rls_and_append_only_grants() -> None:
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
                assert privileges == (True, True, False, False), table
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
