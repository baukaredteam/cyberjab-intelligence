"""Deterministic Sigma->AQL transpiler and inventory static-check.

No database, socket, QRadar call or query execution; the cloud path stays on
the four-field ``CloudHypothesisRequest`` with an in-memory LLM spy.
"""

from __future__ import annotations

import ast
import hashlib
import json
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.integrations.mcp_source.config import KNOWN_SIGMA_TO_QRADAR_MAPPINGS
from app.integrations.model_port.cloud_model_adapter import (
    CLOUD_REQUEST_KEYS,
    CloudModelAdapter,
    InMemoryAuditSink,
    assert_outbound_safe,
)
from app.integrations.model_port.cloud_model_config import CloudModelProviderConfig
from app.modules.hunting.aql_static_check import (
    AqlStaticCheckResult,
    ClosedField,
    ClosedFieldSchema,
    closed_schema,
    static_check_aql,
)
from app.modules.hunting.contracts import HuntAqlDraft, HuntFieldMapping
from app.modules.hunting.hunt_card_generator import (
    CardRefused,
    HuntReportRevision,
    build_transpiled_aql_draft,
    generate_hunt_card,
)
from app.modules.hunting.log_onboarding import HuntFieldOut, HuntLogStructureOut
from app.modules.hunting.relevance_gate import RelevanceGateOut
from app.modules.hunting.sigma_aql import (
    MappingContext,
    MappingRefused,
    UnsupportedSigmaConstruct,
    aql_draft_digest,
    build_mapping_request,
    parse_sigma_rule,
    transpile_sigma_to_aql,
    transpile_splunk_to_aql,
)
from app.modules.intel.report_link import ReportQueryAttachment
from tests.m8_llm_spy import LLMSpy, detect_forbidden, socket_guard

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "hunt" / "sigma_samples.json"
HUNTING_DIR = Path(__file__).resolve().parents[1] / "app" / "modules" / "hunting"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-0000000f0a01")
UPLOAD_ID = uuid.UUID("00000000-0000-4000-8000-0000000f1a01")
THREAD_ID = uuid.UUID("00000000-0000-4000-8000-0000000f2a01")
TECHNIQUE = "T1059.001"


def _structure(
    names: tuple[str, ...] = ("CommandLine", "Image", "ParentImage", "Username"),
    *,
    types: dict[str, str] | None = None,
    log_source_type: str = "windows_sysmon",
) -> HuntLogStructureOut:
    kind = types or {}
    return HuntLogStructureOut(
        uploadId=UPLOAD_ID,
        threadId=THREAD_ID,
        customerId=CUSTOMER_A,
        logSourceType=log_source_type,
        sourceCategory="windows-sysmon",
        product="windows_sysmon",
        detectedFormat="json",
        eventNames=["event-1"],
        fields=[
            HuntFieldOut(name=name, type=kind.get(name, "keyword"))  # type: ignore[arg-type]
            for name in names
        ],
        sourceDigest="a" * 64,
        redactionConfirmed=True,
    )


def _schema(names: tuple[str, ...] = ("CommandLine", "Image", "ParentImage")) -> ClosedFieldSchema:
    return closed_schema(_structure(names))


def _context(
    *,
    alias: str = "Client A",
    sources: tuple[str, ...] = ("windows_sysmon",),
    technique: str = TECHNIQUE,
) -> MappingContext:
    return MappingContext(
        customer_id=CUSTOMER_A,
        organization_alias=alias,
        log_source_types=sources,
        technique_id=technique,
    )


def _config() -> CloudModelProviderConfig:
    return CloudModelProviderConfig(
        alias="openai",
        modelRef="neutral-cloud-hypothesis",
        apiKeyRef="vault://synthetic/m10-05/provider-key",
        endpointRef="https://provider.invalid/v1/hypothesis",
        allowedHosts=("provider.invalid",),
        enabled=True,
        egressEnabled=True,
        maxAttempts=1,
        timeoutMs=5000,
        ratePerMinute=10,
        maxConcurrency=1,
    )


def _cloud_model(spy: LLMSpy) -> CloudModelAdapter:
    return CloudModelAdapter(
        config=_config(),
        transport=spy,
        secret_resolver=spy,
        audit_sink=InMemoryAuditSink(),
        api_key_ref="vault://synthetic/m10-05/analyst-key",
        env={},
        sleeper=lambda seconds: None,
    )


def _spy(text: str) -> LLMSpy:
    return LLMSpy(
        response={
            "text": text,
            "usage": {"prompt_tokens": 10, "completion_tokens": 6},
        }
    )


SIGMA_POWERSHELL = (
    "title: PowerShell process creation\n"
    "logsource:\n"
    "  product: windows\n"
    "detection:\n"
    "  selection:\n"
    "    CommandLine|contains: powershell\n"
    "    Image|endswith: svchost\n"
    "  filter:\n"
    "    User: SYSTEM\n"
    "  condition: selection and not filter\n"
)


