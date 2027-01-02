"""M15-04: the typed Tool Broker, its closed schemas and the pinned chokepoints.

The broker is a pure, deterministic dispatcher: it never executes a query,
opens a socket, or writes to the database. Every invariant the ticket fixes is
checked here -- the human-only/external-execute refusal (403 plus a denial
audit), a static-only ``draft_aql``, a pinned ``chokepoints_v1`` catalog of 17
entries, ``check_telemetry_coverage`` delegating to ``assess_coverage`` with the
pinned inventory and only the caller's tenant, closed argument schemas, an
APPROVED-only skill gate, and a module free of ``subprocess``/``eval``/
``exec``/``socket``.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import uuid
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import ForbiddenError, ValidationError
from app.modules.harness.hypothesis_evaluation import assess_coverage
from app.modules.multiagent import tool_broker, tool_schemas
from app.modules.multiagent.tool_broker import (
    CHOKEPOINT_COUNT,
    CHOKEPOINTS,
    DEFAULT_PINNED_INVENTORY,
    SEED_SKILLS,
    Chokepoint,
    PinnedInventory,
    PinnedSkillRegistry,
    SeedSkill,
    SkillRef,
    ToolBroker,
    assert_seed_skills_reviewed,
    load_chokepoint_catalog,
)
from app.modules.multiagent.tool_schemas import (
    TOOL_ARGUMENT_SCHEMAS,
    ToolCallRequest,
    ToolCallResult,
    assert_closed_tool_schema,
    assert_role_can_call,
    tool_argument_schema,
    validate_tool_arguments,
)
from tests.m8_llm_spy import socket_guard

ORG_A = uuid.UUID("00000000-0000-4000-8000-0000000c0a01")
ORG_B = uuid.UUID("00000000-0000-4000-8000-0000000c0b01")

DIGEST_A = "a" * 64
TEXT = (
    "The actor used T1059.001 and T1071.001, then T1059 and an unknown T9999 "
    "identifier to reach the estate."
)

# --- fixtures ---------------------------------------------------------------


class _RecordingDenial:
    """In-memory ``ToolDenialAuditSink``; stores the payload, never the args."""

    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []

    def append(self, *, customer_id: uuid.UUID, payload: dict[str, Any]) -> None:
        self.payloads.append({"customerId": str(customer_id), **payload})


class _RecordingInventory:
    def __init__(self, inventory: PinnedInventory | None = None) -> None:
        self.customers: list[uuid.UUID] = []
        self._inventory = inventory or DEFAULT_PINNED_INVENTORY

    def load(self, *, customer_id: uuid.UUID) -> PinnedInventory:
        self.customers.append(customer_id)
        return self._inventory


def _request(tool: str, args: dict[str, Any], *, customer: uuid.UUID = ORG_A) -> ToolCallRequest:
    return ToolCallRequest(tool=tool, args=args, customerId=customer)  # type: ignore[arg-type]


def _coverage_args() -> dict[str, Any]:
    return {
        "dataRequired": [
            {"source": "process_creation", "fields": ["CommandLine"], "purpose": "PROCESS"}
        ]
    }


# --- AC1: human-only / external-execute tools are refused with a denial audit


def test_human_only_tool_name_smuggled_in_args_is_denied_403() -> None:
    sink = _RecordingDenial()
    broker = ToolBroker(denial_audit=sink)
    request = _request("extract_ttps", {"text": "x", "nested": {"tool": "approve"}})
    with pytest.raises(ForbiddenError) as error:
        broker.execute(request, role_specialty="cti_analyst")
    assert error.value.status_code == 403
    assert sink.payloads[0]["reasonCode"] == "HUMAN_ONLY_TOOL"
    assert sink.payloads[0]["verdict"] == "DENIED"


def test_external_execute_tool_name_in_args_is_denied_403() -> None:
    sink = _RecordingDenial()
    broker = ToolBroker(denial_audit=sink)
    request = _request("extract_ttps", {"text": "x", "query": "siem.execute_query"})
    with pytest.raises(ForbiddenError) as error:
        broker.execute(request, role_specialty="cti_analyst")
    assert error.value.status_code == 403
    assert sink.payloads[0]["reasonCode"] == "EXTERNAL_EXECUTE_TOOL"


def test_human_only_tool_as_the_requested_tool_is_denied_403() -> None:
    sink = _RecordingDenial()
    broker = ToolBroker(denial_audit=sink)
    request = ToolCallRequest.model_construct(
        tool="approve", args={}, customerId=ORG_A, expectedResultDigest=None
    )
    with pytest.raises(ForbiddenError) as error:
        broker.execute(request, role_specialty="soc_lead")
    assert error.value.status_code == 403
    assert sink.payloads[0]["reasonCode"] == "HUMAN_ONLY_TOOL"


def test_external_execute_tool_as_the_requested_tool_is_denied_403() -> None:
    sink = _RecordingDenial()
    broker = ToolBroker(denial_audit=sink)
    request = ToolCallRequest.model_construct(
        tool="siem.execute_query", args={}, customerId=ORG_A, expectedResultDigest=None
    )
    with pytest.raises(ForbiddenError) as error:
        broker.execute(request, role_specialty="soc_lead")
    assert error.value.status_code == 403
    assert sink.payloads[0]["reasonCode"] == "EXTERNAL_EXECUTE_TOOL"


def test_denial_audit_never_carries_the_raw_arguments() -> None:
    sink = _RecordingDenial()
    broker = ToolBroker(denial_audit=sink)
    request = _request("extract_ttps", {"text": "CANARY-secret", "tool": "approve"})
    with pytest.raises(ForbiddenError):
        broker.execute(request, role_specialty="cti_analyst")
    blob = json.dumps(sink.payloads)
    assert "CANARY-secret" not in blob
    assert set(sink.payloads[0]) == {
        "customerId",
        "verdict",
        "reasonCode",
        "tool",
        "roleSpecialty",
        "argsDigest",
    }


def test_role_specialty_allowlist_refuses_a_tool_outside_the_role() -> None:
    sink = _RecordingDenial()
    broker = ToolBroker(denial_audit=sink)
    request = _request("draft_aql", {"query": "SELECT 1"})
    with pytest.raises(ForbiddenError) as error:
        broker.execute(request, role_specialty="cti_analyst")
    assert error.value.status_code == 403
    assert sink.payloads[0]["reasonCode"] == "TOOL_NOT_ALLOWED_FOR_ROLE"


def test_unknown_role_specialty_is_refused() -> None:
    with pytest.raises(ForbiddenError):
        assert_role_can_call("not_a_role", "extract_ttps")


# --- AC2: draft_aql is a static check only ----------------------------------


def test_draft_aql_passes_a_read_only_select() -> None:
    result = ToolBroker().execute(
        _request("draft_aql", {"query": "SELECT CommandLine FROM events"}),
        role_specialty="detection_engineer",
    )
    assert result.payload["staticCheck"] == "PASS"
    assert result.payload["reasonCodes"] == []
    assert result.payload["queryDigest"] == hashlib.sha256(
        b"SELECT CommandLine FROM events"
    ).hexdigest()


@pytest.mark.parametrize(
    ("query", "reason"),
    [
        ("DELETE FROM events", "WRITE_OPERATION"),
        ("UPDATE events SET x = 1", "WRITE_OPERATION"),
        ("DROP TABLE events", "WRITE_OPERATION"),
        ("SELECT 1; DROP TABLE events", "MULTIPLE_STATEMENTS"),
        ("-- comment\nSELECT 1", "COMMENT_NOT_ALLOWED"),
        ("SELECT (1", "UNBALANCED_PARENTHESES"),
        ("WITH x AS (SELECT 1) SELECT * FROM x", "NOT_SELECT"),
    ],
)
def test_draft_aql_fails_closed_on_non_read_only_queries(query: str, reason: str) -> None:
    result = ToolBroker().execute(
        _request("draft_aql", {"query": query}), role_specialty="detection_engineer"
    )
    assert result.payload["staticCheck"] == "FAIL"
    assert reason in result.payload["reasonCodes"]


def test_draft_aql_returns_only_the_static_check_result() -> None:
    result = ToolBroker().execute(
        _request("draft_aql", {"query": "SELECT 1"}), role_specialty="detection_engineer"
    )
    assert set(result.payload) == {"staticCheck", "reasonCodes", "queryDigest"}
    assert "siem.execute_query" not in inspect.getsource(tool_broker)


# --- AC3: find_chokepoints reads only the pinned catalog ---------------------


def test_chokepoint_catalog_is_pinned_and_has_seventeen_entries() -> None:
    assert CHOKEPOINT_COUNT == 17
    assert CHOKEPOINTS.catalogVersion == "chokepoints-v1"
    assert len(CHOKEPOINTS.chokepoints) == 17
    for entry in CHOKEPOINTS.chokepoints.values():
        assert isinstance(entry, Chokepoint)
        assert entry.objective
        assert entry.variations
        assert entry.invariantPoint


def test_find_chokepoints_returns_the_pinned_catalog() -> None:
    result = ToolBroker().execute(
        _request("find_chokepoints", {}), role_specialty="cti_analyst"
    )
    assert result.payload["catalogVersion"] == "chokepoints-v1"
    assert result.payload["count"] == 17
    assert len(result.payload["chokepoints"]) == 17
    for entry in result.payload["chokepoints"]:
        assert set(entry) == {"id", "objective", "variations", "invariantPoint"}


def test_find_chokepoints_is_deterministic() -> None:
    first = ToolBroker().execute(
        _request("find_chokepoints", {}), role_specialty="cti_analyst"
    )
    second = ToolBroker().execute(
        _request("find_chokepoints", {}), role_specialty="cti_analyst"
    )
    assert first.payload == second.payload
    assert first.resultDigest == second.resultDigest


def test_load_chokepoint_catalog_rejects_a_tampered_document(tmp_path: Any) -> None:
    path = tmp_path / "bad.json"
    path.write_text(
        json.dumps({"catalogVersion": "chokepoints-v1", "source": "x", "chokepoints": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError):
        load_chokepoint_catalog(path)


# --- AC4: check_telemetry_coverage uses the pinned inventory and one tenant --


def test_check_telemetry_coverage_matches_assess_coverage() -> None:
    provider = _RecordingInventory()
    broker = ToolBroker(inventory_provider=provider)
    result = broker.execute(
        _request("check_telemetry_coverage", _coverage_args()),
        role_specialty="threat_hunter",
    )
    expected = assess_coverage(
        [{"source": "process_creation", "fields": ["CommandLine"], "purpose": "PROCESS"}],
        DEFAULT_PINNED_INVENTORY.content,
        inventory_revision_id=DEFAULT_PINNED_INVENTORY.revisionId,
        inventory_digest=DEFAULT_PINNED_INVENTORY.digest,
    )
    assert result.payload == expected.model_dump(mode="json")
    assert result.payload["status"] == "READY"
    assert result.payload["inventoryRevisionId"] == str(
        DEFAULT_PINNED_INVENTORY.revisionId
    )


def test_check_telemetry_coverage_reads_only_the_calling_tenant() -> None:
    provider = _RecordingInventory()
    broker = ToolBroker(inventory_provider=provider)
    broker.execute(
        _request("check_telemetry_coverage", _coverage_args(), customer=ORG_A),
        role_specialty="threat_hunter",
    )
    broker.execute(
        _request("check_telemetry_coverage", _coverage_args(), customer=ORG_B),
        role_specialty="threat_hunter",
    )
    assert provider.customers == [ORG_A, ORG_B]
    assert ORG_B not in [c for c in provider.customers if c != ORG_B]


def test_check_telemetry_coverage_reports_a_blocked_requirement() -> None:
    result = ToolBroker().execute(
        _request(
            "check_telemetry_coverage",
            {"dataRequired": [{"source": "dns_query", "fields": [], "purpose": "DNS"}]},
        ),
        role_specialty="threat_hunter",
    )
    assert result.payload["status"] == "BLOCKED"
    assert "MISSING_SOURCE" in result.payload["gapCodes"]


# --- AC5: closed schemas, unknown tools and the APPROVED-only skill gate -----


def test_every_tool_has_a_closed_argument_schema() -> None:
    assert set(TOOL_ARGUMENT_SCHEMAS) == set(tool_schemas.TOOL_NAMES)
    for name in tool_schemas.TOOL_NAMES:
        schema = tool_argument_schema(name)
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert_closed_tool_schema(schema)


def test_a_schema_that_is_not_closed_is_refused() -> None:
    with pytest.raises(ValidationError):
        assert_closed_tool_schema({"type": "object", "additionalProperties": True})
    with pytest.raises(ValidationError):
        assert_closed_tool_schema({"type": "object"})
    with pytest.raises(ValidationError):
        assert_closed_tool_schema(
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"nested": {"type": "object"}},
            }
        )


def test_unknown_tool_has_no_schema_and_cannot_be_called() -> None:
    with pytest.raises(ValidationError):
        tool_argument_schema("not_a_tool")
    with pytest.raises(ValidationError):
        validate_tool_arguments("not_a_tool", {})
    request = ToolCallRequest.model_construct(
        tool="not_a_tool", args={}, customerId=ORG_A, expectedResultDigest=None
    )
    with pytest.raises(ValidationError):
        ToolBroker().execute(request, role_specialty="soc_lead")


def test_extra_argument_is_refused_against_the_closed_schema() -> None:
    with pytest.raises(ValidationError):
        validate_tool_arguments("extract_ttps", {"text": "x", "extra": "y"})
    with pytest.raises(ValidationError):
        ToolBroker().execute(
            _request("extract_ttps", {"text": "x", "extra": "y"}),
            role_specialty="cti_analyst",
        )


def test_map_to_attck_refuses_an_unbounded_technique_id() -> None:
    # A single oversized element must fail closed at the broker boundary: the
    # tuple bound alone would let it through and echo it into the result digest.
    oversized = "T" + "1" * 1_000_000
    with pytest.raises(ValidationError):
        validate_tool_arguments("map_to_attck", {"techniqueIds": [oversized]})
    with pytest.raises(ValidationError):
        ToolBroker().execute(
            _request("map_to_attck", {"techniqueIds": [oversized]}),
            role_specialty="cti_analyst",
        )


def test_seed_skills_are_six_and_all_approved_by_the_reviewer() -> None:
    assert len(SEED_SKILLS) == 6
    for skill in SEED_SKILLS:
        assert isinstance(skill, SeedSkill)
        assert skill.reviewState == "APPROVED"
        assert skill.approvedBy == "REVIEWER"
        assert skill.content
    assert_seed_skills_reviewed()


def test_a_pending_skill_is_refused() -> None:
    pending = SeedSkill(
        skillId=uuid.uuid4(),
        version=1,
        name="pending-skill",
        content="not yet reviewed",
        reviewState="PENDING",
        approvedBy=None,
    )
    registry = PinnedSkillRegistry((pending,))
    broker = ToolBroker(skill_registry=registry)
    with pytest.raises(ForbiddenError):
        broker.execute(
            _request("extract_ttps", {"text": "T1059"}),
            role_specialty="cti_analyst",
            skills=(SkillRef(skillId=pending.skillId, version=1),),
        )


def test_an_approved_skill_reference_is_accepted() -> None:
    skill = SEED_SKILLS[0]
    broker = ToolBroker()
    result = broker.execute(
        _request("extract_ttps", {"text": "T1059"}),
        role_specialty="cti_analyst",
        skills=(SkillRef(skillId=skill.skillId, version=skill.version),),
    )
    assert result.tool == "extract_ttps"


def test_an_unknown_skill_reference_is_refused() -> None:
    broker = ToolBroker()
    with pytest.raises(ValidationError):
        broker.execute(
            _request("extract_ttps", {"text": "T1059"}),
            role_specialty="cti_analyst",
            skills=(SkillRef(skillId=uuid.uuid4(), version=1),),
        )


def test_seed_skills_review_check_refuses_a_pending_seed() -> None:
    with pytest.raises(ValidationError):
        assert_seed_skills_reviewed(
            (
                SeedSkill(
                    skillId=uuid.uuid4(),
                    version=1,
                    name="x",
                    content="y",
                    reviewState="PENDING",
                    approvedBy=None,
                ),
            )
        )


# --- AC6: no subprocess/eval/exec/socket, and the module is pure -------------


def test_tool_broker_has_no_execution_or_network_primitives() -> None:
    source = inspect.getsource(tool_broker)
    for forbidden in (
        "subprocess",
        "eval(",
        "exec(",
        "socket",
        "os.system",
        "importlib",
        "sqlalchemy",
        "requests",
        "httpx",
    ):
        assert forbidden not in source


def test_broker_execution_opens_no_socket() -> None:
    with socket_guard():
        result = ToolBroker().execute(
            _request("extract_ttps", {"text": TEXT}), role_specialty="cti_analyst"
        )
        ToolBroker().execute(
            _request("map_to_attck", {"techniqueIds": ["T1059.001"]}),
            role_specialty="cti_analyst",
        )
        ToolBroker().execute(
            _request("find_chokepoints", {}), role_specialty="cti_analyst"
        )
        ToolBroker().execute(
            _request("check_telemetry_coverage", _coverage_args()),
            role_specialty="threat_hunter",
        )
    assert result.tool == "extract_ttps"


# --- the typed request/result contracts --------------------------------------


def test_tool_call_request_is_closed() -> None:
    with pytest.raises(PydanticValidationError):
        ToolCallRequest.model_validate(
            {"tool": "extract_ttps", "args": {}, "customerId": str(ORG_A), "extra": 1}
        )
    with pytest.raises(PydanticValidationError):
        ToolCallRequest.model_validate(
            {"tool": "not_a_tool", "args": {}, "customerId": str(ORG_A)}
        )


def test_tool_call_result_is_closed_and_frozen() -> None:
    result = ToolBroker().execute(
        _request("find_chokepoints", {}), role_specialty="cti_analyst"
    )
    assert isinstance(result, ToolCallResult)
    assert len(result.argsDigest) == 64
    assert len(result.resultDigest) == 64
    with pytest.raises(PydanticValidationError):
        result.tool = "extract_ttps"  # type: ignore[misc]
    with pytest.raises(PydanticValidationError):
        ToolCallResult.model_validate(
            {
                "tool": "find_chokepoints",
                "argsDigest": DIGEST_A,
                "resultDigest": DIGEST_A,
                "payload": {},
                "extra": 1,
            }
        )


def test_args_digest_is_stable_and_canonical() -> None:
    first_args = {
        "dataRequired": [
            {"source": "process_creation", "fields": ["CommandLine"], "purpose": "PROCESS"}
        ]
    }
    second_args = {
        "dataRequired": [
            {"purpose": "PROCESS", "fields": ["CommandLine"], "source": "process_creation"}
        ]
    }
    first = ToolBroker().execute(
        _request("check_telemetry_coverage", first_args), role_specialty="threat_hunter"
    )
    second = ToolBroker().execute(
        _request("check_telemetry_coverage", second_args), role_specialty="threat_hunter"
    )
    assert first.argsDigest == second.argsDigest
    assert first.resultDigest == second.resultDigest


def test_a_mismatched_expected_result_digest_is_refused() -> None:
    broker = ToolBroker()
    good = broker.execute(
        _request("find_chokepoints", {}), role_specialty="cti_analyst"
    )
    request = ToolCallRequest(
        tool="find_chokepoints", args={}, customerId=ORG_A, expectedResultDigest=DIGEST_A
    )
    with pytest.raises(ValidationError):
        broker.execute(request, role_specialty="cti_analyst")
    matching = ToolCallRequest(
        tool="find_chokepoints",
        args={},
        customerId=ORG_A,
        expectedResultDigest=good.resultDigest,
    )
    assert broker.execute(matching, role_specialty="cti_analyst").resultDigest == (
        good.resultDigest
    )


# --- extract_ttps / map_to_attck determinism ---------------------------------


def test_extract_ttps_returns_sorted_unique_identifiers() -> None:
    result = ToolBroker().execute(
        _request("extract_ttps", {"text": TEXT}), role_specialty="cti_analyst"
    )
    assert result.payload["techniqueIds"] == ["T1059", "T1059.001", "T1071.001", "T9999"]


def test_map_to_attck_resolves_known_and_flags_unknown() -> None:
    result = ToolBroker().execute(
        _request("map_to_attck", {"techniqueIds": ["T1059.001", "T9999"]}),
        role_specialty="cti_analyst",
    )
    assert result.payload["catalogVersion"] == "attack-enterprise-20.2"
    by_id = {row["techniqueId"]: row for row in result.payload["mappings"]}
    assert by_id["T1059.001"]["known"] is True
    assert by_id["T1059.001"]["name"]
    assert by_id["T9999"]["known"] is False
