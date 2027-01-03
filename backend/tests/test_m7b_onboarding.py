"""M7-B: bounded raw-log onboarding, deterministic fields and human decisions.

Pure tests need no database and open no socket. Database cases run against the
real test database at head 0036 and are skipped when the URLs are unset or when
M7-A's `0035` migration has not landed yet; that second skip is a truthful
PARTIAL, never a pass.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import socket
import threading
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.integrations.field_suggestion_port.mock_adapter import MockFieldSuggestionPort
from app.modules.customers import field_onboarding
from app.modules.customers.field_onboarding import (
    AGENT_MUTATING_TOOLS,
    HUMAN_ONLY_TOOLS,
    UNSAFE_TEXT_MARKERS,
    ChatMessageIn,
    FieldSuggestionSetIn,
    OnboardingProposalRef,
    RevisionProposalRequest,
    SuggestedField,
    SuggestionRequest,
    ThreadCreateIn,
    UploadIn,
    analyze_upload,
    append_message,
    assert_agent_tool_allowed,
    build_suggestion,
    create_thread,
    decide_suggestion,
    decode_upload,
    get_suggestion,
    redact_text,
    store_upload,
    suggest_from_text,
    suggestion_digest,
)
from app.modules.customers.log_parsers import LogParseError, parse_log

REPO_ROOT = Path(__file__).resolve().parents[2]
RAWLOGS = REPO_ROOT / "fixtures" / "organizations" / "m7b_synthetic_rawlogs"
BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HAS_0035 = any((BACKEND_DIR / "alembic" / "versions").glob("0035_*.py"))
HEAD_REVISION = "0051"

SOURCE_FILES = (
    "windows_security.ndjson",
    "fgt_traffic.ndjson",
    "pa_series.ndjson",
    "linux_os.ndjson",
    "ms_dns_debug.ndjson",
    "postgresql_audit.ndjson",
    "scada.ndjson",
    "iis.ndjson",
    "exchange.ndjson",
    "squid.ndjson",
    "huawei_ar.ndjson",
    "keriocontrol.ndjson",
)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL or not HAS_0035,
    reason=(
        "TEST_DATABASE_URL(_MIGRATOR) are not set or M7-A's 0035 migration "
        "has not landed (PARTIAL)"
    ),
)

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-00000007e0a1")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-00000007e0b1")
PROPOSER_A = uuid.UUID("00000000-0000-4000-8000-00000007e1a1")
REVIEWER_A = uuid.UUID("00000000-0000-4000-8000-00000007e2a1")
REVIEWER_B = uuid.UUID("00000000-0000-4000-8000-00000007e5a1")
PROPOSER_ANALYST_A = uuid.UUID("00000000-0000-4000-8000-00000007e6a1")
AGENT_A = uuid.UUID("00000000-0000-4000-8000-00000007e3a1")
SELF_REVIEW_A = uuid.UUID("00000000-0000-4000-8000-00000007e4a1")


def _raw(name: str) -> str:
    return (RAWLOGS / name).read_text(encoding="utf-8")


def _identity(
    user_id: uuid.UUID, roles: Sequence[str], customers: Sequence[uuid.UUID]
) -> Identity:
    return Identity(
        user_id=user_id,
        email=f"m7b-{user_id.hex[-8:]}@test.local",
        display_name="M7-B synthetic user",
        roles=tuple(roles),
        customer_ids=tuple(customers),
    )


# --- migration contract -----------------------------------------------------


def test_migration_chain_pins_0035_without_editing_it() -> None:
    path = BACKEND_DIR / "alembic" / "versions" / "0036_field_onboarding.py"
    specification = importlib.util.spec_from_file_location("m7b_migration", path)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    assert module.revision == "0036"
    assert module.down_revision == "0035"


# --- parsers and field proposals -------------------------------------------


@pytest.mark.parametrize("filename", SOURCE_FILES)
def test_twelve_synthetic_sources_parse_into_bounded_fields(filename: str) -> None:
    parsed = parse_log(_raw(filename))
    assert parsed.format in {"json", "ndjson", "syslog", "cef", "leef", "key_value"}
    assert 1 <= len(parsed.records) <= 5000
    category, product = field_onboarding._source_from_filename(filename)
    proposal = build_suggestion(parsed, source_category=category, product=product)
    assert proposal.sourceCategory and proposal.product
    assert 1 <= len(proposal.fields) <= 500
    for field in proposal.fields:
        assert field.name
        assert all(len(example) <= 200 for example in field.examples)
        assert len(field.aliases) <= 20


def test_fortigate_sample_yields_the_designed_fields_and_types() -> None:
    parsed = parse_log(_raw("fortigate_sample.log"))
    assert parsed.format == "syslog"
    category, product = field_onboarding._source_from_filename("fortigate_sample.log")
    proposal = build_suggestion(parsed, source_category=category, product=product)
    fields = {field.name: field for field in proposal.fields}
    expected = {
        "srcport": ("int", "59303"),
        "dstport": ("int", "3128"),
        "proto": ("int", "6"),
        "action": ("keyword", "accept"),
        "policyid": ("int", "15"),
        "service": ("keyword", "SQUID"),
        "appcat": ("keyword", "unscanned"),
        "duration": ("long", "31574"),
    }
    for name, (kind, example) in expected.items():
        assert fields[name].type == kind
        assert example in fields[name].examples
    # Masked identifiers are never presented as complete values.
    for masked in ("srcip", "dstip", "devid"):
        assert fields[masked].examples == ["***"]
        assert fields[masked].pii is True
    assert fields["srcip"].type == "ip"


def test_format_detection_covers_every_deterministic_family() -> None:
    samples = {
        "json": '{"a": 1}',
        "ndjson": '{"a": 1}\n{"a": 2}',
        "syslog": "<34>1 2026-12-01T10:00:00Z host app 1 ID47 - hello",
        "cef": "CEF:0|Vendor|Product|1.0|100|Test|5|src=10.0.0.1 dpt=443",
        "leef": "LEEF:1.0|Vendor|Product|1.0|100|\tusrName=alice src=10.0.0.1",
        "key_value": "srcport=1 dstport=2 proto=6 action=accept",
    }
    for expected, sample in samples.items():
        assert parse_log(sample).format == expected
    assert parse_log("this is not a log at all").format == "unknown"


def test_redaction_masks_secrets_always_and_identity_only_by_config() -> None:
    text_value = "user=alice password=Hunter2 token: abc srcip=10.1.2.3"
    always = redact_text(text_value)
    assert "Hunter2" not in always
    assert "abc" not in always
    assert "password=***" in always
    assert "alice" in always
    assert "10.1.2.3" in always

    masked = redact_text(text_value, mask_ips=True, mask_usernames=True)
    assert "alice" not in masked
    assert "10.1.2.3" not in masked
    assert "***" in masked


def test_unknown_format_calls_the_port_only_with_a_redacted_excerpt() -> None:
    port = MockFieldSuggestionPort()
    proposal, detected, proposed_by = suggest_from_text(
        "mystery log password=Hunter2 from 10.9.8.7 user=alice",
        source_category="unrecognised",
        product="synthetic-unknown",
        mask_ips=True,
        mask_usernames=True,
        port=port,
    )
    assert detected == "unknown"
    assert proposed_by == "model"
    assert len(port.calls) == 1
    excerpt, format_seen = port.calls[0]
    assert format_seen == "unknown"
    assert "Hunter2" not in excerpt
    assert "10.9.8.7" not in excerpt
    assert "alice" not in excerpt
    assert proposal.fields


def test_known_format_never_consults_the_port() -> None:
    port = MockFieldSuggestionPort()
    _, detected, proposed_by = suggest_from_text(
        _raw("fortigate_sample.log"),
        source_category="firewall",
        product="Fortinet FortiGate Security Gateway",
        mask_ips=False,
        mask_usernames=False,
        port=port,
    )
    assert detected == "syslog"
    assert proposed_by == "parser"
    assert port.calls == []


def test_digest_is_stable_under_field_and_alias_permutation() -> None:
    first = FieldSuggestionSetIn(
        sourceCategory="firewall",
        product="synthetic",
        fields=[
            SuggestedField(name="b", type="int", examples=["1"], aliases=["b2", "b1"]),
            SuggestedField(name="a", type="keyword", examples=["x"]),
        ],
    )
    second = FieldSuggestionSetIn(
        sourceCategory="firewall",
        product="synthetic",
        fields=[
            SuggestedField(name="a", type="keyword", examples=["x"]),
            SuggestedField(name="b", type="int", examples=["1"], aliases=["b1", "b2"]),
        ],
    )
    assert suggestion_digest(
        upload_digest="a" * 64,
        detected_format="key_value",
        proposal=first,
        mask_ips=False,
        mask_usernames=False,
    ) == suggestion_digest(
        upload_digest="a" * 64,
        detected_format="key_value",
        proposal=second,
        mask_ips=False,
        mask_usernames=False,
    )


def test_parser_and_port_open_no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("raw-log onboarding opened a socket")

    monkeypatch.setattr(socket, "socket", _fail)
    monkeypatch.setattr(socket, "create_connection", _fail)
    monkeypatch.setattr(socket, "getaddrinfo", _fail)
    port = MockFieldSuggestionPort()
    for filename in ("fortigate_sample.log", "windows_security.ndjson"):
        parsed = parse_log(_raw(filename))
        build_suggestion(
            parsed, source_category="synthetic", product="synthetic"
        )
    suggest_from_text(
        "unknown one=two password=x",
        source_category="synthetic",
        product="synthetic",
        mask_ips=False,
        mask_usernames=False,
        port=port,
    )


# --- bounded upload and DTO hardening --------------------------------------


def test_upload_is_bounded_by_extension_type_size_and_base64() -> None:
    good = base64.b64encode(b"a=1 b=2").decode("ascii")
    assert decode_upload(UploadIn(filename="a.log", contentType="text/plain", contentBase64=good))
    with pytest.raises(field_onboarding.OnboardingParseError) as extension:
        decode_upload(UploadIn(filename="a.exe", contentType="text/plain", contentBase64=good))
    assert extension.value.code == "TYPE_LIMIT"
    with pytest.raises(field_onboarding.OnboardingParseError) as content_type:
        decode_upload(UploadIn(filename="a.log", contentType="image/png", contentBase64=good))
    assert content_type.value.code == "TYPE_LIMIT"
    oversize = base64.b64encode(b"x" * (field_onboarding.MAX_UPLOAD_BYTES + 1)).decode("ascii")
    with pytest.raises(field_onboarding.OnboardingParseError) as size:
        decode_upload(UploadIn(filename="a.log", contentType="text/plain", contentBase64=oversize))
    assert size.value.code == "SIZE_LIMIT"
    with pytest.raises(field_onboarding.OnboardingParseError):
        decode_upload(UploadIn(filename="a.log", contentType="text/plain", contentBase64="!!!"))
    with pytest.raises(ValidationError):
        UploadIn(filename="a.log", contentType="text/plain", contentBase64="")


def test_provider_shaped_keys_are_refused_by_every_dto() -> None:
    base_field = {"name": "a", "type": "text"}
    for extra in ("provider", "providerName", "protocol", "spend", "rawError"):
        with pytest.raises(ValidationError):
            SuggestedField.model_validate({**base_field, extra: "x"})
        with pytest.raises(ValidationError):
            FieldSuggestionSetIn.model_validate(
                {
                    "sourceCategory": "c",
                    "product": "p",
                    "fields": [base_field],
                    extra: "x",
                }
            )
        with pytest.raises(ValidationError):
            UploadIn.model_validate(
                {
                    "filename": "a.log",
                    "contentType": "text/plain",
                    "contentBase64": "YQ==",
                    extra: "x",
                }
            )
        with pytest.raises(ValidationError):
            SuggestionRequest.model_validate({extra: "x"})
        with pytest.raises(ValidationError):
            ChatMessageIn.model_validate(
                {"threadId": str(uuid.uuid4()), "role": "user", "content": "x", extra: "x"}
            )


def test_revision_request_refuses_provider_fields_and_extra_actions() -> None:
    payload = {
        "suggestionId": str(uuid.uuid4()),
        "expectedRevisionId": str(uuid.uuid4()),
        "decision": "ACCEPT",
    }
    assert RevisionProposalRequest.model_validate(payload).decision == "ACCEPT"
    for extra in ("provider", "spend", "rawError", "approveBy", "auto"):
        with pytest.raises(ValidationError):
            RevisionProposalRequest.model_validate({**payload, extra: "x"})


def test_agent_can_only_propose_and_never_approve() -> None:
    assert {
        "propose_inventory_revision",
        "propose_environment_declaration",
    } == AGENT_MUTATING_TOOLS
    assert {"approve", "reject", "decide"} == HUMAN_ONLY_TOOLS
    for tool in AGENT_MUTATING_TOOLS:
        assert_agent_tool_allowed(tool)
    for tool in ("approve", "reject", "decide", "write_inventory", "insert"):
        with pytest.raises(ForbiddenError):
            assert_agent_tool_allowed(tool)


def test_unsafe_markers_are_exactly_the_eight_imported_ones() -> None:
    assert len(UNSAFE_TEXT_MARKERS) == 8


@pytest.mark.parametrize("marker", UNSAFE_TEXT_MARKERS)
def test_unsafe_marker_is_refused_before_a_proposal(marker: str) -> None:
    document = json.dumps({"message": marker, "srcport": 1})
    with pytest.raises(field_onboarding.OnboardingParseError) as error:
        suggest_from_text(
            document,
            source_category="synthetic",
            product="synthetic",
            mask_ips=False,
            mask_usernames=False,
            port=MockFieldSuggestionPort(),
        )
    assert error.value.code == "UNSAFE_TEXT"


def test_frozen_contracts_are_published_for_m7_c() -> None:
    reference = OnboardingProposalRef(
        suggestionId=uuid.uuid4(),
        sourceDigest="a" * 64,
        fieldNames=["srcport", "dstport"],
    )
    assert reference.model_dump().keys() == {
        "suggestionId",
        "sourceDigest",
        "fieldNames",
    }
    assert field_onboarding.FieldSuggestionSetIn is FieldSuggestionSetIn


def test_empty_document_is_a_bounded_parse_error() -> None:
    with pytest.raises(LogParseError) as error:
        parse_log("   \n")
    assert error.value.code == "EMPTY_DOCUMENT"


# --- database: scope, idempotency and the human gate ------------------------


def _alembic(*arguments: str) -> None:
    import subprocess

    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    result = subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _create_user(
    connection: Any, user_id: uuid.UUID, roles: Sequence[str], customer: uuid.UUID
) -> None:
    email = f"m7b-{user_id.hex[-8:]}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :email) ON CONFLICT DO NOTHING"
        ),
        {"id": user_id, "email": email},
    )
    for role in roles:
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:id, :role) ON CONFLICT DO NOTHING"
            ),
            {"id": user_id, "role": role},
        )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access "
            "(user_id, customer_id, access_level) VALUES (:id, :customer, 'write') "
            "ON CONFLICT DO NOTHING"
        ),
        {"id": user_id, "customer": customer},
    )


@pytest.fixture(scope="module")
def harness() -> Iterator[dict[str, Any]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    if _version(migrator) != HEAD_REVISION:
        _alembic("upgrade", "head")
    assert _version(migrator) == HEAD_REVISION
    _purge(migrator)
    with migrator.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M7-B tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'M7-B tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
        connection.execute(
            text(
                "INSERT INTO identity.roles (name) VALUES ('AGENT') "
                "ON CONFLICT DO NOTHING"
            )
        )
        _create_user(connection, PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), CUSTOMER_A)
        _create_user(
            connection, REVIEWER_A, ("REVIEWER", "CUSTOMER_STEWARD"), CUSTOMER_A
        )
        _create_user(
            connection, REVIEWER_B, ("REVIEWER", "CUSTOMER_STEWARD"), CUSTOMER_A
        )
        _create_user(connection, PROPOSER_ANALYST_A, ("ANALYST",), CUSTOMER_A)
        _create_user(connection, AGENT_A, ("AGENT",), CUSTOMER_A)
        _create_user(
            connection,
            SELF_REVIEW_A,
            ("ANALYST", "REVIEWER", "CUSTOMER_STEWARD"),
            CUSTOMER_A,
        )
    try:
        yield {"migrator": migrator, "runtime": runtime}
    finally:
        _purge(migrator)
        migrator.dispose()
        runtime.dispose()


def _purge(engine: Engine) -> None:
    with engine.begin() as connection:
        mutable = (
            "onboarding.field_suggestions",
            "onboarding.uploaded_files",
            "onboarding.chat_messages",
            "onboarding.chat_threads",
            "customers.revision_approvals",
            "governance.audit_events",
            "m6.environment_declarations",
            "customers.field_catalog_entries",
            "customers.inventory_revisions",
        )
        existing = [
            table
            for table in mutable
            if connection.execute(
                text(f"SELECT to_regclass('{table}')")
            ).scalar_one()
            is not None
        ]
        for table in existing:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        for table in (
            "onboarding.field_suggestions",
            "onboarding.uploaded_files",
            "onboarding.chat_messages",
            "onboarding.chat_threads",
            "customers.revision_approvals",
            "customers.field_catalog_entries",
            "customers.inventory_revisions",
            "governance.audit_events",
            "m6.environment_declarations",
        ):
            if connection.execute(
                text(f"SELECT to_regclass('{table}')")
            ).scalar_one() is None:
                continue
            connection.execute(
                text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
        for table in existing:
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


def _session(
    engine: Engine, customer: uuid.UUID, user_id: uuid.UUID | None = None
) -> Session:
    session = Session(bind=engine)
    session.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )
    if user_id is not None:
        session.execute(
            text("SELECT set_config('app.user_id', :user, true)"),
            {"user": str(user_id)},
        )
    return session


def _upload(
    session: Session, identity: Identity, thread_id: uuid.UUID, message_id: uuid.UUID
) -> field_onboarding.UploadedFileOut:
    payload = _raw("fortigate_sample.log").encode("utf-8")
    return store_upload(
        session,
        identity,
        customer_id=CUSTOMER_A,
        thread_id=thread_id,
        message_id=message_id,
        body=UploadIn(
            filename="fortigate_sample.log",
            contentType="text/plain",
            contentBase64=base64.b64encode(payload).decode("ascii"),
        ),
    )


def _prepare(
    harness: dict[str, Any], identity: Identity
) -> tuple[uuid.UUID, uuid.UUID, field_onboarding.UploadedFileOut]:
    runtime = harness["runtime"]
    with _session(runtime, CUSTOMER_A, identity.user_id) as session:
        thread = create_thread(
            session,
            identity,
            customer_id=CUSTOMER_A,
            body=ThreadCreateIn(title="M7-B synthetic thread"),
        )
        message = append_message(
            session,
            identity,
            customer_id=CUSTOMER_A,
            thread_id=thread.id,
            body=ChatMessageIn(
                threadId=thread.id, role="user", content="Please onboard this log"
            ),
        )
        upload = _upload(session, identity, thread.id, message.id)
        session.commit()
    return thread.id, message.id, upload


@db
def test_upload_is_redacted_in_storage_and_analysis_is_idempotent(
    harness: dict[str, Any],
) -> None:
    identity = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, identity)
    with _session(harness["runtime"], CUSTOMER_A, identity.user_id) as session:
        first = analyze_upload(
            session,
            identity,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        second = analyze_upload(
            session,
            identity,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        assert first.id == second.id
        assert first.sourceDigest == second.sourceDigest
        assert first.status == "PROPOSED"
        stored = session.execute(
            text(
                "SELECT payload FROM onboarding.authorized_uploads("
                "CAST(:ids AS uuid[]), CAST(:thread AS uuid)) WHERE id = :id"
            ),
            {"ids": [str(CUSTOMER_A)], "thread": thread_id, "id": upload.id},
        ).scalar_one()
        assert b"password" not in bytes(stored).lower() or b"***" in bytes(stored)
        count = session.execute(
            text(
                "SELECT count(*) FROM onboarding.authorized_suggestions("
                "CAST(:ids AS uuid[]), CAST(:thread AS uuid))"
            ),
            {"ids": [str(CUSTOMER_A)], "thread": thread_id},
        ).scalar_one()
        assert count == 1
        session.commit()


@db
def test_cleared_upload_payload_is_a_domain_error_not_a_crash(
    harness: dict[str, Any],
) -> None:
    """M15-05b P2-1: a retention-cleared payload reads as a domain error, not a 500."""
    proposer = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, proposer)
    with harness["migrator"].begin() as connection:
        connection.execute(
            text("SELECT set_config('app.onboarding_payload_cleanup', 'true', true)")
        )
        connection.execute(
            text(
                "UPDATE onboarding.uploaded_files "
                "SET payload = NULL, payload_cleared_at = now() WHERE id = :id"
            ),
            {"id": upload.id},
        )
    with _session(harness["runtime"], CUSTOMER_A, proposer.user_id) as session:
        with pytest.raises(AppError) as excinfo:
            analyze_upload(
                session,
                proposer,
                customer_id=CUSTOMER_A,
                thread_id=thread_id,
                upload_id=upload.id,
                request=SuggestionRequest(),
                port=MockFieldSuggestionPort(),
            )
        assert excinfo.value.status_code in (409, 410)
        assert excinfo.value.code == "UPLOAD_PAYLOAD_CLEARED"


@db
def test_direct_select_under_app_returns_no_foreign_rows(
    harness: dict[str, Any],
) -> None:
    with harness["runtime"].connect() as connection:
        count = connection.execute(
            text("SELECT count(*) FROM onboarding.chat_threads")
        ).scalar_one()
    assert count == 0


@db
def test_foreign_thread_and_suggestion_are_not_found(harness: dict[str, Any]) -> None:
    proposer = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, proposer)
    with _session(harness["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = analyze_upload(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        session.commit()
    outsider = _identity(uuid.uuid4(), ("REVIEWER",), (CUSTOMER_B,))
    with _session(harness["runtime"], CUSTOMER_B) as session, pytest.raises(NotFoundError):
        get_suggestion(
            session,
            outsider,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
        )


@db
def test_agent_approval_is_forbidden_and_creates_no_revision(
    harness: dict[str, Any],
) -> None:
    proposer = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, proposer)
    with _session(harness["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = analyze_upload(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        session.commit()
    agent = _identity(AGENT_A, ("AGENT",), (CUSTOMER_A,))
    with (
        _session(harness["runtime"], CUSTOMER_A, agent.user_id) as session,
        pytest.raises(ForbiddenError),
    ):
        decide_suggestion(
            session,
            agent,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
            request=RevisionProposalRequest(
                suggestionId=suggestion.id,
                expectedRevisionId=suggestion.id,
                decision="ACCEPT",
            ),
        )
    with harness["migrator"].connect() as connection:
        count = connection.execute(
            text(
                "SELECT count(*) FROM onboarding.field_suggestions WHERE id = :id"
            ),
            {"id": suggestion.id},
        ).scalar_one()
    assert count == 1


@db
def test_self_review_is_forbidden(harness: dict[str, Any]) -> None:
    self_reviewer = _identity(
        SELF_REVIEW_A,
        ("ANALYST", "REVIEWER", "CUSTOMER_STEWARD"),
        (CUSTOMER_A,),
    )
    thread_id, _, upload = _prepare(harness, self_reviewer)
    with _session(harness["runtime"], CUSTOMER_A, self_reviewer.user_id) as session:
        suggestion = analyze_upload(
            session,
            self_reviewer,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        session.commit()
    with (
        _session(harness["runtime"], CUSTOMER_A, self_reviewer.user_id) as session,
        pytest.raises(ForbiddenError),
    ):
        decide_suggestion(
            session,
            self_reviewer,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
            request=RevisionProposalRequest(
                suggestionId=suggestion.id,
                expectedRevisionId=suggestion.id,
                decision="ACCEPT",
            ),
        )


@db
def test_human_accept_appends_inventory_and_declaration_revisions(
    harness: dict[str, Any],
) -> None:
    proposer = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    reviewer = _identity(REVIEWER_A, ("REVIEWER", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, proposer)
    with _session(harness["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = analyze_upload(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        session.commit()
    with _session(harness["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        outcome = decide_suggestion(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
            request=RevisionProposalRequest(
                suggestionId=suggestion.id,
                expectedRevisionId=suggestion.id,
                decision="ACCEPT",
                rationale="synthetic onboarding approved",
            ),
        )
        session.commit()
    assert outcome.status == "ACCEPTED"
    assert outcome.inventoryRevisionId is not None
    assert outcome.declarationRevisionId is not None
    assert outcome.inventoryDigest and len(outcome.inventoryDigest) == 64
    assert outcome.declarationDigest and len(outcome.declarationDigest) == 64
    with harness["migrator"].connect() as connection:
        inventory = connection.execute(
            text(
                "SELECT count(*) FROM customers.inventory_revisions "
                "WHERE customer_id = :customer"
            ),
            {"customer": CUSTOMER_A},
        ).scalar_one()
        declarations = connection.execute(
            text(
                "SELECT count(*) FROM m6.environment_declarations "
                "WHERE customer_id = :customer"
            ),
            {"customer": CUSTOMER_A},
        ).scalar_one()
        approvals = connection.execute(
            text(
                "SELECT count(*) FROM customers.revision_approvals "
                "WHERE customer_id = :customer AND entity_type = 'inventory' "
                "AND decision = 'APPROVED'"
            ),
            {"customer": CUSTOMER_A},
        ).scalar_one()
    assert inventory == 1
    assert declarations == 1
    assert approvals == 1
    with (
        _session(harness["runtime"], CUSTOMER_A, reviewer.user_id) as session,
        pytest.raises(ConflictError),
    ):
        decide_suggestion(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
            request=RevisionProposalRequest(
                suggestionId=suggestion.id,
                expectedRevisionId=suggestion.id,
                decision="REJECT",
            ),
        )


@db
def test_human_reject_appends_no_revisions(harness: dict[str, Any]) -> None:
    proposer = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    reviewer = _identity(REVIEWER_A, ("REVIEWER", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, proposer)
    with _session(harness["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = analyze_upload(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        session.commit()
    with _session(harness["runtime"], CUSTOMER_A, reviewer.user_id) as session:
        outcome = decide_suggestion(
            session,
            reviewer,
            customer_id=CUSTOMER_A,
            suggestion_id=suggestion.id,
            request=RevisionProposalRequest(
                suggestionId=suggestion.id,
                expectedRevisionId=suggestion.id,
                decision="REJECT",
                rationale="synthetic reject",
            ),
        )
        session.commit()
    assert outcome.status == "REJECTED"
    assert outcome.inventoryRevisionId is None
    assert outcome.declarationRevisionId is None

@db
def test_a_non_steward_cannot_propose_a_field_suggestion(
    harness: dict[str, Any],
) -> None:
    steward = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    analyst = _identity(PROPOSER_ANALYST_A, ("ANALYST",), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, steward)
    with (
        _session(harness["runtime"], CUSTOMER_A, analyst.user_id) as session,
        pytest.raises(ForbiddenError) as refused,
    ):
        analyze_upload(
            session,
            analyst,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
    assert "CUSTOMER_STEWARD" in refused.value.message


@db
def test_two_reviewers_cannot_append_two_decisions(
    harness: dict[str, Any],
) -> None:
    proposer = _identity(PROPOSER_A, ("ANALYST", "CUSTOMER_STEWARD"), (CUSTOMER_A,))
    thread_id, _, upload = _prepare(harness, proposer)
    with _session(harness["runtime"], CUSTOMER_A, proposer.user_id) as session:
        suggestion = analyze_upload(
            session,
            proposer,
            customer_id=CUSTOMER_A,
            thread_id=thread_id,
            upload_id=upload.id,
            request=SuggestionRequest(maskIps=True),
            port=MockFieldSuggestionPort(),
        )
        session.commit()

    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def reject(user_id: uuid.UUID) -> None:
        reviewer = _identity(
            user_id, ("REVIEWER", "CUSTOMER_STEWARD"), (CUSTOMER_A,)
        )
        with _session(harness["runtime"], CUSTOMER_A, user_id) as session:
            try:
                barrier.wait(timeout=10)
                decide_suggestion(
                    session,
                    reviewer,
                    customer_id=CUSTOMER_A,
                    suggestion_id=suggestion.id,
                    request=RevisionProposalRequest(
                        suggestionId=suggestion.id,
                        expectedRevisionId=suggestion.id,
                        decision="REJECT",
                        rationale="concurrent reject probe",
                    ),
                )
                session.commit()
                outcomes.append("ok")
            except ConflictError:
                session.rollback()
                outcomes.append("conflict")

    threads = [
        threading.Thread(target=reject, args=(REVIEWER_A,)),
        threading.Thread(target=reject, args=(REVIEWER_B,)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert sorted(outcomes) == ["conflict", "ok"]

    with harness["migrator"].connect() as connection:
        count = connection.execute(
            text(
                "SELECT count(*) FROM governance.audit_events "
                "WHERE customer_id = :customer AND object_type = 'field_suggestion' "
                "AND object_id = :suggestion "
                "AND action IN ('FIELD_SUGGESTION_ACCEPTED', "
                "'FIELD_SUGGESTION_REJECTED')"
            ),
            {"customer": CUSTOMER_A, "suggestion": suggestion.id},
        ).scalar_one()
    assert count == 1
