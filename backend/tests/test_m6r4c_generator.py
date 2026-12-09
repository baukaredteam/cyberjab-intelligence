"""M6-R4-C: mock intelligence port, prompt, generator, dedup/cap and human gate.

The pure tests need no database. The route tests run against the real test
database at head 0034 and are skipped when the test database URLs are unset.
The environment result is injected as a structural stub, so this branch never
imports the parallel M6-R4-B implementation.
"""

from __future__ import annotations

import os
import socket
import uuid
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.integrations import mock_intel_port
from app.integrations.mock_intel_port import MockIntelPort
from app.interfaces.analyst_api.hunting_routes import router as hunting_router
from app.main import create_app
from app.modules.customers.environment import (
    commit_environment_declaration,
    parse_environment_declaration,
)
from app.modules.hunting.generator import (
    MAX_PROPOSALS_PER_RUN,
    ExistingProposal,
    HypothesisDraftIn,
    build_prompt,
    content_digest,
    discriminator_digest,
    normalized_title_words,
    plan_candidates,
)
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"
REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FIXTURES = REPO_ROOT / "fixtures" / "environments"
PROMPT_SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "m6r4_prompt_snapshot.txt"

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

ORG_A = uuid.uuid4()
ORG_B = uuid.uuid4()
DECLARED_FIELDS = [
    "command_line",
    "parent_process_name",
    "process_name",
    "source_ip",
    "user_name",
]


def _draft_body(
    *,
    revision_id: uuid.UUID | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "techniqueId": "T1059",
        "discriminator": (
            "process_name is powershell.exe followed by an encoded command"
        ),
        "title": "Encoded PowerShell from an office document",
        "logSources": ["endpoint-telemetry"],
        "rationale": "Synthetic TTP context matches the declared endpoint source.",
    }
    if revision_id is not None:
        body["declarationRevisionId"] = str(revision_id)
    body.update(overrides)
    return body


# --- pure: mock port, prompt and validation (AC-03, AC-04) ------------------


def test_prompt_snapshot_contains_exactly_three_inputs() -> None:
    prompt = build_prompt(
        technique_id="T1059",
        discriminator=(
            "process_name is powershell.exe followed by an encoded command"
        ),
        field_names=DECLARED_FIELDS,
        intel=MockIntelPort(),
    )
    assert prompt == PROMPT_SNAPSHOT.read_text(encoding="utf-8").rstrip("\n")
    assert prompt.count("TTP:") == 1
    assert prompt.count("DECLARED FIELDS:") == 1
    assert prompt.count("DISCRIMINATOR:") == 1
    assert "TITLE:" not in prompt
    assert "RATIONALE:" not in prompt
    assert "LOG SOURCES:" not in prompt


def test_mock_port_returns_only_synthetic_bounded_snippets() -> None:
    port = MockIntelPort()
    snippet = port.get_threat("synthetic-ttp-1")
    assert snippet.tacticTechnique == "T1059"
    assert snippet.summary
    matches = port.search_threats("T1059")
    assert [item.id for item in matches] == ["synthetic-ttp-1", "synthetic-ttp-2"]
    assert all(item.tacticTechnique == "T1059" for item in matches)
    assert list(port.search_threats("T9999")) == []
    with pytest.raises(KeyError):
        port.get_threat("unknown")
    with pytest.raises(ValueError):
        port.search_threats("   ")


def test_mock_port_and_prompt_make_no_socket_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []

    def _record(*args: object, **kwargs: object) -> None:
        calls.append(args)

    monkeypatch.setattr(socket, "create_connection", _record)
    monkeypatch.setattr(socket, "getaddrinfo", _record)
    port = MockIntelPort()
    port.get_threat("synthetic-ttp-1")
    port.search_threats("T1059")
    build_prompt(
        technique_id="T1059",
        discriminator="process_name is powershell.exe",
        field_names=DECLARED_FIELDS,
        intel=port,
    )
    source = Path(mock_intel_port.__file__).read_text(encoding="utf-8")
    for forbidden in ("import socket", "import urllib", "import requests", "import httpx"):
        assert forbidden not in source
    assert calls == []


