"""M10-03: customer profile + deterministic relevance gate.

Pure cases need no database and open no socket. Database cases run against the
real test database at head 0044 and are skipped when the URLs are unset.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any, Literal, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.interfaces.analyst_api.schemas import ProfileContentRequest
from app.main import create_app
from app.modules.customers.importing import validate_profile
from app.modules.customers.models import ProfileContent, validate_website
from app.modules.hunting.relevance_gate import (
    GateFactor,
    RelevanceGateOut,
    gate_relevance,
    profile_platforms,
)
from app.modules.relevance import engine as engine_module
from app.modules.relevance.engine import RelevanceInput
from app.modules.relevance.service import (
    GATE_SKIP_ACTION,
    gate_report,
    relevance_input_for_profile,
)
from tests.conftest import build_settings
from tests.m8_llm_spy import socket_guard

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"
CUSTOMER_ID = uuid.UUID("00000000-0000-4000-8000-0000000c0001")

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-0000000c0a01")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-0000000c0b01")
CUSTOMER_C = uuid.UUID("00000000-0000-4000-8000-0000000c0c01")
PATCH_ORG = uuid.UUID("00000000-0000-4000-8000-0000000c0d01")
STEWARD_ID = uuid.UUID("00000000-0000-4000-8000-0000000c0d02")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _gate(
    profile: dict[str, Any],
    *,
    report_platforms: tuple[str, ...] = ("exchange",),
    applicability: Literal["partial", "exhaustive"] = "exhaustive",
    sectors: tuple[str, ...] = (),
    geography: tuple[str, ...] = (),
    context_complete: bool = True,
    inventory_approved: bool = False,
    rule_version: str = "relevance-v1",
) -> RelevanceGateOut:
    data = relevance_input_for_profile(
        profile,
        platforms=report_platforms,
        applicability=applicability,
        sectors=sectors,
        geography=geography,
        context_complete=context_complete,
        inventory_approved=inventory_approved,
        rule_version=rule_version,
    )
    return gate_relevance(CUSTOMER_ID, data)


def _profile(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "company": "M10-03 Synthetic Customer",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": ["windows"],
        "technologies": [],
        "siem": "qradar",
    }
    base.update(overrides)
    return base


# --- pure gate: mapping, three-valued decisions, invariant ------------------


def test_technologies_change_decision_to_match() -> None:
    without = _gate(_profile())
    assert without.outcome == "NO_MATCH"
    assert without.decision == "SKIP"

    with_technology = _gate(_profile(technologies=[" Exchange "]))
    assert with_technology.outcome == "MATCH"
    assert with_technology.decision == "GENERATE"
    platform_factor = next(f for f in with_technology.factors if f.factor == "platform")
    assert platform_factor.state == "MATCH"
    assert platform_factor.evidence_value == "exchange"

    assert profile_platforms({"platforms": ["Windows"], "technologies": ["Exchange"]}) == (
        "Windows",
        "Exchange",
    )
    assert profile_platforms({"platforms": None, "technologies": "Exchange"}) == ()


def test_unknown_never_goes_to_generation() -> None:
    partial = _gate(
        _profile(),
        report_platforms=("exchange",),
        applicability="partial",
    )
    assert partial.outcome == "UNKNOWN"
    assert partial.decision == "NEEDS_CONTEXT"

    incomplete = _gate(
        _profile(technologies=["Exchange"]),
        report_platforms=("exchange",),
        applicability="exhaustive",
        context_complete=False,
    )
    assert incomplete.outcome == "UNKNOWN"
    assert incomplete.decision == "NEEDS_CONTEXT"
    assert incomplete.factors == []


def test_sector_alone_never_produces_match() -> None:
    sector_only = _gate(
        _profile(sector="aviation", platforms=["windows"], technologies=[]),
        report_platforms=("exchange",),
        applicability="partial",
        sectors=("aviation",),
    )
    assert sector_only.outcome == "UNKNOWN"
    assert sector_only.decision == "NEEDS_CONTEXT"
    sector_factor = next(f for f in sector_only.factors if f.factor == "sector")
    assert sector_factor.state == "MATCH"

    exhaustive = _gate(
        _profile(sector="aviation", platforms=["windows"], technologies=[]),
        report_platforms=("exchange",),
        applicability="exhaustive",
        sectors=("aviation",),
    )
    assert exhaustive.outcome == "NO_MATCH"
    assert exhaustive.decision == "SKIP"

    no_platforms = _gate(
        _profile(sector="aviation", platforms=[], technologies=[]),
        report_platforms=("exchange",),
        applicability="partial",
        sectors=("aviation",),
    )
    assert no_platforms.outcome == "UNKNOWN"


def test_gate_output_contract_is_deterministic_and_socket_free() -> None:
    profile = _profile(technologies=["Exchange"])
    with socket_guard():
        first = _gate(profile)
        second = _gate(profile)
    assert first.model_dump() == second.model_dump()
    assert set(first.model_dump()) == {
        "customerId",
        "outcome",
        "factors",
        "ruleVersion",
        "decision",
    }
    assert first.customerId == CUSTOMER_ID
    assert first.ruleVersion == "relevance-v1"
    assert first.factors
    assert all(isinstance(factor, GateFactor) for factor in first.factors)
    assert set(first.factors[0].model_dump()) == {
        "factor",
        "state",
        "evidence_field",
        "evidence_value",
        "explanation",
    }
    with pytest.raises(ValidationError):
        RelevanceGateOut.model_validate(
            {**first.model_dump(), "decision": "MAYBE"}
        )
    with pytest.raises(ValidationError):
        RelevanceGateOut.model_validate({**first.model_dump(), "extra": True})


def test_incomplete_context_never_calls_engine_evaluate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(data: RelevanceInput) -> Any:
        raise AssertionError("evaluate() must not run for incomplete context")

    monkeypatch.setattr(engine_module, "evaluate", _boom)
    data = RelevanceInput(
        platforms=("exchange",),
        applicability="exhaustive",
        sectors=("aviation",),
        geography=("Kazakhstan",),
        org_platforms=("exchange",),
        org_sector="aviation",
        org_geo=("Kazakhstan",),
        context_complete=False,
    )
    out = gate_relevance(CUSTOMER_ID, data)
    assert out.outcome == "UNKNOWN"
    assert out.decision == "NEEDS_CONTEXT"
    assert out.factors == []
    assert out.ruleVersion == "relevance-v1"

    service_out = gate_report(
        cast(Session, object()),
        customer_id=CUSTOMER_ID,
        profile_content=_profile(technologies=["Exchange"]),
        report_revision_id=uuid.uuid4(),
        platforms=("exchange",),
        applicability="exhaustive",
        context_complete=False,
    )
    assert service_out.outcome == "UNKNOWN"
    assert service_out.decision == "NEEDS_CONTEXT"
    assert service_out.factors == []


# --- website validation and isolation from the decision ---------------------


@pytest.mark.parametrize(
    "website",
    [
        "https://example.com",
        "http://sub.example.co.uk/path?x=1#frag",
        "https://example.com:8443/a",
    ],
)
def test_valid_website_is_accepted(website: str) -> None:
    assert validate_website(website) == website
    parsed = ProfileContent.model_validate({"website": website})
    assert parsed.website == website
    request = ProfileContentRequest.model_validate(
        {"content": _profile(website=website), "expected_revision": 0}
    )
    assert request.content["website"] == website


@pytest.mark.parametrize(
    "website",
    [
        "",
        "not-a-url",
        "example.com",
        "ftp://example.com",
        "javascript:alert(1)",
        "https://",
        "https://exa mple.com",
        "https://user:pass@example.com",
        "https://example.com:99999",
        " https://example.com",
        "https://example.com\\evil",
        "https://" + "a" * 2050 + ".com",
    ],
)
def test_invalid_website_is_rejected(website: str) -> None:
    with pytest.raises(ValueError):
        validate_website(website)
    with pytest.raises(ValidationError):
        ProfileContent.model_validate({"website": website})
    with pytest.raises(ValidationError):
        ProfileContentRequest.model_validate(
            {"content": _profile(website=website), "expected_revision": 0}
        )


def test_validate_profile_accepts_technologies_and_rejects_bad_website() -> None:
    valid = _profile(website="https://example.com", technologies=["Exchange", "Windows"])
    assert validate_profile(valid) == []

    bad_website = _profile(website="not-a-url")
    issues = validate_profile(bad_website)
    assert [(i.field, i.code) for i in issues] == [
        ("website", "PROFILE_WEBSITE_INVALID")
    ]

    bad_technologies = _profile(technologies="Exchange")
    issues = validate_profile(bad_technologies)
    assert [(i.field, i.code) for i in issues] == [
        ("technologies", "PROFILE_FIELD_TYPE")
    ]

    bad_types = _profile(sector=7, geo=["Kazakhstan", 7], website=42)
    codes = {(i.field, i.code) for i in validate_profile(bad_types)}
    assert ("sector", "PROFILE_FIELD_TYPE") in codes
    assert ("geo", "PROFILE_FIELD_TYPE") in codes
    assert ("website", "PROFILE_FIELD_TYPE") in codes

    extra = _profile(website="https://example.com", custom_extension={"keep": True})
    assert validate_profile(extra) == []
    assert ProfileContent.model_validate(extra).model_extra == {
        "company": "M10-03 Synthetic Customer",
        "custom_extension": {"keep": True},
    }


def test_website_does_not_affect_gate_input_or_outcome() -> None:
    base = _profile(technologies=["Exchange"])
    with_website = {**base, "website": "https://northwind.example"}
    other_website = {**base, "website": "https://other.example"}
    without_website = {k: v for k, v in base.items() if k != "website"}

    kwargs: dict[str, Any] = {
        "platforms": ("exchange",),
        "applicability": "exhaustive",
        "sectors": ("aviation",),
        "geography": ("Kazakhstan",),
    }
    inputs = [
        relevance_input_for_profile(content, **kwargs)
        for content in (base, with_website, other_website, without_website)
    ]
    assert inputs[0] == inputs[1] == inputs[2] == inputs[3]
    outputs = [gate_relevance(CUSTOMER_ID, data) for data in inputs]
    assert outputs[0].model_dump() == outputs[1].model_dump()
    assert outputs[0].model_dump() == outputs[2].model_dump()
    assert outputs[0].model_dump() == outputs[3].model_dump()
    assert outputs[0].outcome == "MATCH"


def test_relevance_module_never_mentions_website() -> None:
    relevance_dir = REPO_ROOT / "backend" / "app" / "modules" / "relevance"
    hits = [
        path.name
        for path in sorted(relevance_dir.rglob("*.py"))
        if "website" in path.read_text(encoding="utf-8")
    ]
    assert hits == []
    engine_source = (relevance_dir / "engine.py").read_text(encoding="utf-8")
    assert "context_complete: bool = True" in engine_source
    assert "sector agreement alone is not proof" in engine_source


# --- database: gate_report for every client + SKIP audit --------------------


def _disable_triggers(connection: Any, tables: tuple[str, ...]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))


def _enable_triggers(connection: Any, tables: tuple[str, ...]) -> None:
    for table in tables:
        connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def _purge(engine: Engine, org_ids: tuple[uuid.UUID, ...], user_ids: tuple[uuid.UUID, ...]) -> None:
    tables = ("governance.audit_events", "customers.profile_revisions")
    with engine.begin() as connection:
        _disable_triggers(connection, tables)
        for table in tables:
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id = ANY(:ids)"),
                {"ids": list(org_ids)},
            )
        _enable_triggers(connection, tables)
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id = ANY(:ids)"),
            {"ids": list(org_ids)},
        )
        if user_ids:
            connection.execute(
                text("DELETE FROM identity.user_roles WHERE user_id = ANY(:ids)"),
                {"ids": list(user_ids)},
            )
            connection.execute(
                text("DELETE FROM identity.users WHERE id = ANY(:ids)"),
                {"ids": list(user_ids)},
            )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = ANY(:ids)"),
            {"ids": list(org_ids)},
        )


@db
def test_gate_report_covers_all_clients_and_audits_skip() -> None:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    report_revision_id = uuid.uuid4()
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:a, 'M10-03 gate A', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['windows'], 'qradar'), "
                    "(:b, 'M10-03 gate B', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY['windows'], 'qradar'), "
                    "(:c, 'M10-03 gate C', 'aviation', ARRAY['Kazakhstan'], "
                    "ARRAY[]::varchar[], 'qradar')"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B, "c": CUSTOMER_C},
            )
        with Session(engine) as session, session.begin():
            matched = gate_report(
                session,
                customer_id=CUSTOMER_A,
                profile_content=_profile(technologies=["Exchange"]),
                report_revision_id=report_revision_id,
                platforms=("exchange",),
                applicability="exhaustive",
            )
            skipped = gate_report(
                session,
                customer_id=CUSTOMER_B,
                profile_content=_profile(),
                report_revision_id=report_revision_id,
                platforms=("exchange",),
                applicability="exhaustive",
            )
            unknown = gate_report(
                session,
                customer_id=CUSTOMER_C,
                profile_content=_profile(platforms=[], technologies=[]),
                report_revision_id=report_revision_id,
                platforms=("exchange",),
                applicability="exhaustive",
            )
        assert (matched.outcome, matched.decision) == ("MATCH", "GENERATE")
        assert (skipped.outcome, skipped.decision) == ("NO_MATCH", "SKIP")
        assert (unknown.outcome, unknown.decision) == ("UNKNOWN", "NEEDS_CONTEXT")

        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT customer_id, action, object_type, object_id, payload "
                    "FROM governance.audit_events WHERE customer_id = :customer"
                ),
                {"customer": CUSTOMER_B},
            ).mappings().all()
        assert len(rows) == 1
        row = rows[0]
        assert row["action"] == GATE_SKIP_ACTION
        assert row["object_type"] == "relevance_gate"
        assert row["object_id"] == report_revision_id
        payload = row["payload"]
        assert payload["outcome"] == "NO_MATCH"
        assert payload["decision"] == "SKIP"
        assert payload["ruleVersion"] == "relevance-v1"
        assert len(payload["gateDigest"]) == 64

        # The same client/report/profile digest is idempotent and UNKNOWN never
        # adds a SKIP audit row.
        with Session(engine) as session, session.begin():
            gate_report(
                session,
                customer_id=CUSTOMER_B,
                profile_content=_profile(),
                report_revision_id=report_revision_id,
                platforms=("exchange",),
                applicability="exhaustive",
            )
            gate_report(
                session,
                customer_id=CUSTOMER_B,
                profile_content=_profile(),
                report_revision_id=report_revision_id,
                platforms=("exchange",),
                applicability="partial",
            )
        with engine.connect() as connection:
            count = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id = :customer AND action = :action"
                ),
                {"customer": CUSTOMER_B, "action": GATE_SKIP_ACTION},
            ).scalar_one()
            other_rows = connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id IN (:a, :c)"
                ),
                {"a": CUSTOMER_A, "c": CUSTOMER_C},
            ).scalar_one()
        assert count == 1
        assert other_rows == 0
    finally:
        _purge(engine, (CUSTOMER_A, CUSTOMER_B, CUSTOMER_C), ())
        engine.dispose()


@db
def test_http_profile_patch_validates_website_and_stores_technologies() -> None:
    assert MIGRATOR_URL and RUNTIME_URL
    engine = create_engine(MIGRATOR_URL)
    email = f"m10-03-steward-{STEWARD_ID.hex[-8:]}@test.local"
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) "
                    "VALUES (:id, 'M10-03 patch org', 'aviation', "
                    "ARRAY['Kazakhstan'], ARRAY['windows'], 'qradar') "
                    "ON CONFLICT (id) DO NOTHING"
                ),
                {"id": PATCH_ORG},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name) "
                    "VALUES (:id, :email, :email) ON CONFLICT (id) DO NOTHING"
                ),
                {"id": STEWARD_ID, "email": email},
            )
            connection.execute(
                text("DELETE FROM identity.user_roles WHERE user_id = :id"),
                {"id": STEWARD_ID},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, 'CUSTOMER_STEWARD')"
                ),
                {"id": STEWARD_ID},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.customer_access "
                    "(user_id, customer_id, access_level) "
                    "VALUES (:id, :customer, 'write') ON CONFLICT DO NOTHING"
                ),
                {"id": STEWARD_ID, "customer": PATCH_ORG},
            )
        app = create_app(
            build_settings(
                app_env=AppEnv.DEVELOPMENT,
                enable_dev_identity=True,
                database_url=RUNTIME_URL,
            )
        )
        headers = {"X-Dev-User": email}
        path = f"{BASE}/customers/{PATCH_ORG}/profile"
        content = {
            "schema": "organization-context/v1",
            "company": "M10-03 patch org",
            "sector": "aviation",
            "geo": ["Kazakhstan"],
            "platforms": ["windows"],
            "technologies": ["Exchange"],
            "website": "https://example.test",
            "siem": "qradar",
        }
        with TestClient(app) as client:
            bad_website = client.patch(
                path,
                json={
                    "content": {**content, "website": "javascript:alert(1)"},
                    "expected_revision": 0,
                },
                headers=headers,
            )
            assert bad_website.status_code == 422, bad_website.text

            bad_technologies = client.patch(
                path,
                json={
                    "content": {**content, "technologies": "Exchange"},
                    "expected_revision": 0,
                },
                headers=headers,
            )
            assert bad_technologies.status_code == 422, bad_technologies.text

            created = client.patch(
                path,
                json={"content": content, "expected_revision": 0},
                headers=headers,
            )
            assert created.status_code == 200, created.text
            revision_id = created.json()["id"]

            detail = client.get(
                f"{BASE}/customers/{PATCH_ORG}/revisions/profile/{revision_id}",
                headers=headers,
            )
            assert detail.status_code == 200, detail.text
            stored = detail.json()["content"]
            assert stored["website"] == "https://example.test"
            assert stored["technologies"] == ["Exchange"]

            bad_scheme = client.patch(
                path,
                json={
                    "content": {**content, "website": "ftp://example.test"},
                    "expected_revision": 1,
                },
                headers=headers,
            )
            assert bad_scheme.status_code == 422, bad_scheme.text

        with engine.connect() as connection:
            revisions = connection.execute(
                text(
                    "SELECT count(*) FROM customers.profile_revisions "
                    "WHERE customer_id = :customer"
                ),
                {"customer": PATCH_ORG},
            ).scalar_one()
        assert revisions == 1
    finally:
        _purge(engine, (PATCH_ORG,), (STEWARD_ID,))
        engine.dispose()
