"""M4-C: six-state hypothesis lifecycle, observations and validation outcomes.

Requires the real test database (the gate prepares it at 0028). The analysis
and review routers are mounted only in this test app; registering them in the
shared `router.py` belongs to M4-E.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.interfaces.analyst_api.analysis_routes import router as analysis_router
from app.interfaces.analyst_api.review_routes import router as review_router
from app.main import create_app
from app.modules.analysis import service as analysis_service
from app.modules.intelligence.importing import import_report, parse_report_file
from app.modules.relevance.service import recompute_all
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
BASE = "/api/analyst/v1"
ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
REVIEWER = {"X-Dev-User": "reviewer@cyberjab.local"}
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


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
    app = create_app(settings)
    app.include_router(analysis_router)
    app.include_router(review_router)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def user_ids(migrator_engine: Engine) -> dict[str, str]:
    with migrator_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT email, id FROM identity.users "
                "WHERE email IN ('analyst@cyberjab.local', 'reviewer@cyberjab.local')"
            )
        ).all()
    return {str(email): str(user_id) for email, user_id in rows}


def _org_id(client: TestClient, headers: dict[str, str], name: str) -> str:
    customers = client.get(f"{BASE}/customers", headers=headers).json()
    return next(row["id"] for row in customers if row["name"] == name)


def _fresh_match_revision(engine: Engine, org_name: str, tag: str) -> str:
    """Import a new report revision so every test gets its own analysis."""
    with Session(engine) as session, session.begin():
        data = parse_report_file(FIXTURES / "reports" / "R1.yaml")
        import_report(session, {**data, "summary": data["summary"] + f" ({tag})"})
    with Session(engine) as session, session.begin():
        recompute_all(session)
    with engine.connect() as connection:
        return str(
            connection.execute(
                text(
                    "SELECT mr.id FROM relevance.match_revisions mr "
                    "JOIN intelligence.reports r ON r.id = mr.report_id "
                    "JOIN customers.organizations o ON o.id = mr.customer_id "
                    "WHERE o.name = :name AND r.source_key LIKE '%/R1' "
                    "AND mr.outcome = 'MATCH' "
                    "ORDER BY mr.created_at DESC, mr.id DESC LIMIT 1"
                ),
                {"name": org_name},
            ).scalar_one()
        )


def _start(
    client: TestClient,
    *,
    match_revision_id: str,
    title: str = "M4-C validation",
) -> dict:
    response = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": match_revision_id,
            "title": title,
            "statement": f"M4-C hypothesis {uuid.uuid4()}",
            "rationale": "Bounded validation test.",
        },
        headers=ANALYST,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _start_fresh(
    client: TestClient,
    migrator_engine: Engine,
    *,
    org_name: str = "Northwind Aviation",
) -> dict:
    match_revision = _fresh_match_revision(
        migrator_engine, org_name, f"m4c {uuid.uuid4()}"
    )
    return _start(client, match_revision_id=match_revision)


def _direct_analysis(engine: Engine, org_name: str) -> dict:
    """Create a fully controlled approved analysis for tenant-scope tests.

    The seed fixtures provide match revisions for both tenants; inserting fresh
    IDs avoids reusing an analysis another test already approved.
    """
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT mr.customer_id, mr.report_id, mr.match_id, "
                "mr.report_revision_id, mr.profile_revision_id "
                "FROM relevance.match_revisions mr "
                "JOIN customers.organizations o ON o.id = mr.customer_id "
                "WHERE o.name = :name AND mr.profile_revision_id IS NOT NULL "
                "ORDER BY mr.created_at, mr.id LIMIT 1"
            ),
            {"name": org_name},
        ).first()
        users = connection.execute(
            text(
                "SELECT email, id FROM identity.users "
                "WHERE email IN ('analyst@cyberjab.local', 'reviewer@cyberjab.local')"
            )
        ).all()
    if row is None:
        pytest.skip(f"no match revision fixture for {org_name}")
    author = next(uid for email, uid in users if email == "analyst@cyberjab.local")
    reviewer = next(
        uid for email, uid in users if email == "reviewer@cyberjab.local"
    )
    analysis_id = uuid.uuid4()
    hypothesis_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    match_revision_id = uuid.uuid4()
    with engine.begin() as connection:
        next_revision = connection.execute(
            text(
                "SELECT coalesce(max(revision_no), 0) + 1 "
                "FROM relevance.match_revisions WHERE match_id = :match_id"
            ),
            {"match_id": row[2]},
        ).scalar_one()
        connection.execute(
            text(
                "INSERT INTO relevance.match_revisions ("
                "id, match_id, customer_id, report_id, report_revision_id, "
                "profile_revision_id, revision_no, rule_version, outcome, "
                "rationale, factors, content_digest, actor) VALUES ("
                ":id, :match_id, :customer_id, :report_id, :report_revision_id, "
                ":profile_revision_id, :revision_no, 'relevance-v2', 'MATCH', "
                "'M4-C direct fixture', '[]'::jsonb, :digest, 'system')"
            ),
            {
                "id": match_revision_id,
                "match_id": row[2],
                "customer_id": row[0],
                "report_id": row[1],
                "report_revision_id": row[3],
                "profile_revision_id": row[4],
                "revision_no": next_revision,
                "digest": uuid.uuid4().hex * 2,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.analyses ("
                "id, customer_id, report_id, match_revision_id, "
                "profile_revision_id, title, created_by) VALUES ("
                ":id, :customer_id, :report_id, :match_revision_id, "
                ":profile_revision_id, 'M4-C direct', :author)"
            ),
            {
                "id": analysis_id,
                "customer_id": row[0],
                "report_id": row[1],
                "match_revision_id": match_revision_id,
                "profile_revision_id": row[4],
                "author": author,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypotheses ("
                "id, analysis_id, customer_id, author_id, status, current_revision_id) "
                "VALUES (:id, :analysis_id, :customer_id, :author, 'APPROVED', NULL)"
            ),
            {
                "id": hypothesis_id,
                "analysis_id": analysis_id,
                "customer_id": row[0],
                "author": author,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypothesis_revisions ("
                "id, hypothesis_id, customer_id, revision_no, statement, rationale, "
                "alternatives, criteria, content_digest, author_id) VALUES ("
                ":id, :hypothesis_id, :customer_id, 1, 'M4-C direct hypothesis', "
                "'direct', 'none', 'scope', :digest, :author)"
            ),
            {
                "id": revision_id,
                "hypothesis_id": hypothesis_id,
                "customer_id": row[0],
                "digest": "0" * 64,
                "author": author,
            },
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = :revision_id "
                "WHERE id = :hypothesis_id"
            ),
            {"revision_id": revision_id, "hypothesis_id": hypothesis_id},
        )
        connection.execute(
            text(
                "INSERT INTO review.review_decisions ("
                "id, hypothesis_id, hypothesis_revision_id, reviewer_id, "
                "decision, rationale) VALUES ("
                ":id, :hypothesis_id, :revision_id, :reviewer, 'APPROVE', "
                "'M4-C direct approval')"
            ),
            {
                "id": uuid.uuid4(),
                "hypothesis_id": hypothesis_id,
                "revision_id": revision_id,
                "reviewer": reviewer,
            },
        )
    return {
        "id": str(analysis_id),
        "customer_id": str(row[0]),
        "hypothesis": {
            "id": str(hypothesis_id),
            "status": "APPROVED",
            "validation_outcome": None,
            "current_revision": {
                "id": str(revision_id),
                "revision_no": 1,
            },
        },
    }


def _approve(client: TestClient, data: dict) -> dict:
    revision = data["hypothesis"]["current_revision"]
    submitted = client.post(
        f"{BASE}/analyses/{data['id']}/submit",
        json={"expected_revision": revision["revision_no"]},
        headers=ANALYST,
    )
    assert submitted.status_code == 200, submitted.text
    decided = client.post(
        f"{BASE}/analyses/{data['id']}/review-decisions",
        json={
            "revision_id": revision["id"],
            "decision": "APPROVE",
            "rationale": "M4-C synthetic approval",
        },
        headers=REVIEWER,
    )
    assert decided.status_code == 200, decided.text
    approved = client.get(f"{BASE}/analyses/{data['id']}", headers=ANALYST)
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["hypothesis"]["status"] == "APPROVED"
    return body


def _observation_payload(
    data: dict, user_ids: dict[str, str], **overrides: object
) -> dict[str, object]:
    payload: dict[str, object] = {
        "hypothesis_revision_id": data["hypothesis"]["current_revision"]["id"],
        "scope": "tenant endpoint fleet",
        "period_start": "2026-11-01",
        "period_end": "2026-11-30",
        "method": "synthetic log review",
        "result": "OBSERVED",
        "limitations": "bounded to the declared period",
        "verifier_id": user_ids["analyst@cyberjab.local"],
    }
    payload.update(overrides)
    return payload


def _record_observation(
    client: TestClient,
    data: dict,
    user_ids: dict[str, str],
    headers: dict[str, str] = ANALYST,
    **overrides: object,
) -> httpx.Response:
    return client.post(
        f"{BASE}/analyses/{data['id']}/observations",
        json=_observation_payload(data, user_ids, **overrides),
        headers=headers,
    )


def _record_outcome(
    client: TestClient,
    data: dict,
    *,
    outcome: str,
    observation_id: str | None = None,
    headers: dict[str, str] = ANALYST,
    **overrides: object,
) -> httpx.Response:
    payload: dict[str, object] = {
        "hypothesis_revision_id": data["hypothesis"]["current_revision"]["id"],
        "outcome": outcome,
        "rationale": "M4-C synthetic outcome",
    }
    if observation_id is not None:
        payload["observation_id"] = observation_id
    payload.update(overrides)
    return client.post(
        f"{BASE}/analyses/{data['id']}/validation-outcomes",
        json=payload,
        headers=headers,
    )


def test_observation_requires_an_approved_revision(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    data = _start_fresh(client, migrator_engine)
    refused = _record_observation(client, data, user_ids)
    assert refused.status_code == 409, refused.text

    approved = _approve(client, data)
    accepted = _record_observation(client, approved, user_ids)
    assert accepted.status_code == 201, accepted.text
    body = accepted.json()
    assert body["result"] == "OBSERVED"
    assert body["verifier_id"] == user_ids["analyst@cyberjab.local"]


def test_observed_outcome_needs_an_observation(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    approved = _approve(client, _start_fresh(client, migrator_engine))
    refused = _record_outcome(client, approved, outcome="OBSERVED")
    assert refused.status_code == 422, refused.text

    observation = _record_observation(client, approved, user_ids)
    assert observation.status_code == 201, observation.text
    outcome = _record_outcome(
        client, approved, outcome="OBSERVED", observation_id=observation.json()["id"]
    )
    assert outcome.status_code == 201, outcome.text
    hypothesis = outcome.json()
    assert hypothesis["status"] == "OBSERVATION_SUPPORTED"
    assert hypothesis["validation_outcome"] == "OBSERVED"


def test_not_observed_keeps_the_approved_status(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    approved = _approve(client, _start_fresh(client, migrator_engine))
    observation = _record_observation(
        client, approved, user_ids, result="NOT_OBSERVED"
    )
    assert observation.status_code == 201, observation.text
    outcome = _record_outcome(
        client,
        approved,
        outcome="NOT_OBSERVED",
        observation_id=observation.json()["id"],
    )
    assert outcome.status_code == 201, outcome.text
    hypothesis = outcome.json()
    assert hypothesis["status"] == "APPROVED"
    assert hypothesis["validation_outcome"] == "NOT_OBSERVED"


def test_inconclusive_maps_to_insufficient_data(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    approved = _approve(client, _start_fresh(client, migrator_engine))
    observation = _record_observation(
        client, approved, user_ids, result="INCONCLUSIVE"
    )
    assert observation.status_code == 201, observation.text
    outcome = _record_outcome(
        client,
        approved,
        outcome="INCONCLUSIVE",
        observation_id=observation.json()["id"],
    )
    assert outcome.status_code == 201, outcome.text
    hypothesis = outcome.json()
    assert hypothesis["status"] == "INSUFFICIENT_DATA"
    assert hypothesis["validation_outcome"] == "INCONCLUSIVE"


def test_observation_must_be_recorded_as_observed(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    approved = _approve(client, _start_fresh(client, migrator_engine))
    observation = _record_observation(
        client, approved, user_ids, result="NOT_OBSERVED"
    )
    assert observation.status_code == 201, observation.text
    refused = _record_outcome(
        client,
        approved,
        outcome="OBSERVED",
        observation_id=observation.json()["id"],
    )
    assert refused.status_code == 422, refused.text


def test_observation_from_another_revision_is_not_found(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    first = _approve(client, _start_fresh(client, migrator_engine))
    second = _direct_analysis(migrator_engine, "Northwind Aviation")
    observation = _record_observation(client, second, user_ids)
    assert observation.status_code == 201, observation.text
    refused = _record_outcome(
        client, first, outcome="OBSERVED", observation_id=observation.json()["id"]
    )
    assert refused.status_code == 404, refused.text


def test_cross_tenant_customer_id_is_not_found(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    org_a = _org_id(client, ANALYST, "Northwind Aviation")
    data = _direct_analysis(migrator_engine, "Meridian Fintech")
    refused = _record_observation(client, data, user_ids, customer_id=org_a)
    assert refused.status_code == 404, refused.text


def test_limited_cannot_validate_another_tenant(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    data = _direct_analysis(migrator_engine, "Meridian Fintech")
    refused = _record_observation(client, data, user_ids, headers=LIMITED)
    assert refused.status_code == 404, refused.text


def test_verifier_must_be_the_caller(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    approved = _approve(client, _start_fresh(client, migrator_engine))
    refused = _record_observation(
        client,
        approved,
        user_ids,
        verifier_id=user_ids["reviewer@cyberjab.local"],
    )
    assert refused.status_code == 403, refused.text


def test_under_review_edit_remains_conflict(
    client: TestClient, migrator_engine: Engine
) -> None:
    data = _start_fresh(client, migrator_engine)
    revision = data["hypothesis"]["current_revision"]
    submitted = client.post(
        f"{BASE}/analyses/{data['id']}/submit",
        json={"expected_revision": revision["revision_no"]},
        headers=ANALYST,
    )
    assert submitted.status_code == 200, submitted.text
    edit = client.patch(
        f"{BASE}/analyses/{data['id']}/hypothesis",
        json={
            "expected_revision": revision["revision_no"],
            "statement": f"edited {uuid.uuid4()}",
            "rationale": "must stay 409",
        },
        headers=ANALYST,
    )
    assert edit.status_code == 409, edit.text


def test_unknown_claim_and_stix_surface(
    client: TestClient, migrator_engine: Engine, user_ids: dict[str, str]
) -> None:
    approved = _approve(client, _start_fresh(client, migrator_engine))
    unknown_claim = _record_observation(
        client, approved, user_ids, claim_id=str(uuid.uuid4())
    )
    assert unknown_claim.status_code == 404, unknown_claim.text

    stix = _record_observation(
        client, approved, user_ids, stix_id=str(uuid.uuid4())
    )
    assert stix.status_code == 422, stix.text

    assert client.get(f"{BASE}/stix/objects", headers=ANALYST).status_code == 404
    assert client.get(f"{BASE}/taxii/collections", headers=ANALYST).status_code == 404


def test_seventh_status_is_rejected_by_the_database(
    client: TestClient, migrator_engine: Engine
) -> None:
    data = _start_fresh(client, migrator_engine)
    with pytest.raises(DBAPIError) as error, migrator_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET status = 'WITHDRAWN' "
                "WHERE id = :id"
            ),
            {"id": data["hypothesis"]["id"]},
        )
    state = getattr(error.value.orig, "sqlstate", None) or getattr(
        error.value.orig, "pgcode", None
    )
    assert state == "23514"


def test_action_sets_are_fixed() -> None:
    """P3-17: a new audit action cannot silently enter the validation path."""
    assert frozenset({"observation.recorded"}) == analysis_service.OBSERVATION_ACTIONS
    assert frozenset({"validation.outcome.recorded"}) == (
        analysis_service.VALIDATION_ACTIONS
    )
    assert analysis_service.OBSERVATION_ACTIONS.isdisjoint(
        analysis_service.VALIDATION_ACTIONS
    )
    assert set(analysis_service.VALIDATABLE_STATUSES) == {
        "APPROVED",
        "OBSERVATION_SUPPORTED",
        "INSUFFICIENT_DATA",
    }
    assert analysis_service._OUTCOME_STATUS == {
        "OBSERVED": "OBSERVATION_SUPPORTED",
        "NOT_OBSERVED": "APPROVED",
        "INCONCLUSIVE": "INSUFFICIENT_DATA",
    }


def test_review_path_cannot_reach_validation_states() -> None:
    from app.modules.review import service as review_service

    assert set(review_service._NEXT_STATUS.values()) == {
        "APPROVED",
        "REJECTED",
        "DRAFT",
    }
    assert "OBSERVATION_SUPPORTED" not in review_service._NEXT_STATUS.values()
    assert "INSUFFICIENT_DATA" not in review_service._NEXT_STATUS.values()