def test_blank_discriminator_and_provider_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        HypothesisDraftIn.model_validate(_draft_body(discriminator="   "))
    for key in ("provider", "protocol", "spend", "rawError", "status", "contentDigest"):
        with pytest.raises(ValidationError):
            HypothesisDraftIn.model_validate(_draft_body(**{key: "x"}))


def test_content_digest_ignores_source_order_and_title_case() -> None:
    first = content_digest(
        technique_id="T1059",
        log_sources=["endpoint-telemetry", "identity-events"],
        title="Encoded PowerShell from an Office Document",
    )
    second = content_digest(
        technique_id="T1059",
        log_sources=["identity-events", "endpoint-telemetry"],
        title="encoded powershell from an office document!",
    )
    assert first == second
    assert len(first) == 64
    assert normalized_title_words("Encoded  PowerShell!") == (
        "encoded",
        "powershell",
    )


def test_plan_candidates_dedups_caps_and_surfaces_near_duplicates() -> None:
    drafts = [
        HypothesisDraftIn.model_validate(
            _draft_body(
                discriminator=f"process_name is powershell.exe variant {index}",
                title=f"Encoded PowerShell variant {index}",
            )
        )
        for index in range(5)
    ]
    duplicate = ExistingProposal(
        id=uuid.uuid4(),
        technique_id="T1059",
        log_sources=("endpoint-telemetry",),
        title_words=frozenset(normalized_title_words(drafts[0].title)),
        content_digest=content_digest(
            technique_id=drafts[0].techniqueId,
            log_sources=drafts[0].logSources,
            title=drafts[0].title,
        ),
        discriminator_digest=discriminator_digest(drafts[0].discriminator),
    )
    plan = plan_candidates(drafts, existing=[duplicate])
    assert duplicate.id in plan.duplicate_ids
    assert len(plan.accepted) == MAX_PROPOSALS_PER_RUN
    assert plan.cap_truncated == len(drafts) - 1 - MAX_PROPOSALS_PER_RUN

    near_existing = ExistingProposal(
        id=uuid.uuid4(),
        technique_id="T1059",
        log_sources=("endpoint-telemetry",),
        title_words=frozenset({"encoded", "powershell", "document"}),
        content_digest="f" * 64,
        discriminator_digest="0" * 64,
    )
    near_draft = HypothesisDraftIn.model_validate(_draft_body())
    near = plan_candidates([near_draft], existing=[near_existing])
    assert near.accepted == (near_draft,)
    assert near.near_duplicate_ids == (near_existing.id,)


def test_same_content_with_a_different_discriminator_is_a_conflict() -> None:
    draft = HypothesisDraftIn.model_validate(_draft_body())
    stored = ExistingProposal(
        id=uuid.uuid4(),
        technique_id=draft.techniqueId,
        log_sources=tuple(sorted(draft.logSources)),
        title_words=frozenset(normalized_title_words(draft.title)),
        content_digest=content_digest(
            technique_id=draft.techniqueId,
            log_sources=draft.logSources,
            title=draft.title,
        ),
        discriminator_digest=discriminator_digest("a different discriminator"),
    )
    plan = plan_candidates([draft], existing=[stored])
    assert plan.duplicate_ids == ()
    assert plan.content_conflict_ids == (stored.id,)
    assert plan.accepted == ()


# --- database harness -------------------------------------------------------


class StubEnvironment:
    """Structural stand-in for the frozen M6-R4-B result port."""

    def __init__(self, declaration_digest: str) -> None:
        self.declaration_digest = declaration_digest
        self.status = "READY"
        self.gaps: list[SimpleNamespace] = []

    def evaluate(self, techniqueId: str, declarationDigest: str) -> SimpleNamespace:
        assert declarationDigest == self.declaration_digest
        return SimpleNamespace(
            status=self.status,
            gaps=list(self.gaps),
            declarationDigest=declarationDigest,
            techniqueId=techniqueId,
        )