def test_fixture_samples_are_structure_only() -> None:
    raw = FIXTURES.read_text(encoding="utf-8")
    payload: dict[str, Any] = json.loads(raw)
    samples: list[dict[str, Any]] = payload["samples"]
    assert len(samples) >= 4
    for sample in samples:
        assert sample["format"] in {"sigma", "splunk"}
        assert sample["rule"].strip()
        assert sample["inventory"]
        for field in sample["inventory"]:
            assert set(field) == {"name", "type"}
    assert detect_forbidden(raw) == {}


def test_fixture_samples_transpile_to_passing_reproducible_drafts() -> None:
    payload: dict[str, Any] = json.loads(FIXTURES.read_text(encoding="utf-8"))
    for sample in payload["samples"]:
        structure = _structure(
            tuple(field["name"] for field in sample["inventory"]),
            types={field["name"]: field["type"] for field in sample["inventory"]},
        )
        with socket_guard():
            if sample["format"] == "sigma":
                draft = transpile_sigma_to_aql(sample["rule"], structure=structure)
            else:
                draft = transpile_splunk_to_aql(sample["rule"], structure=structure)
            again = (
                transpile_sigma_to_aql(sample["rule"], structure=structure)
                if sample["format"] == "sigma"
                else transpile_splunk_to_aql(sample["rule"], structure=structure)
            )
        assert draft.staticCheck == "PASS", (sample["id"], draft.note)
        assert aql_draft_digest(draft) == aql_draft_digest(again)


def test_static_check_passes_only_when_all_query_fields_are_in_inventory() -> None:
    schema = _schema(("CommandLine", "Image"))
    ok = static_check_aql(
        "SELECT * FROM events WHERE CommandLine LIKE '%powershell%' AND Image = 'svchost'",
        schema,
    )
    assert isinstance(ok, AqlStaticCheckResult)
    assert ok.status == "PASS"
    assert ok.fields == ("CommandLine", "Image")
    assert ok.unknownFields == ()
    assert ok.errors == ()

    missing = static_check_aql(
        "SELECT * FROM events WHERE CommandLine LIKE '%powershell%' AND ParentImage = 'x'",
        schema,
    )
    assert missing.status == "FAIL"
    assert "ParentImage" in missing.unknownFields
    assert missing.unknownFields == ("ParentImage",)
    assert missing.errors

    wrong_case = static_check_aql(
        "SELECT * FROM events WHERE commandline = 'x'", schema
    )
    assert wrong_case.status == "FAIL"
    assert wrong_case.unknownFields == ("commandline",)


@pytest.mark.parametrize(
    "query",
    [
        "",
        "SELECT * FROM events",
        "SELECT password FROM events WHERE CommandLine = 'x'",
        "SELECT * FROM flows WHERE CommandLine = 'x'",
        "SELECT * FROM events WHERE CommandLine = 'x'; DROP TABLE events",
        "SELECT * FROM events WHERE CommandLine = 'x' -- comment",
        "SELECT * FROM events WHERE CommandLine = 'x' /* comment */",
        "SELECT * FROM events WHERE (CommandLine = 'x'",
        "SELECT * FROM events WHERE CommandLine = 'x' OR 1 = 1",
        "SELECT * FROM events WHERE lower(CommandLine) = 'x'",
        "SELECT * FROM events WHERE CommandLine = (SELECT * FROM events)",
        "SELECT * FROM events WHERE CommandLine = ",
    ],
)
def test_static_check_rejects_dml_multistatement_comments_and_bad_syntax(
    query: str,
) -> None:
    result = static_check_aql(query, _schema())
    assert result.status == "FAIL"
    assert result.errors


def test_static_check_accepts_in_like_parentheses_and_quoted_literals() -> None:
    schema = _schema(("CommandLine", "Image", "EventID"))
    query = (
        "SELECT * FROM events WHERE (Image IN ('a', 'b') OR CommandLine LIKE '%x%') "
        "AND EventID = '4688' AND CommandLine = 'it''s FROM events WHERE Fake = 1'"
    )
    result = static_check_aql(query, schema)
    assert result.status == "PASS"
    assert result.fields == ("Image", "CommandLine", "EventID")
    assert result.unknownFields == ()


def test_static_check_rejects_unknown_field_and_reports_it_in_mixed_query() -> None:
    result = static_check_aql(
        "SELECT * FROM events WHERE CommandLine = 'x' AND Mystery = 'y'",
        _schema(("CommandLine",)),
    )
    assert result.status == "FAIL"
    assert result.unknownFields == ("Mystery",)


def test_closed_schema_is_frozen_and_rejects_bad_or_duplicate_names() -> None:
    schema = _schema()
    with pytest.raises(ValidationError):
        ClosedField(name="bad name", type="keyword")
    with pytest.raises(ValidationError):
        ClosedFieldSchema(
            fields=(
                ClosedField(name="Image", type="keyword"),
                ClosedField(name="image", type="keyword"),
            )
        )
    with pytest.raises(ValidationError):
        ClosedFieldSchema(fields=())
    with pytest.raises(ValidationError):
        schema.fields = ()  # type: ignore[misc]


