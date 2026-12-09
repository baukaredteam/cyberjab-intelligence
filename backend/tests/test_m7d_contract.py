"""M7-D join contract: the three M7 routers enter the analyst snapshot additively.

The join is the only place where the feed, onboarding and agent surfaces meet the
frozen analyst contract. This test guards four things at once: every M7 path is
registered exactly once with its human-gate verb, the change is additive for the
pre-M7 DTOs (no rename, no removal), no operator surface leaks in, and every M7
DTO keeps ``extra="forbid"``.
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

FEED = "/api/analyst/v1/customers/{customer_id}"
AGENTS = "/api/analyst/v1/customers/{customer_id}/agents"

# path -> {verb: expected status code}
M7_OPERATIONS: dict[str, dict[str, str]] = {
    f"{FEED}/feed-sources": {"post": "201", "get": "200"},
    f"{FEED}/feed-sources/{{source_id}}/status": {"post": "200"},
    f"{FEED}/feed-sources/{{source_id}}/fetch": {"post": "200"},
    f"{FEED}/feed-items": {"get": "200"},
    f"{FEED}/feed-proposals": {"post": "201"},
    f"{FEED}/feed-proposals/{{proposal_id}}/decisions": {"post": "201"},
    f"{FEED}/feed-ratings": {"get": "200"},
    f"{FEED}/onboarding/threads": {"post": "201", "get": "200"},
    f"{FEED}/onboarding/threads/{{thread_id}}/messages": {"post": "201", "get": "200"},
    f"{FEED}/onboarding/threads/{{thread_id}}/messages/{{message_id}}/uploads": {
        "post": "201"
    },
    f"{FEED}/onboarding/threads/{{thread_id}}/uploads/{{upload_id}}/suggestions": {
        "post": "201"
    },
    f"{FEED}/onboarding/suggestions/{{suggestion_id}}": {"get": "200"},
    f"{FEED}/onboarding/suggestions/{{suggestion_id}}/preview": {"get": "200"},
    f"{FEED}/onboarding/suggestions/{{suggestion_id}}/decisions": {"post": "200"},
    f"{AGENTS}/definitions": {"post": "201", "get": "200"},
    f"{AGENTS}/definitions/{{definition_id}}": {"get": "200"},
    f"{AGENTS}/definitions/{{definition_id}}/versions": {"post": "201"},
    f"{AGENTS}/definitions/{{definition_id}}/decisions": {"post": "200"},
    f"{AGENTS}/skills": {"post": "201", "get": "200"},
    f"{AGENTS}/skills/{{skill_id}}": {"get": "200"},
    f"{AGENTS}/skills/{{skill_id}}/versions": {"post": "201"},
    f"{AGENTS}/workers": {"post": "201", "get": "200"},
    f"{AGENTS}/workers/{{worker_id}}": {"get": "200"},
    f"{AGENTS}/workers/{{worker_id}}/test-run": {"post": "200"},
    f"{AGENTS}/runs": {"post": "201", "get": "200"},
    f"{AGENTS}/runs/{{run_id}}": {"get": "200"},
}

M7_SCHEMAS = {
    "FeedItemOut",
    "FeedSyncOut",
    "McpSourceConfigIn",
    "McpSourceConfigOut",
    "McpSourceStatusIn",
    "AdmiraltyProposalIn",
    "AdmiraltyProposalOut",
    "AdmiraltyRatingOut",
    "RatingDecisionRequest",
    "ThreadCreateIn",
    "ThreadOut",
    "ChatMessageIn",
    "MessageOut",
    "UploadIn",
    "UploadedFileOut",
    "SuggestionRequest",
    "FieldSuggestionOut",
    "SuggestedField",
    "SuggestionPreviewOut",
    "PreviewEntry",
    "RevisionProposalRequest",
    "OnboardingDecisionOut",
    "AgentDefinitionIn",
    "AgentDefinitionOut",
    "DefinitionDecisionRequest",
    "SkillIn",
    "SkillOut",
    "SkillRef",
    "WorkerIn",
    "WorkerOut",
    "BudgetLimits",
    "RunRequest",
    "AgentRunOut",
    "ToolCallRecord",
}

# Schemas that existed before M7. Their names and refs must not move: the join is
# additive, so a second `RatingOut` would silently rename both models.
PRE_M7_SCHEMAS = {"RatingOut", "ClaimDetail", "AssessmentReviewOut", "HypothesisDraftOut"}

OPERATOR_ONLY_PROPERTIES = {
    "dedupe_key",
    "adapter_key",
    "invoke_count",
    "budget",
    "usage",
    "spend",
    "raw_error",
}


def _contract() -> dict[str, Any]:
    assert SNAPSHOT.exists(), (
        "contracts/analyst/openapi.json is missing; run "
        "`uv run --directory backend python export_openapi.py`"
    )
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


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


def test_snapshot_matches_the_running_app() -> None:
    assert create_app(build_settings()).openapi() == _contract()


def test_every_m7_operation_is_registered_with_its_human_gate_verb() -> None:
    contract = _contract()
    for path, operations in M7_OPERATIONS.items():
        assert path in contract["paths"], f"missing M7 path {path}"
        registered = contract["paths"][path]
        assert set(registered) == set(operations), f"{path}: unexpected verbs"
        for verb, status in operations.items():
            assert status in registered[verb]["responses"], f"{path} {verb}: no {status}"


def test_m7_paths_are_registered_exactly_once() -> None:
    paths = list(_contract()["paths"])
    assert len(paths) == len(set(paths))
    assert len([path for path in paths if "/feed-" in path]) == 7
    assert len([path for path in paths if "/onboarding/" in path]) == 7
    assert len([path for path in paths if "/agents/" in path]) == 12


def test_the_join_is_additive_for_pre_m7_schemas() -> None:
    schemas = _contract()["components"]["schemas"]
    for name in PRE_M7_SCHEMAS:
        assert name in schemas, f"pre-M7 schema {name} disappeared from the join"
    ratings = schemas["ClaimDetail"]["properties"]["ratings"]["items"]["$ref"]
    assert ratings == "#/components/schemas/RatingOut", (
        "ClaimDetail.ratings must keep pointing at the pre-M7 RatingOut"
    )


def test_m7_dtos_are_present_and_forbid_extra_fields() -> None:
    schemas = _contract()["components"]["schemas"]
    missing = M7_SCHEMAS - set(schemas)
    assert missing == set(), f"missing M7 DTOs: {sorted(missing)}"
    for name in M7_SCHEMAS:
        assert schemas[name].get("additionalProperties") is False, (
            f"{name} must keep extra=\"forbid\""
        )


def test_no_operator_surface_enters_the_m7_routes() -> None:
    contract = _contract()
    assert not any(path.startswith("/api/operator") for path in contract["paths"])
    m7_nodes = {path: contract["paths"][path] for path in M7_OPERATIONS}
    leaked = _property_names(m7_nodes) & OPERATOR_ONLY_PROPERTIES
    assert leaked == set(), f"operator-only properties leaked into M7: {leaked}"
    text = json.dumps(m7_nodes).lower()
    assert "stix" not in text
    assert "taxii" not in text


def test_m7_never_adds_a_mutating_verb_outside_the_human_gate() -> None:
    contract = _contract()
    for path in M7_OPERATIONS:
        for verb in contract["paths"][path]:
            assert verb in {"get", "post"}, f"{path}: unexpected verb {verb}"
    decisions = contract["paths"][f"{FEED}/feed-proposals/{{proposal_id}}/decisions"][
        "post"
    ]
    schema = decisions["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    assert schema.endswith("RatingDecisionRequest")


def test_the_operator_contract_is_untouched_by_the_join() -> None:
    assert OPERATOR_SNAPSHOT.exists()
    expected = json.loads(OPERATOR_SNAPSHOT.read_text(encoding="utf-8"))
    current = create_operator_app(build_settings(enable_operator_api=True)).openapi()
    assert current == expected
    assert not any(path.startswith("/api/analyst") for path in current["paths"])