def _disable_write_guards(connection: Any) -> None:
    for table, trigger in (
        ("m6.generation_runs", "trg_m6_generation_runs_immutable"),
        ("m6.hypothesis_proposals", "trg_m6_hypothesis_proposals_immutable"),
        ("m6.environment_declarations", "trg_m6_environment_declarations_immutable"),
        ("governance.audit_events", "trg_governance_audit_events_immutable"),
    ):
        connection.execute(
            text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
        )


def _enable_write_guards(connection: Any) -> None:
    for table, trigger in (
        ("m6.generation_runs", "trg_m6_generation_runs_immutable"),
        ("m6.hypothesis_proposals", "trg_m6_hypothesis_proposals_immutable"),
        ("m6.environment_declarations", "trg_m6_environment_declarations_immutable"),
        ("governance.audit_events", "trg_governance_audit_events_immutable"),
    ):
        connection.execute(
            text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
        )


def _reset_work(engine: Engine) -> None:
    with engine.begin() as connection:
        _disable_write_guards(connection)
        params = {"a": ORG_A, "b": ORG_B}
        connection.execute(
            text(
                "DELETE FROM governance.audit_events "
                "WHERE customer_id IN (:a, :b) "
                "AND object_type = 'hypothesis_proposal'"
            ),
            params,
        )
        connection.execute(
            text("DELETE FROM m6.generation_runs WHERE customer_id IN (:a, :b)"),
            params,
        )
        connection.execute(
            text("DELETE FROM m6.hypothesis_proposals WHERE customer_id IN (:a, :b)"),
            params,
        )
        _enable_write_guards(connection)


def _purge_all(engine: Engine, user_ids: Sequence[uuid.UUID]) -> None:
    with engine.begin() as connection:
        _disable_write_guards(connection)
        connection.execute(
            text(
                "DELETE FROM governance.audit_events "
                "WHERE customer_id IN (:a, :b) OR actor_id = ANY(CAST(:users AS uuid[]))"
            ),
            {"a": ORG_A, "b": ORG_B, "users": list(user_ids)},
        )
        connection.execute(
            text("DELETE FROM m6.generation_runs WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM m6.hypothesis_proposals WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        connection.execute(
            text("DELETE FROM m6.environment_declarations WHERE customer_id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )
        _enable_write_guards(connection)
        connection.execute(
            text(
                "DELETE FROM identity.customer_access WHERE user_id = "
                "ANY(CAST(:users AS uuid[])) OR customer_id IN (:a, :b)"
            ),
            {"a": ORG_A, "b": ORG_B, "users": list(user_ids)},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles WHERE user_id = "
                "ANY(CAST(:users AS uuid[]))"
            ),
            {"users": list(user_ids)},
        )
        connection.execute(
            text(
                "DELETE FROM identity.users WHERE id = ANY(CAST(:users AS uuid[]))"
            ),
            {"users": list(user_ids)},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": ORG_A, "b": ORG_B},
        )


def _create_user(
    connection: Any, key: str, roles: Sequence[str], orgs: Sequence[uuid.UUID]
) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"m6r4c-{key}-{uuid.uuid4().hex[:10]}@test.local"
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
    for org_id in orgs:
        connection.execute(
            text(
                "INSERT INTO identity.customer_access "
                "(user_id, customer_id, access_level) VALUES (:id, :customer, 'read')"
            ),
            {"id": user_id, "customer": org_id},
        )
    return user_id, email


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    users: dict[str, tuple[uuid.UUID, str]] = {}
    try:
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'M6-R4-C tenant A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar'), "
                    "(:b, 'M6-R4-C tenant B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['synthetic'], 'qradar')"
                ),
                {"a": ORG_A, "b": ORG_B},
            )
            users["analyst"] = _create_user(
                connection, "analyst", ("ANALYST",), (ORG_A,)
            )
            users["reviewer"] = _create_user(
                connection, "reviewer", ("REVIEWER",), (ORG_A,)
            )
            users["self_review"] = _create_user(
                connection, "self-review", ("ANALYST", "REVIEWER"), (ORG_A,)
            )

        declaration = parse_environment_declaration(
            (ENV_FIXTURES / "m6r4_synthetic_environment_valid.yaml").read_bytes()
        )
        with Session(bind=runtime) as session:
            session.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(ORG_A)},
            )
            outcome = commit_environment_declaration(
                session,
                customer_id=ORG_A,
                allowed_customer_ids=[ORG_A],
                declaration=declaration,
            )
            session.commit()
        summary = outcome.summary

        stub = StubEnvironment(summary.declarationDigest)
        settings = build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
        app = create_app(settings)
        parent = APIRouter(prefix=BASE)
        parent.include_router(hunting_router)
        app.include_router(parent)
        app.state.environment_port = stub
        with TestClient(app) as client:
            yield {
                "client": client,
                "stub": stub,
                "migrator": migrator,
                "runtime": runtime,
                "declaration": summary,
                "users": users,
            }
    finally:
        _purge_all(migrator, [item[0] for item in users.values()])
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def api(harness: dict[str, Any]) -> dict[str, Any]:
    _reset_work(harness["migrator"])
    harness["stub"].status = "READY"
    harness["stub"].gaps = []
    return harness