def test_known_sigma_fields_transpile_deterministically_to_aql() -> None:
    with socket_guard():
        draft = transpile_sigma_to_aql(SIGMA_POWERSHELL, structure=_structure())
    assert isinstance(draft, HuntAqlDraft)
    assert set(draft.model_dump(mode="json")) == {"query", "mapping", "staticCheck", "note"}
    assert draft.staticCheck == "PASS"
    assert draft.query.startswith("SELECT * FROM events WHERE ")
    assert "(CommandLine LIKE '%powershell%' AND Image LIKE '%svchost')" in draft.query
    assert "NOT Username = 'SYSTEM'" in draft.query
    rows = {(row.sigmaField, row.qradarField, row.source) for row in draft.mapping}
    assert rows == {
        ("CommandLine", "CommandLine", "DETERMINISTIC"),
        ("Image", "Image", "DETERMINISTIC"),
        ("User", "Username", "DETERMINISTIC"),
    }
    assert "CommandLine -> CommandLine" in draft.note
    assert "User -> Username" in draft.note
    assert "DETERMINISTIC" in draft.note
    assert "Static check: PASS" in draft.note


def test_known_alias_mapping_explains_sigma_to_qradar_fields() -> None:
    sigma = (
        "title: Encoded command\n"
        "detection:\n"
        "  selection:\n"
        "    EventCode: 4688\n"
        "    CommandLine|contains:\n"
        "      - frombase64string\n"
        "      - encodedcommand\n"
        "  condition: selection\n"
    )
    structure = _structure(("CommandLine", "EventID"), types={"EventID": "int"})
    with socket_guard():
        draft = transpile_sigma_to_aql(sigma, structure=structure)
    assert draft.staticCheck == "PASS"
    assert {r.sigmaField: (r.qradarField, r.source) for r in draft.mapping} == {
        "EventCode": ("EventID", "DETERMINISTIC"),
        "CommandLine": ("CommandLine", "DETERMINISTIC"),
    }
    assert "EventCode -> EventID" in draft.note
    assert "EventID = '4688'" in draft.query
    assert (
        "CommandLine LIKE '%encodedcommand%' OR CommandLine LIKE '%frombase64string%'"
        in draft.query
    )
    assert "known Sigma-to-QRadar mapping" in draft.note


def test_known_mapping_missing_from_inventory_fails_static_check() -> None:
    sigma = (
        "title: Logon\n"
        "detection:\n"
        "  selection:\n"
        "    User: SYSTEM\n"
        "  condition: selection\n"
    )
    with socket_guard():
        draft = transpile_sigma_to_aql(sigma, structure=_structure(("CommandLine",)))
    assert draft.staticCheck == "FAIL"
    assert draft.mapping == [
        HuntFieldMapping(sigmaField="User", qradarField="Username", source="DETERMINISTIC")
    ]
    assert "Username" in draft.note
    assert "Static check: FAIL" in draft.note


def test_field_absent_from_inventory_never_passes() -> None:
    sigma = (
        "title: Unknown telemetry\n"
        "detection:\n"
        "  selection:\n"
        "    MysteryField: value\n"
        "  condition: selection\n"
    )
    with socket_guard():
        draft = transpile_sigma_to_aql(sigma, structure=_structure(("CommandLine",)))
    assert draft.staticCheck == "FAIL"
    assert draft.mapping == [
        HuntFieldMapping(
            sigmaField="MysteryField", qradarField="MysteryField", source="DETERMINISTIC"
        )
    ]
    assert "deterministic fallback" in draft.note
    assert "Static check: FAIL" in draft.note


def test_exact_inventory_field_is_deterministic_fallback_without_llm() -> None:
    spy = _spy("ProcessName")
    sigma = (
        "title: Custom telemetry\n"
        "detection:\n"
        "  selection:\n"
        "    CustomTelemetry: value\n"
        "  condition: selection\n"
    )
    structure = _structure(("CustomTelemetry",))
    with socket_guard():
        draft = transpile_sigma_to_aql(
            sigma, structure=structure, context=_context(), model=_cloud_model(spy)
        )
    assert draft.staticCheck == "PASS"
    assert draft.mapping == [
        HuntFieldMapping(
            sigmaField="CustomTelemetry", qradarField="CustomTelemetry", source="DETERMINISTIC"
        )
    ]
    assert spy.attempts == 0
    assert "exact inventory field" in draft.note


def test_known_mappings_never_call_llm_even_when_model_is_injected() -> None:
    spy = _spy("ProcessName")
    with socket_guard():
        draft = transpile_sigma_to_aql(
            SIGMA_POWERSHELL,
            structure=_structure(),
            context=_context(),
            model=_cloud_model(spy),
        )
    assert draft.staticCheck == "PASS"
    assert spy.attempts == 0
    assert all(row.source == "DETERMINISTIC" for row in draft.mapping)


