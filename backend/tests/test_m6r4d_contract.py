"""M6-R4-D: the hunting slice is registered once and joined to the B check.

The contract is additive: the three M6 operations appear exactly once in the
analyst snapshot, no operator path or operator-only property appears, and the
environment port is built from the request session through the frozen B
implementation. `app.state.environment_port` stays the explicit override seam
the M6-R4-C slice tests use; production has no global port because the check is
scoped to one customer head.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.interfaces.analyst_api import hunting_routes
from app.main import create_app
from tests.conftest import build_settings

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
SNAPSHOT = CONTRACTS / "analyst" / "openapi.json"

M6_PATHS = {
    "/api/analyst/v1/customers/{customer_id}/hypothesis-generations",
    "/api/analyst/v1/customers/{customer_id}/hypothesis-proposals",
    "/api/analyst/v1/customers/{customer_id}/hypothesis-proposals/"
    "{proposal_id}/decisions",
}

M6_SCHEMAS = {
    "HypothesisDraftIn",
    "HypothesisDraftOut",
    "GenerationOut",
    "GenerationRunOut",
    "DecisionRequest",
    "DecisionOut",
}

OPERATOR_ONLY_PROPERTIES = {
    "dedupe_key",
    "adapter_key",
    "invoke_count",
    "budget",
    "usage",
    "spend",
    "raw_error",
}


def _spec() -> dict[str, Any]:
    return create_app(build_settings()).openapi()


def _property_names(node: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            names.update(properties)
        for value in node.values():
            names |= _property_names(value)
    elif isinstance(node, list):
        for value in node:
            names |= _property_names(value)
    return names


def test_hunting_routes_are_registered_exactly_once() -> None:
    paths = _spec()["paths"]
    assert set(paths) >= M6_PATHS
    assert not any(path.startswith("/api/operator") for path in paths)
    generation = paths[
        "/api/analyst/v1/customers/{customer_id}/hypothesis-generations"
    ]
    assert set(generation) == {"post"}
    assert "201" in generation["post"]["responses"]
    decisions = paths[
        "/api/analyst/v1/customers/{customer_id}/hypothesis-proposals/"
        "{proposal_id}/decisions"
    ]
    assert set(decisions) == {"post"}


def test_contract_adds_the_m6_schemas_without_operator_properties() -> None:
    spec = _spec()
    schemas = spec["components"]["schemas"]
    assert set(schemas) >= M6_SCHEMAS
    assert _property_names(spec) & OPERATOR_ONLY_PROPERTIES == set()
    decision = schemas["DecisionRequest"]["properties"]
    assert decision["decision"]["enum"] == ["ACCEPT", "REJECT"]
    assert "PROPOSED" in json.dumps(schemas["HypothesisDraftOut"])


def test_frozen_snapshot_matches_the_live_app() -> None:
    assert SNAPSHOT.exists(), (
        "contracts/analyst/openapi.json is missing; run "
        "`uv run --directory backend python export_openapi.py`"
    )
    assert json.loads(SNAPSHOT.read_text(encoding="utf-8")) == _spec()


def test_environment_port_is_built_from_the_request_session(monkeypatch: Any) -> None:
    customer_id = uuid.UUID("00000000-0000-4000-8000-00000007e0a1")
    identity = SimpleNamespace(customer_ids=(customer_id,))
    session = object()
    sentinel = object()
    captured: dict[str, Any] = {}

    def fake_from_session(
        cls: type,
        given_session: object,
        *,
        customer_id: uuid.UUID,
        allowed_customer_ids: Any,
    ) -> object:
        captured["session"] = given_session
        captured["customer_id"] = customer_id
        captured["allowed"] = list(allowed_customer_ids)
        return sentinel

    monkeypatch.setattr(
        hunting_routes.EnvironmentCheck,
        "from_session",
        classmethod(fake_from_session),
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace()),
        state=SimpleNamespace(),
    )

    port = hunting_routes.get_environment_port(
        request,
        session=session,
        identity=identity,
        customer_id=customer_id,
    )

    assert port is sentinel
    assert captured == {
        "session": session,
        "customer_id": customer_id,
        "allowed": [customer_id],
    }


def test_the_configured_port_wins_over_the_database_build(monkeypatch: Any) -> None:
    stub = object()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(environment_port=stub)),
        state=SimpleNamespace(),
    )

    def never(*args: object, **kwargs: object) -> object:
        raise AssertionError("the database build must not run when a port is set")

    monkeypatch.setattr(
        hunting_routes.EnvironmentCheck, "from_session", classmethod(never)
    )
    port = hunting_routes.get_environment_port(
        request,
        session=object(),
        identity=SimpleNamespace(customer_ids=()),
        customer_id=uuid.uuid4(),
    )
    assert port is stub