def _headers(harness: dict[str, Any], key: str) -> dict[str, str]:
    return {"X-Dev-User": harness["users"][key][1]}


def _generate(
    harness: dict[str, Any], headers: dict[str, str], body: dict[str, Any]
) -> Any:
    return harness["client"].post(
        f"{BASE}/customers/{ORG_A}/hypothesis-generations",
        json=body,
        headers=headers,
    )


def _decide(
    harness: dict[str, Any],
    headers: dict[str, str],
    proposal_id: str,
    *,
    decision: str = "ACCEPT",
    expected: str | None = None,
) -> Any:
    return harness["client"].post(
        f"{BASE}/customers/{ORG_A}/hypothesis-proposals/{proposal_id}/decisions",
        json={
            "expectedRevisionId": expected or proposal_id,
            "decision": decision,
            "rationale": "independent human review",
        },
        headers=headers,
    )


def _count(engine: Engine, sql: str, **params: Any) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(sql), params).scalar_one())


# --- database: generation, validation, dedup and scope (AC-04, AC-05) ------


@db
def test_generation_returns_201_proposed_with_one_run(api: dict[str, Any]) -> None:
    response = _generate(api, _headers(api, "analyst"), _draft_body())
    assert response.status_code == 201, response.text
    payload = response.json()
    proposal = payload["proposals"][0]
    assert proposal["status"] == "PROPOSED"
    assert proposal["declarationRevisionId"] == str(api["declaration"].id)
    assert len(proposal["contentDigest"]) == 64
    assert payload["run"]["status"] == "generated"
    assert payload["run"]["reason"]
    assert payload["run"]["proposalIds"] == [proposal["id"]]
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 1
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.generation_runs WHERE customer_id = :c",
        c=ORG_A,
    ) == 1


@db
def test_repeat_digest_returns_the_existing_proposal_and_keeps_one_row(
    api: dict[str, Any],
) -> None:
    first = _generate(api, _headers(api, "analyst"), _draft_body())
    assert first.status_code == 201, first.text
    first_id = first.json()["proposals"][0]["id"]

    second = _generate(api, _headers(api, "analyst"), _draft_body())
    assert second.status_code == 200, second.text
    assert second.json()["proposals"][0]["id"] == first_id
    assert f"idempotent duplicate of {first_id}" in second.json()["run"]["reason"]
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 1


@db
def test_same_content_with_a_different_discriminator_is_409_not_an_idempotent_200(
    api: dict[str, Any],
) -> None:
    first = _generate(api, _headers(api, "analyst"), _draft_body())
    assert first.status_code == 201, first.text
    first_proposal = first.json()["proposals"][0]

    variant = _generate(
        api,
        _headers(api, "analyst"),
        _draft_body(
            discriminator="process_name is cmd.exe spawned by an office document"
        ),
    )
    assert variant.status_code == 409, variant.text
    assert "discriminator" in variant.json()["message"]
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 1
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE id = :p",
        p=uuid.UUID(first_proposal["id"]),
    ) == 1


