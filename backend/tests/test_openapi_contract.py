"""The committed OpenAPI snapshots are the frozen contracts (M1-01, M3-01-C).

The analyst snapshot must stay byte-for-byte what the analyst web app consumes:
the operator API is a separate factory and may not widen it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.main import create_app
from app.operator_main import create_operator_app
from tests.conftest import build_settings

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
SNAPSHOT = CONTRACTS / "analyst" / "openapi.json"
OPERATOR_SNAPSHOT = CONTRACTS / "operator" / "openapi.json"

OPERATOR_ONLY_PROPERTIES = {
    "dedupe_key",
    "adapter_key",
    "invoke_count",
    "budget",
    "usage",
    "spend",
    "raw_error",
}

ANALYST_REJECT_PATH = (
    "/api/analyst/v1/customers/{customer_id}/revisions/{entity_type}:reject"
)

M5_JOIN_PATHS = {
    "/api/analyst/v1/products/{product_id}/exports",
    "/api/analyst/v1/products/{product_id}/export",
    "/api/analyst/v1/products/{product_id}/deliveries",
    "/api/analyst/v1/search",
    "/api/analyst/v1/memory/records",
    "/api/analyst/v1/memory/history",
    "/api/analyst/v1/assessment/admiralty-ratings/{rating_id}:review",
}

M6_R4_JOIN_PATHS = {
    "/api/analyst/v1/customers/{customer_id}/hypothesis-generations",
    "/api/analyst/v1/customers/{customer_id}/hypothesis-proposals",
    "/api/analyst/v1/customers/{customer_id}/hypothesis-proposals/"
    "{proposal_id}/decisions",
}

M7_JOIN_PATHS = {
    "/api/analyst/v1/customers/{customer_id}/feed-items",
    "/api/analyst/v1/customers/{customer_id}/feed-proposals",
    "/api/analyst/v1/customers/{customer_id}/feed-proposals/"
    "{proposal_id}/decisions",
    "/api/analyst/v1/customers/{customer_id}/onboarding/threads",
    "/api/analyst/v1/customers/{customer_id}/onboarding/suggestions/"
    "{suggestion_id}/decisions",
    "/api/analyst/v1/customers/{customer_id}/agents/definitions",
    "/api/analyst/v1/customers/{customer_id}/agents/runs",
}

M8_JOIN_PATHS = {
    "/api/analyst/v1/customers/{customer_id}/egress/sources/{source_id}",
    "/api/analyst/v1/customers/{customer_id}/egress/sources/{source_id}/preview",
    "/api/analyst/v1/customers/{customer_id}/egress/audit",
    "/api/analyst/v1/customers/{customer_id}/feed-items/{item_id}/report-link",
    "/api/analyst/v1/customers/{customer_id}/feed-report-link-events",
    "/api/analyst/v1/customers/{customer_id}/cloud/model",
    "/api/analyst/v1/customers/{customer_id}/cloud/audit",
    "/api/analyst/v1/customers/{customer_id}/cloud/hypotheses/{proposal_id}",
    "/api/analyst/v1/customers/{customer_id}/cloud/hypotheses/"
    "{proposal_id}/context",
}

OPERATOR_PATHS = {
    "/api/operator/v1/ingestions",
    "/api/operator/v1/ingestions/{job_id}",
    "/api/operator/v1/ingestions/{job_id}/retry",
    "/api/operator/v1/ingestions/drain",
    "/api/operator/v1/jobs",
    "/api/operator/v1/budget",
    "/api/operator/v1/adapter-calls",
}

V1_IMPORT_PATH = (
    "/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/imports"
)

V3_LIVE_FETCH_PATH = (
    "/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/fetch-live"
)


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


def test_openapi_matches_frozen_snapshot() -> None:
    assert SNAPSHOT.exists(), (
        "contracts/analyst/openapi.json is missing; run "
        "`uv run --directory backend python export_openapi.py`"
    )
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    current = create_app(build_settings()).openapi()
    assert current == expected


def test_analyst_contract_has_no_operator_surface() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert not any(path.startswith("/api/operator") for path in expected["paths"])
    leaked = _property_names(expected) & OPERATOR_ONLY_PROPERTIES
    assert leaked == set(), f"operator-only properties leaked into analyst: {leaked}"
    assert create_app(build_settings()).openapi() == expected


def test_analyst_contract_has_the_reject_path_only() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert ANALYST_REJECT_PATH in expected["paths"]
    assert "reject" in json.dumps(expected["paths"][ANALYST_REJECT_PATH]).lower()
    assert ANALYST_REJECT_PATH not in OPERATOR_PATHS
    assert not any(path.endswith(":reject") for path in OPERATOR_PATHS)
    leaked = _property_names(expected["paths"][ANALYST_REJECT_PATH]) & OPERATOR_ONLY_PROPERTIES
    assert leaked == set(), f"operator-only properties in reject: {leaked}"


def test_m5_join_paths_are_registered() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert set(expected["paths"]) >= M5_JOIN_PATHS
    review = expected["paths"][
        "/api/analyst/v1/assessment/admiralty-ratings/{rating_id}:review"
    ]["post"]
    assert "201" in review["responses"]


def test_m6_r4_join_paths_are_registered_once() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert set(expected["paths"]) >= M6_R4_JOIN_PATHS
    generation = expected["paths"][
        "/api/analyst/v1/customers/{customer_id}/hypothesis-generations"
    ]
    assert set(generation) == {"post"}
    assert "201" in generation["post"]["responses"]
    assert not any(path.startswith("/api/operator") for path in expected["paths"])


def test_m7_join_paths_are_registered_once() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert set(expected["paths"]) >= M7_JOIN_PATHS
    decisions = expected["paths"][
        "/api/analyst/v1/customers/{customer_id}/feed-proposals/"
        "{proposal_id}/decisions"
    ]
    assert set(decisions) == {"post"}
    assert "201" in decisions["post"]["responses"]
    assert not any(path.startswith("/api/operator") for path in expected["paths"])


def test_m8_join_paths_are_registered_once() -> None:
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert set(expected["paths"]) >= M8_JOIN_PATHS
    for path in M8_JOIN_PATHS:
        if path.endswith("/preview"):
            assert set(expected["paths"][path]) == {"post"}
        else:
            assert set(expected["paths"][path]) == {"get"}
    assert not any(path.startswith("/api/operator") for path in expected["paths"])


def test_v1_import_path_is_registered_once() -> None:
    raw = SNAPSHOT.read_text(encoding="utf-8")
    assert raw.count(f'"{V1_IMPORT_PATH}":') == 1
    expected = json.loads(raw)
    assert V1_IMPORT_PATH in expected["paths"]
    operation = expected["paths"][V1_IMPORT_PATH]
    assert set(operation) == {"post"}
    responses = operation["post"]["responses"]
    assert "201" in responses
    assert "200" in responses
    assert responses["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ReportImportOut"
    }
    assert "created: false" in responses["200"]["description"]
    assert not any(path.startswith("/api/operator") for path in expected["paths"])


def test_v3_fetch_live_path_is_registered_once() -> None:
    raw = SNAPSHOT.read_text(encoding="utf-8")
    assert raw.count(f'"{V3_LIVE_FETCH_PATH}":') == 1
    expected = json.loads(raw)
    assert V3_LIVE_FETCH_PATH in expected["paths"]
    operation = expected["paths"][V3_LIVE_FETCH_PATH]
    assert set(operation) == {"post"}
    responses = operation["post"]["responses"]
    assert "200" in responses
    assert responses["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/LiveFetchOut"
    }
    assert operation["post"]["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/LiveFetchIn"
    }
    assert not any(path.startswith("/api/operator") for path in expected["paths"])


def test_operator_openapi_matches_frozen_snapshot() -> None:
    assert OPERATOR_SNAPSHOT.exists(), (
        "contracts/operator/openapi.json is missing; run "
        "`uv run --directory backend python export_operator_openapi.py`"
    )
    expected = json.loads(OPERATOR_SNAPSHOT.read_text(encoding="utf-8"))
    current = create_operator_app(build_settings(enable_operator_api=True)).openapi()
    assert current == expected


def test_operator_contract_has_only_named_ingestion_operations() -> None:
    current = create_operator_app(build_settings(enable_operator_api=True)).openapi()
    assert set(current["paths"]) == OPERATOR_PATHS
    assert not any(path.startswith("/api/analyst") for path in current["paths"])
    # No free-form tool/execution endpoint can hide behind the operator prefix.
    for path, operations in current["paths"].items():
        assert set(operations) <= {"get", "post"}, f"{path}: unexpected verbs"
        for operation in operations.values():
            request = operation.get("requestBody")
            if request is not None:
                assert "tool" not in json.dumps(request).lower()