def test_mapping_values_sorted_and_digest_reproducible() -> None:
    first = (
        "title: Order A\n"
        "detection:\n"
        "  selection:\n"
        "    CommandLine|contains:\n"
        "      - zeta\n"
        "      - alpha\n"
        "    Image: svchost\n"
        "  condition: selection\n"
    )
    second = (
        "title: Order B\n"
        "detection:\n"
        "  selection:\n"
        "    Image: svchost\n"
        "    CommandLine|contains:\n"
        "      - alpha\n"
        "      - zeta\n"
        "  condition: selection\n"
    )
    with socket_guard():
        a = transpile_sigma_to_aql(first, structure=_structure())
        b = transpile_sigma_to_aql(second, structure=_structure())
    assert a == b
    digest_a = aql_draft_digest(a)
    digest_b = aql_draft_digest(b)
    assert digest_a == digest_b
    assert len(digest_a) == 64
    assert all(c in "0123456789abcdef" for c in digest_a)
    assert a.query.index("alpha") < a.query.index("zeta")
    assert [r.sigmaField for r in a.mapping] == ["CommandLine", "Image"]


def test_sigma_condition_precedence_not_and_one_of() -> None:
    sigma = (
        "title: Conditions\n"
        "detection:\n"
        "  selection_a:\n"
        "    Image: cmd\n"
        "  selection_b:\n"
        "    Image: svchost\n"
        "  filter:\n"
        "    User: SYSTEM\n"
        "  condition: (selection_a or selection_b) and not filter\n"
    )
    structure = _structure(("Image", "Username"))
    with socket_guard():
        draft = transpile_sigma_to_aql(sigma, structure=structure)
    assert draft.staticCheck == "PASS"
    assert "(Image = 'cmd' OR Image = 'svchost')" in draft.query
    assert "NOT Username = 'SYSTEM'" in draft.query

    one_of = (
        "title: One of\n"
        "detection:\n"
        "  selection_a:\n"
        "    Image: cmd\n"
        "  selection_b:\n"
        "    Image: svchost\n"
        "  condition: 1 of selection*\n"
    )
    with socket_guard():
        draft = transpile_sigma_to_aql(one_of, structure=structure)
    assert draft.staticCheck == "PASS"
    assert "Image = 'cmd' OR Image = 'svchost'" in draft.query


def test_supported_modifiers_produce_like_and_all_semantics() -> None:
    sigma = (
        "title: Modifiers\n"
        "detection:\n"
        "  selection:\n"
        "    CommandLine|startswith: powershell\n"
        "    Image|endswith: svchost\n"
        "    ParentImage|contains|all:\n"
        "      - cmd\n"
        "      - system32\n"
        "  condition: selection\n"
    )
    with socket_guard():
        draft = transpile_sigma_to_aql(sigma, structure=_structure())
    assert draft.staticCheck == "PASS"
    assert "CommandLine LIKE 'powershell%'" in draft.query
    assert "Image LIKE '%svchost'" in draft.query
    assert "(ParentImage LIKE '%cmd%' AND ParentImage LIKE '%system32%')" in draft.query


@pytest.mark.parametrize(
    "sigma",
    [
        "not: [valid, mapping]",
        "title: No detection\nlogsource:\n  product: windows\n",
        "title: Unsupported modifier\n"
        "detection:\n  selection:\n    CommandLine|re: '.*'\n  condition: selection\n",
        "title: Unsupported keywords\n"
        "detection:\n  keywords:\n    - powershell\n  condition: keywords\n",
        "title: Unsupported aggregation\n"
        "detection:\n  selection:\n    Image: cmd\n  condition: selection | count() > 5\n",
        "title: Unsupported modifier combo\n"
        "detection:\n  selection:\n    CommandLine|contains|startswith: cmd\n"
        "  condition: selection\n",
        "title: Timeframe\n"
        "detection:\n  selection:\n    Image: cmd\n  timeframe: 5m\n  condition: selection\n",
    ],
)
def test_unsupported_sigma_construct_returns_fail_draft_without_guessing(
    sigma: str,
) -> None:
    with socket_guard():
        draft = transpile_sigma_to_aql(sigma, structure=_structure())
    assert draft.staticCheck == "FAIL"
    assert "Unsupported" in draft.note or "unsupported" in draft.note
    assert draft.query == "SELECT * FROM events"


def test_parse_error_is_bounded_and_does_not_raise_from_transpiler() -> None:
    with pytest.raises(UnsupportedSigmaConstruct):
        parse_sigma_rule("[unclosed")
    with socket_guard():
        draft = transpile_sigma_to_aql("not: [valid, mapping]", structure=_structure())
        broken = transpile_sigma_to_aql("[unclosed", structure=_structure())
    assert draft.staticCheck == "FAIL"
    assert broken.staticCheck == "FAIL"
    assert len(draft.note) <= 4000
    assert len(broken.note) <= 4000