@db
def test_near_duplicate_is_recorded_in_the_run_reason(api: dict[str, Any]) -> None:
    first = _generate(api, _headers(api, "analyst"), _draft_body())
    assert first.status_code == 201, first.text
    first_id = first.json()["proposals"][0]["id"]

    near = _generate(
        api,
        _headers(api, "analyst"),
        _draft_body(
            discriminator=(
                "process_name is powershell.exe with an encoded payload"
            ),
            title="Encoded PowerShell from an office document variant",
        ),
    )
    assert near.status_code == 201, near.text
    assert f"near-duplicate of {first_id}" in near.json()["run"]["reason"]
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 2


@db
def test_same_discriminator_with_different_content_is_409_not_500(
    api: dict[str, Any],
) -> None:
    first = _generate(api, _headers(api, "analyst"), _draft_body())
    assert first.status_code == 201, first.text
    variant = _generate(
        api,
        _headers(api, "analyst"),
        _draft_body(title="PowerShell encoded command with a changed title"),
    )
    assert variant.status_code == 409, variant.text
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 1


@db
def test_blank_discriminator_and_unknown_source_are_422(api: dict[str, Any]) -> None:
    blank = _generate(
        api, _headers(api, "analyst"), _draft_body(discriminator="   ")
    )
    assert blank.status_code == 422, blank.text
    unknown = _generate(
        api,
        _headers(api, "analyst"),
        _draft_body(logSources=["not-declared-source"]),
    )
    assert unknown.status_code == 422, unknown.text
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 0


@db
def test_provider_shaped_client_fields_are_422(api: dict[str, Any]) -> None:
    for key in ("provider", "protocol", "spend", "rawError"):
        response = _generate(
            api, _headers(api, "analyst"), _draft_body(**{key: "forbidden"})
        )
        assert response.status_code == 422, f"{key}: {response.text}"


@db
def test_blocked_telemetry_creates_a_paused_run_with_no_proposal(
    api: dict[str, Any],
) -> None:
    api["stub"].status = "BLOCKED_TELEMETRY"
    api["stub"].gaps = [SimpleNamespace(kind="MISSING_FIELD", name="command_line")]
    response = _generate(api, _headers(api, "analyst"), _draft_body())
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["proposals"] == []
    assert payload["run"]["status"] == "paused"
    assert "BLOCKED_TELEMETRY" in payload["run"]["reason"]
    assert "command_line" in payload["run"]["reason"]
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 0
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.generation_runs WHERE customer_id = :c",
        c=ORG_A,
    ) == 1


@db
def test_foreign_customer_and_unknown_declaration_are_404(api: dict[str, Any]) -> None:
    foreign = api["client"].post(
        f"{BASE}/customers/{ORG_B}/hypothesis-generations",
        json=_draft_body(),
        headers=_headers(api, "analyst"),
    )
    assert foreign.status_code == 404, foreign.text
    missing_revision = _generate(
        api,
        _headers(api, "analyst"),
        _draft_body(revision_id=uuid.uuid4()),
    )
    assert missing_revision.status_code == 404, missing_revision.text
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 0


# --- database: human gate and derived status (AC-06) ------------------------


@db
def test_author_cannot_review_own_proposal_and_denial_is_audited(
    api: dict[str, Any],
) -> None:
    generated = _generate(api, _headers(api, "self_review"), _draft_body())
    assert generated.status_code == 201, generated.text
    proposal_id = generated.json()["proposals"][0]["id"]

    response = _decide(api, _headers(api, "self_review"), proposal_id)
    assert response.status_code == 403, response.text
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM governance.audit_events "
        "WHERE object_type = 'hypothesis_proposal' AND object_id = :p "
        "AND action = 'HYPOTHESIS_PROPOSAL_REVIEW_DENIED'",
        p=uuid.UUID(proposal_id),
    ) == 1
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM governance.audit_events "
        "WHERE object_id = :p AND action = 'HYPOTHESIS_PROPOSAL_ACCEPTED'",
        p=uuid.UUID(proposal_id),
    ) == 0


@db
def test_reviewer_accepts_and_status_is_derived_from_append_only_audit(
    api: dict[str, Any],
) -> None:
    generated = _generate(api, _headers(api, "analyst"), _draft_body())
    assert generated.status_code == 201, generated.text
    proposal_id = generated.json()["proposals"][0]["id"]

    accepted = _decide(api, _headers(api, "reviewer"), proposal_id)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "ACCEPTED"
    assert accepted.json()["decision"] == "ACCEPT"

    listing = api["client"].get(
        f"{BASE}/customers/{ORG_A}/hypothesis-proposals",
        headers=_headers(api, "analyst"),
    )
    assert listing.status_code == 200, listing.text
    row = next(item for item in listing.json() if item["id"] == proposal_id)
    assert row["status"] == "ACCEPTED"

    repeat = _decide(api, _headers(api, "reviewer"), proposal_id)
    assert repeat.status_code == 409, repeat.text
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 1


@db
def test_stale_expected_revision_is_a_conflict(api: dict[str, Any]) -> None:
    generated = _generate(api, _headers(api, "analyst"), _draft_body())
    proposal_id = generated.json()["proposals"][0]["id"]
    response = _decide(
        api,
        _headers(api, "reviewer"),
        proposal_id,
        expected=str(uuid.uuid4()),
    )
    assert response.status_code == 409, response.text


@db
def test_decision_on_foreign_or_unknown_proposal_is_404(api: dict[str, Any]) -> None:
    generated = _generate(api, _headers(api, "analyst"), _draft_body())
    proposal_id = generated.json()["proposals"][0]["id"]

    foreign = api["client"].post(
        f"{BASE}/customers/{ORG_B}/hypothesis-proposals/{proposal_id}/decisions",
        json={
            "expectedRevisionId": proposal_id,
            "decision": "ACCEPT",
        },
        headers=_headers(api, "reviewer"),
    )
    assert foreign.status_code == 404, foreign.text

    unknown = _decide(api, _headers(api, "reviewer"), str(uuid.uuid4()))
    assert unknown.status_code == 404, unknown.text


@db
def test_generation_and_decision_write_no_outbox_or_product(api: dict[str, Any]) -> None:
    def counts() -> tuple[int, int]:
        return (
            _count(api["migrator"], "SELECT count(*) FROM operations.outbox_events"),
            _count(api["migrator"], "SELECT count(*) FROM products.products"),
        )

    before = counts()
    generated = _generate(api, _headers(api, "analyst"), _draft_body())
    assert generated.status_code == 201, generated.text
    proposal_id = generated.json()["proposals"][0]["id"]
    assert _decide(api, _headers(api, "reviewer"), proposal_id).status_code == 200
    assert counts() == before


@db
def test_twenty_parallel_generations_have_one_winner_and_no_500(
    api: dict[str, Any],
) -> None:
    body = _draft_body()

    def run(_: int) -> tuple[int, str | None]:
        response = _generate(api, _headers(api, "analyst"), body)
        payload = response.json()
        proposals = payload.get("proposals") or []
        return response.status_code, (
            proposals[0]["id"] if proposals else None
        )

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(run, range(20)))
    statuses = [status for status, _ in results]
    assert statuses.count(201) == 1
    # AC-04 idempotency: identical concurrent repeats return 200 with the
    # stored proposal, so only one row is ever written and nothing is a 500.
    assert statuses.count(200) == 19
    assert statuses.count(500) == 0
    created_id = next(
        proposal_id
        for status, proposal_id in results
        if status == 201
    )
    assert created_id is not None
    assert all(
        proposal_id == created_id
        for status, proposal_id in results
        if status == 200
    )
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.hypothesis_proposals WHERE customer_id = :c",
        c=ORG_A,
    ) == 1
    # Every attempt is journalled: one generated run and 19 idempotent replays.
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.generation_runs WHERE customer_id = :c",
        c=ORG_A,
    ) == 20
    assert _count(
        api["migrator"],
        "SELECT count(*) FROM m6.generation_runs "
        "WHERE customer_id = :c AND status = 'generated' "
        "AND reason LIKE 'idempotent duplicate of %'",
        c=ORG_A,
    ) == 19