def test_transpiler_modules_have_no_network_or_query_execution_paths() -> None:
    forbidden_imports = {
        "socket",
        "requests",
        "httpx",
        "urllib",
        "urllib3",
        "subprocess",
        "http",
        "aiohttp",
        "os",
    }
    forbidden_calls = {"execute", "exec", "eval", "system", "popen", "run_query", "fetch"}
    for filename in ("sigma_aql.py", "aql_static_check.py"):
        source = (HUNTING_DIR / filename).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_imports, filename
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in forbidden_imports, filename
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute):
                    assert node.func.attr not in forbidden_calls, (filename, node.func.attr)
                elif isinstance(node.func, ast.Name):
                    assert node.func.id not in forbidden_calls, (filename, node.func.id)
    import app.modules.hunting.aql_static_check as checker
    import app.modules.hunting.sigma_aql as transpiler

    for module in (checker, transpiler):
        for name in dir(module):
            lowered = name.lower()
            assert "execute" not in lowered
            assert "run_query" not in lowered


def test_hunting_sources_match_no_qradar_request_or_exec_pattern() -> None:
    import re

    pattern = re.compile(r"qradar.*(post|execute|fetch)|requests\.(post|get)", re.IGNORECASE)
    for path in HUNTING_DIR.glob("*.py"):
        assert not pattern.search(path.read_text(encoding="utf-8")), path.name


def test_sigma_query_values_never_reach_cloud_and_socket_stays_closed() -> None:
    spy = _spy("ProcessName")
    sigma = (
        "title: Ambiguous field\n"
        "detection:\n"
        "  selection:\n"
        "    NewProcessName|contains: CANARY-7f3a\n"
        "  condition: selection\n"
    )
    structure = _structure(("ProcessName", "Image"), log_source_type="windows_sysmon")
    with socket_guard():
        draft = transpile_sigma_to_aql(
            sigma, structure=structure, context=_context(), model=_cloud_model(spy)
        )
    assert draft.staticCheck == "PASS"
    assert spy.attempts == 1
    sent = spy.sent_text()
    assert "CANARY-7f3a" not in sent
    assert "NewProcessName" not in sent
    assert "Ambiguous field" not in sent
    assert detect_forbidden(sent) == {}


def test_ambiguous_mapping_uses_llm_with_only_four_allowlisted_fields() -> None:
    spy = _spy('{"qradarField": "ProcessName"}')
    sigma = (
        "title: Ambiguous field\n"
        "detection:\n"
        "  selection:\n"
        "    NewProcessName|contains: CANARY-7f3a\n"
        "  condition: selection\n"
    )
    structure = _structure(("ProcessName", "Image"), log_source_type="windows_sysmon")
    with socket_guard():
        draft = transpile_sigma_to_aql(
            sigma, structure=structure, context=_context(), model=_cloud_model(spy)
        )
    assert spy.attempts == 1
    captured = spy.captured[0]
    assert set(captured.body) == {
        "organizationName",
        "logSourceTypes",
        "fieldNames",
        "techniqueId",
    }
    assert set(captured.body) == set(CLOUD_REQUEST_KEYS)
    assert captured.body["organizationName"] == "Client A"
    assert captured.body["logSourceTypes"] == ["windows_sysmon"]
    assert captured.body["fieldNames"] == ["Image", "ProcessName"]
    assert captured.body["techniqueId"] == TECHNIQUE
    assert set(captured.body) - set(CLOUD_REQUEST_KEYS) == set()
    assert detect_forbidden(spy.sent_text()) == {}
    assert draft.staticCheck == "PASS"
    assert draft.mapping == [
        HuntFieldMapping(
            sigmaField="NewProcessName", qradarField="ProcessName", source="LLM_PROPOSED"
        )
    ]
    assert "ProcessName LIKE '%CANARY-7f3a%'" in draft.query
    assert "LLM_PROPOSED" in draft.note
    assert "NewProcessName -> ProcessName" in draft.note


def test_llm_proposal_outside_inventory_falls_back_deterministically_to_fail() -> None:
    spy = _spy("EvilUnlistedField")
    sigma = (
        "title: Ambiguous field\n"
        "detection:\n"
        "  selection:\n"
        "    NewProcessName: value\n"
        "  condition: selection\n"
    )
    structure = _structure(("ProcessName", "Image"))
    with socket_guard():
        draft = transpile_sigma_to_aql(
            sigma, structure=structure, context=_context(), model=_cloud_model(spy)
        )
    assert spy.attempts == 1
    assert draft.staticCheck == "FAIL"
    assert draft.mapping == [
        HuntFieldMapping(
            sigmaField="NewProcessName", qradarField="NewProcessName", source="DETERMINISTIC"
        )
    ]
    assert "deterministic fallback" in draft.note
    assert "EvilUnlistedField" not in draft.query
    assert "EvilUnlistedField" not in draft.note


def test_ambiguous_mapping_without_model_or_context_fails_closed() -> None:
    sigma = (
        "title: Ambiguous field\n"
        "detection:\n"
        "  selection:\n"
        "    NewProcessName: value\n"
        "  condition: selection\n"
    )
    structure = _structure(("ProcessName", "Image"))
    spy = _spy("ProcessName")
    with socket_guard():
        without_model = transpile_sigma_to_aql(sigma, structure=structure)
        without_context = transpile_sigma_to_aql(
            sigma, structure=structure, model=_cloud_model(spy)
        )
    assert without_model.staticCheck == "FAIL"
    assert without_model.mapping[0].source == "DETERMINISTIC"
    assert without_context.staticCheck == "FAIL"
    assert without_context.mapping[0].source == "DETERMINISTIC"
    assert spy.attempts == 0


def test_llm_transport_failure_falls_back_deterministically() -> None:
    spy = LLMSpy(
        response={
            "text": "ProcessName",
            "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        },
        http_status=500,
    )
    sigma = (
        "title: Ambiguous field\n"
        "detection:\n"
        "  selection:\n"
        "    NewProcessName: value\n"
        "  condition: selection\n"
    )
    structure = _structure(("ProcessName",))
    with socket_guard():
        draft = transpile_sigma_to_aql(
            sigma, structure=structure, context=_context(), model=_cloud_model(spy)
        )
    assert spy.attempts >= 1
    assert draft.staticCheck == "FAIL"
    assert draft.mapping == [
        HuntFieldMapping(
            sigmaField="NewProcessName", qradarField="NewProcessName", source="DETERMINISTIC"
        )
    ]
    assert "deterministic fallback" in draft.note


def test_llm_response_text_cannot_inject_aql_syntax() -> None:
    spy = _spy("ProcessName' OR 1=1 -- DROP TABLE events")
    sigma = (
        "title: Ambiguous field\n"
        "detection:\n"
        "  selection:\n"
        "    NewProcessName|contains: value\n"
        "  condition: selection\n"
    )
    structure = _structure(("ProcessName",))
    with socket_guard():
        draft = transpile_sigma_to_aql(
            sigma, structure=structure, context=_context(), model=_cloud_model(spy)
        )
    assert draft.staticCheck == "PASS"
    assert draft.mapping == [
        HuntFieldMapping(
            sigmaField="NewProcessName", qradarField="ProcessName", source="LLM_PROPOSED"
        )
    ]
    assert "DROP" not in draft.query
    assert "1=1" not in draft.query
    assert "--" not in draft.query
    assert draft.query == "SELECT * FROM events WHERE ProcessName LIKE '%value%'"


def test_build_mapping_request_is_exactly_four_allowlisted_fields() -> None:
    request = build_mapping_request(
        organization_alias="Client A",
        log_source_types=("windows_sysmon", "zeek_dns"),
        field_names=("ProcessName", "Image"),
        technique_id=TECHNIQUE,
    )
    body = assert_outbound_safe(request)
    assert set(body) == set(CLOUD_REQUEST_KEYS)
    assert body == {
        "organizationName": "Client A",
        "logSourceTypes": ["windows_sysmon", "zeek_dns"],
        "fieldNames": ["Image", "ProcessName"],
        "techniqueId": TECHNIQUE,
    }
    with pytest.raises(MappingRefused):
        build_mapping_request(
            organization_alias="Client A",
            log_source_types=("windows_sysmon",),
            field_names=(),
            technique_id=TECHNIQUE,
        )
    with pytest.raises(MappingRefused):
        build_mapping_request(
            organization_alias="Client A",
            log_source_types=("windows_sysmon",),
            field_names=("Image",),
            technique_id="not-a-technique",
        )
    with pytest.raises(MappingRefused):
        build_mapping_request(
            organization_alias="bad alias with / and @",
            log_source_types=("windows_sysmon",),
            field_names=("Image",),
            technique_id=TECHNIQUE,
        )


def test_known_mappings_are_read_only() -> None:
    assert KNOWN_SIGMA_TO_QRADAR_MAPPINGS["EventCode"] == "EventID"
    with pytest.raises(TypeError):
        KNOWN_SIGMA_TO_QRADAR_MAPPINGS["EventCode"] = "Tampered"  # type: ignore[index]


def test_splunk_fragment_translates_known_constructs_deterministically() -> None:
    splunk = 'index=main EventCode=4688 CommandLine="*powershell*"'
    structure = _structure(("CommandLine", "EventID"), types={"EventID": "int"})
    with socket_guard():
        draft = transpile_splunk_to_aql(splunk, structure=structure)
    assert draft.staticCheck == "PASS"
    assert draft.query == (
        "SELECT * FROM events WHERE EventID = '4688' AND CommandLine LIKE '%powershell%'"
    )
    assert {r.sigmaField: (r.qradarField, r.source) for r in draft.mapping} == {
        "EventCode": ("EventID", "DETERMINISTIC"),
        "CommandLine": ("CommandLine", "DETERMINISTIC"),
    }
    assert "Static check: PASS" in draft.note


def test_splunk_explicit_and_before_index_is_cleaned() -> None:
    splunk = 'index=main AND EventCode=4688 AND CommandLine="*powershell*"'
    structure = _structure(("CommandLine", "EventID"), types={"EventID": "int"})
    with socket_guard():
        draft = transpile_splunk_to_aql(splunk, structure=structure)
    assert draft.staticCheck == "PASS"
    assert draft.query == (
        "SELECT * FROM events WHERE EventID = '4688' AND CommandLine LIKE '%powershell%'"
    )


def test_splunk_unsupported_pipeline_returns_fail_draft() -> None:
    with socket_guard():
        draft = transpile_splunk_to_aql(
            "index=main EventCode=4688 | stats count by Image",
            structure=_structure(("EventID",)),
        )
    assert draft.staticCheck == "FAIL"
    assert draft.query == "SELECT * FROM events"
    assert "Unsupported" in draft.note


def test_deep_sigma_condition_fails_fast_without_recursion_error() -> None:
    depth = 500
    template = (
        "title: Deep condition\n"
        "detection:\n"
        "  selection:\n"
        "    CommandLine|contains: powershell\n"
        "  condition: {condition}\n"
    )
    structure = _structure(("CommandLine", "Image"))
    too_deep = (
        "(" * depth + "selection" + ")" * depth,
        "not " * depth + "selection",
        " or ".join(["selection"] * 600),
    )
    for condition in too_deep:
        with socket_guard():
            draft = transpile_sigma_to_aql(
                template.format(condition=condition), structure=structure
            )
        assert draft.staticCheck == "FAIL"
        assert draft.query == "SELECT * FROM events"
        assert draft.mapping == []
        assert "Unsupported construct:" in draft.note
        assert "LIMIT" in draft.note
        assert "No query was executed" in draft.note

    moderate = "(" * 12 + "selection" + ")" * 12
    with socket_guard():
        valid = transpile_sigma_to_aql(
            template.format(condition=moderate), structure=structure
        )
    assert valid.staticCheck == "PASS"
    assert "CommandLine LIKE '%powershell%'" in valid.query


def test_deep_splunk_condition_fails_fast_without_recursion_error() -> None:
    depth = 500
    structure = _structure(("CommandLine",))
    too_deep = (
        "(" * depth + "CommandLine=powershell" + ")" * depth,
        "NOT " * depth + "CommandLine=powershell",
        " OR ".join(["CommandLine=x"] * 600),
    )
    for fragment in too_deep:
        with socket_guard():
            draft = transpile_splunk_to_aql(fragment, structure=structure)
        assert draft.staticCheck == "FAIL"
        assert draft.query == "SELECT * FROM events"
        assert draft.mapping == []
        assert "Unsupported construct:" in draft.note
        assert "LIMIT" in draft.note
        assert "No query was executed" in draft.note

    moderate = "(" * 12 + "CommandLine=powershell" + ")" * 12
    with socket_guard():
        valid = transpile_splunk_to_aql(moderate, structure=structure)
    assert valid.staticCheck == "PASS"


def test_static_check_deep_nesting_and_long_queries_fail_closed() -> None:
    depth = 500
    schema = _schema(("CommandLine",))
    too_deep = (
        "SELECT * FROM events WHERE " + "NOT " * depth + "CommandLine = 'x'",
        "SELECT * FROM events WHERE "
        + "(" * depth
        + "CommandLine = 'x'"
        + ")" * depth,
        "SELECT * FROM events WHERE CommandLine = 'x' OR " * 600 + "CommandLine = 'x'",
    )
    for query in too_deep:
        result = static_check_aql(query, schema)
        assert result.status == "FAIL"
        assert any("LIMIT" in error for error in result.errors)
    for depth_value in (1, 12, 24):
        valid = (
            "SELECT * FROM events WHERE "
            + "(" * depth_value
            + "CommandLine = 'x'"
            + ")" * depth_value
        )
        assert static_check_aql(valid, schema).status == "PASS"


class _HttpRegistry:
    def organization_alias(self, customer_id: uuid.UUID) -> str:
        del customer_id
        return "Client A"

    def approved_field_names(self, customer_id: uuid.UUID) -> Sequence[str]:
        del customer_id
        return ("CommandLine", "Image")

    def connected_log_source_types(self, customer_id: uuid.UUID) -> Sequence[str]:
        del customer_id
        return ("windows_sysmon",)


def test_http_card_generation_refuses_failing_aql_before_any_model_call() -> None:
    body = "The loader executes PowerShell via technique T1059.001 on Windows hosts."
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    report = HuntReportRevision(
        report_id=uuid.uuid4(),
        report_revision_id=uuid.uuid4(),
        revision_no=1,
        report_digest=digest,
        title="Synthetic deep-rule report",
        body=body,
        affected_platforms=("windows",),
        applicability="exhaustive",
        sectors=("aviation",),
        geography=("Kazakhstan",),
    )
    gate = RelevanceGateOut(
        customerId=CUSTOMER_A,
        outcome="MATCH",
        factors=[],
        ruleVersion="relevance-v1",
        decision="GENERATE",
    )
    deep_sigma = (
        "title: Deep condition\n"
        "detection:\n"
        "  selection:\n"
        "    CommandLine|contains: powershell\n"
        "  condition: " + "not " * 500 + "selection\n"
    )
    spy = _spy("Synthetic hunt hypothesis paragraph.")
    with socket_guard(), pytest.raises(CardRefused):
        generate_hunt_card(
            report,
            customer_id=CUSTOMER_A,
            gate=gate,
            log_structure=_structure(("CommandLine", "Image")),
            registry=_HttpRegistry(),
            model=_cloud_model(spy),
            sector="aviation",
            attachments=ReportQueryAttachment(sigma=(deep_sigma,)),
            require_passing_aql=True,
        )
    assert spy.attempts == 0

    # The internal, non-HTTP usecase keeps the historical FAIL-draft behaviour.
    with socket_guard():
        legacy_card = generate_hunt_card(
            report,
            customer_id=CUSTOMER_A,
            gate=gate,
            log_structure=_structure(("CommandLine", "Image")),
            registry=_HttpRegistry(),
            model=_cloud_model(spy),
            sector="aviation",
            attachments=ReportQueryAttachment(sigma=(deep_sigma,)),
        )
    assert legacy_card.aqlDraft.staticCheck == "FAIL"
    assert spy.attempts == 1


AMBIGUOUS_SIGMA = (
    "title: Ambiguous field\n"
    "detection:\n"
    "  selection:\n"
    "    NewProcessName|contains: powershell\n"
    "  condition: selection\n"
)


def test_http_mapping_path_is_explicitly_deterministic_only() -> None:
    structure = _structure(("ProcessName", "Image"))
    with socket_guard():
        draft = build_transpiled_aql_draft(
            log_structure=structure,
            attachments=ReportQueryAttachment(sigma=(AMBIGUOUS_SIGMA,)),
        )
    assert draft.staticCheck == "FAIL"
    assert draft.mapping == [
        HuntFieldMapping(
            sigmaField="NewProcessName",
            qradarField="NewProcessName",
            source="DETERMINISTIC",
        )
    ]
    assert "deterministic fallback" in draft.note
    assert "LLM_PROPOSED" not in draft.note
    assert "No query was executed" in draft.note
    with socket_guard(), pytest.raises(CardRefused):
        build_transpiled_aql_draft(
            log_structure=structure,
            attachments=ReportQueryAttachment(sigma=(AMBIGUOUS_SIGMA,)),
            allow_llm_mapping=True,
        )


def test_http_card_generation_never_asks_a_model_to_map_ambiguous_fields() -> None:
    body = "The loader executes PowerShell via technique T1059.001 on Windows hosts."
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    report = HuntReportRevision(
        report_id=uuid.uuid4(),
        report_revision_id=uuid.uuid4(),
        revision_no=1,
        report_digest=digest,
        title="Synthetic ambiguous-mapping report",
        body=body,
        affected_platforms=("windows",),
        applicability="exhaustive",
        sectors=("aviation",),
        geography=("Kazakhstan",),
    )
    gate = RelevanceGateOut(
        customerId=CUSTOMER_A,
        outcome="MATCH",
        factors=[],
        ruleVersion="relevance-v1",
        decision="GENERATE",
    )
    structure = _structure(("ProcessName", "Image"))
    attachments = ReportQueryAttachment(sigma=(AMBIGUOUS_SIGMA,))
    spy = _spy("ProcessName")
    with socket_guard(), pytest.raises(CardRefused):
        generate_hunt_card(
            report,
            customer_id=CUSTOMER_A,
            gate=gate,
            log_structure=structure,
            registry=_HttpRegistry(),
            model=_cloud_model(spy),
            sector="aviation",
            attachments=attachments,
            require_passing_aql=True,
        )
    assert spy.attempts == 0
    assert spy.resolves == 0

    with socket_guard():
        card = generate_hunt_card(
            report,
            customer_id=CUSTOMER_A,
            gate=gate,
            log_structure=structure,
            registry=_HttpRegistry(),
            model=_cloud_model(spy),
            sector="aviation",
            attachments=attachments,
        )
    assert card.aqlDraft.staticCheck == "FAIL"
    assert [row.source for row in card.aqlDraft.mapping] == ["DETERMINISTIC"]
    assert "LLM_PROPOSED" not in card.aqlDraft.note
    assert spy.attempts == 1
    assert set(spy.captured[0].body) == set(CLOUD_REQUEST_KEYS)
    assert "NewProcessName" not in spy.sent_text()
    assert "ProcessName" not in spy.captured[0].body["fieldNames"]
    assert detect_forbidden(spy.sent_text()) == {}
