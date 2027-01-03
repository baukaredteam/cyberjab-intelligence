"""M15-02: closed domain contracts, the deterministic YAML snapshot and provider keys.

The three invariants the ticket fixes are: a closed Pydantic surface
(``extra="forbid"``), a byte-deterministic YAML snapshot built from pinned
revisions only, and a provider-key path that stores a ``vault://`` reference
and audits exactly ``{apiKeyRef, keyMask}`` -- never a derivative of the value.

Database cases for the SQL store are skipped when ``TEST_DATABASE_URL*`` is
unset; a skip is a truthful PARTIAL, never a pass.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import (
    ForbiddenError,
    ServiceUnavailableError,
    ValidationError,
)
from app.integrations.vault_writer import InMemoryVaultWriter, VaultWriteError
from app.modules.multiagent import keys, tool_schemas, yaml_snapshot
from app.modules.multiagent.contracts import (
    FORBIDDEN_LLM_FIELDS,
    SCHEMA_REFUSED,
    AgentProfileIn,
    LlmCandidateDraft,
    LlmSchemaRefused,
    ProviderKeyIn,
    parse_llm_candidate,
)
from app.modules.multiagent.keys import (
    KEY_MASK,
    audit_payload,
    key_ref_for_provider,
    provider_key_ref,
    validate_provider_key_ref,
    write_provider_key,
)
from app.modules.multiagent.yaml_snapshot import (
    PinnedInventory,
    PinnedPir,
    PinnedReport,
    render_yaml_snapshot,
)
from tests.m8_llm_spy import socket_guard

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0051"

ORG_A = uuid.UUID("00000000-0000-4000-8000-0000000b0a01")
ORG_B = uuid.UUID("00000000-0000-4000-8000-0000000b0b01")
ANALYST_A = uuid.UUID("00000000-0000-4000-8000-0000000bd1a1")
ANALYST_B = uuid.UUID("00000000-0000-4000-8000-0000000bd1b1")

REPORT_REV = uuid.UUID("00000000-0000-4000-8000-0000000000a1")
INVENTORY_REV = uuid.UUID("00000000-0000-4000-8000-0000000000a2")
INVENTORY_REV_2 = uuid.UUID("00000000-0000-4000-8000-0000000000a3")
PIR_REV = uuid.UUID("00000000-0000-4000-8000-0000000000a4")

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64
RAW_KEY = "sk-m15-CANARY-0123456789abcdef"

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set (PARTIAL)",
)


# --- fixtures ---------------------------------------------------------------


def _candidate(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "techniqueId": "T1059.001",
        "hypothesisClass": "FLAMES",
        "statement": "S" * 60,
        "quoteSpans": ["a quoted sentence from the pinned report"],
        "requiredLogSourceTypes": ["process_creation"],
        "requiredFieldNames": ["CommandLine"],
        "able": {"behavior": "B" * 10, "evidenceToLookFor": "E" * 10},
        "why": "W" * 100,
        "discriminator": {
            "code": "PROCESS_ANCESTRY",
            "statement": "D" * 10,
            "quoteIndexes": [0],
        },
        "legitimateContrast": "L" * 30,
    }
    payload.update(overrides)
    return payload


def _report(**overrides: Any) -> PinnedReport:
    values: dict[str, Any] = {
        "revisionId": REPORT_REV,
        "digest": DIGEST_A,
        "version": 3,
        "logSourceTypes": ("process_creation", "network_connection"),
    }
    values.update(overrides)
    return PinnedReport(**values)


def _inventory(**overrides: Any) -> PinnedInventory:
    values: dict[str, Any] = {
        "revisionId": INVENTORY_REV,
        "digest": DIGEST_B,
        "version": 5,
        "logSourceTypes": ("process_creation",),
        "fieldNames": ("CommandLine", "ParentImage"),
    }
    values.update(overrides)
    return PinnedInventory(**values)


def _pir(**overrides: Any) -> PinnedPir:
    values: dict[str, Any] = {
        "revisionId": PIR_REV,
        "digest": DIGEST_C,
        "version": 2,
        "priorities": ("ransomware", "initial_access"),
    }
    values.update(overrides)
    return PinnedPir(**values)


class _RecordingStore:
    """In-memory ``ProviderKeyStore``; never touches a database."""

    def __init__(self) -> None:
        self.rows: dict[tuple[uuid.UUID, uuid.UUID, str], str] = {}

    def upsert(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
        api_key_ref: str,
    ) -> None:
        self.rows[(customer_id, user_id, provider_alias)] = api_key_ref

    def read_ref(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
    ) -> str | None:
        return self.rows.get((customer_id, user_id, provider_alias))


class _RecordingAudit:
    """In-memory ``ProviderKeyAuditSink``; stores only the two-field payload."""

    def __init__(self) -> None:
        self.payloads: list[dict[str, str]] = []
        self.actions: list[str] = []

    def append(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
        api_key_ref: str,
        key_mask: str,
        action: str,
    ) -> None:
        self.payloads.append(audit_payload(api_key_ref, key_mask))
        self.actions.append(action)


# --- AC1/AC5: the closed LLM candidate draft --------------------------------


def test_candidate_draft_accepts_a_valid_payload() -> None:
    draft = parse_llm_candidate(_candidate())
    assert draft.techniqueId == "T1059.001"
    assert draft.quoteSpans == ("a quoted sentence from the pinned report",)
    assert draft.why == "W" * 100
    assert draft.able.behavior == "B" * 10
    assert draft.discriminator.code == "PROCESS_ANCESTRY"
    assert draft.discriminator.quoteIndexes == (0,)


def test_candidate_draft_rejects_unknown_fields() -> None:
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(_candidate(unexpected="x"))


def test_candidate_draft_bounds_technique_id_and_quote_spans() -> None:
    assert LlmCandidateDraft.model_validate(_candidate(techniqueId="T1059")).techniqueId
    for bad in ("T123", "X1059", "T1059001", ""):
        with pytest.raises(PydanticValidationError):
            LlmCandidateDraft.model_validate(_candidate(techniqueId=bad))
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(_candidate(quoteSpans=[]))
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(_candidate(quoteSpans=["a", "b", "c", "d", "e", "f"]))


def test_candidate_draft_bounds_text_lengths() -> None:
    for bad in (
        {"statement": "short"},
        {"statement": "S" * 601},
        {"why": "W" * 79},
        {"why": "W" * 421},
        {"legitimateContrast": "L" * 19},
        {"able": {"behavior": "", "evidenceToLookFor": "E"}},
        {"able": {"behavior": "B", "evidenceToLookFor": "E" * 501}},
    ):
        with pytest.raises(PydanticValidationError):
            LlmCandidateDraft.model_validate(_candidate(**bad))


def test_discriminator_code_is_a_closed_list() -> None:
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(
            _candidate(discriminator={"code": "NOT_A_CODE", "statement": "D", "quoteIndexes": [0]})
        )
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(
            _candidate(
                discriminator={
                    "code": "PROCESS_ANCESTRY",
                    "statement": "D",
                    "quoteIndexes": [],
                }
            )
        )
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(
            _candidate(
                discriminator={
                    "code": "PROCESS_ANCESTRY",
                    "statement": "D",
                    "quoteIndexes": [0, 0],
                }
            )
        )
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(
            _candidate(
                discriminator={
                    "code": "PROCESS_ANCESTRY",
                    "statement": "D",
                    "quoteIndexes": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
                }
            )
        )


@pytest.mark.parametrize("field", sorted(FORBIDDEN_LLM_FIELDS))
def test_forbidden_llm_fields_are_schema_refused(field: str) -> None:
    payload = _candidate(**{field: "injected"})
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(payload)
    with pytest.raises(LlmSchemaRefused) as error:
        parse_llm_candidate(payload)
    assert error.value.reason_code == SCHEMA_REFUSED
    assert error.value.status_code == 422


def test_candidate_draft_has_no_groundedness_flag() -> None:
    """OQ-11: groundedness is computed by code, never asserted by the model (P2)."""
    assert "discriminatorIsQuoteGrounded" not in LlmCandidateDraft.model_fields
    payload = _candidate(discriminatorIsQuoteGrounded=True)
    with pytest.raises(PydanticValidationError):
        LlmCandidateDraft.model_validate(payload)
    with pytest.raises(LlmSchemaRefused) as error:
        parse_llm_candidate(payload)
    assert error.value.reason_code == SCHEMA_REFUSED
    assert error.value.status_code == 422


def test_candidate_draft_is_frozen() -> None:
    draft = parse_llm_candidate(_candidate())
    with pytest.raises(PydanticValidationError):
        draft.statement = "changed"  # type: ignore[misc]


# --- AC4: routingPolicy/memoryPolicy reject guardrail-forbidden keys ---------


def _profile(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "M15 synthetic profile",
        "definitionId": str(uuid.uuid4()),
        "definitionVersion": 1,
        "roleSpecialty": "threat_hunter",
        "providerAlias": "in_contour",
        "routingPolicy": {"maxAgents": 2},
        "memoryPolicy": {"scope": "TENANT_AGENT", "retainDays": 180},
    }
    payload.update(overrides)
    return payload


def test_agent_profile_accepts_a_clean_policy() -> None:
    profile = AgentProfileIn.model_validate(_profile())
    assert profile.roleSpecialty == "threat_hunter"
    assert profile.providerAlias == "in_contour"


@pytest.mark.parametrize(
    "forbidden", ["apiKey", "provider", "secret", "token", "password", "rawError"]
)
def test_agent_profile_rejects_forbidden_policy_keys(forbidden: str) -> None:
    with pytest.raises(PydanticValidationError):
        AgentProfileIn.model_validate(_profile(routingPolicy={forbidden: "x"}))
    with pytest.raises(PydanticValidationError):
        AgentProfileIn.model_validate(_profile(memoryPolicy={"nested": {forbidden: "x"}}))
    with pytest.raises(PydanticValidationError):
        AgentProfileIn.model_validate(_profile(routingPolicy={"list": [{forbidden: "x"}]}))


# --- AC2: the deterministic YAML snapshot -----------------------------------


def test_yaml_snapshot_is_byte_deterministic() -> None:
    with socket_guard():
        first = render_yaml_snapshot(
            customer_id=ORG_A, report=_report(), inventory=_inventory(), pir=_pir()
        )
        second = render_yaml_snapshot(
            customer_id=ORG_A, report=_report(), inventory=_inventory(), pir=_pir()
        )
    assert first.yaml == second.yaml
    assert first.digest == second.digest
    assert first.digest == hashlib.sha256(first.yaml.encode("utf-8")).hexdigest()
    assert first.customerId == ORG_A
    assert first.reportRevisionId == REPORT_REV
    assert first.inventoryRevisionId == INVENTORY_REV
    assert first.pirRevisionId == PIR_REV


def test_changing_a_pinned_revision_changes_the_digest() -> None:
    base = render_yaml_snapshot(
        customer_id=ORG_A, report=_report(), inventory=_inventory(), pir=_pir()
    )
    changed = render_yaml_snapshot(
        customer_id=ORG_A,
        report=_report(),
        inventory=_inventory(revisionId=INVENTORY_REV_2),
        pir=_pir(),
    )
    assert base.digest != changed.digest
    assert base.yaml != changed.yaml


def test_yaml_snapshot_carries_no_tenant_field() -> None:
    snapshot = render_yaml_snapshot(
        customer_id=ORG_A, report=_report(), inventory=_inventory(), pir=_pir()
    )
    for name in tool_schemas.TENANT_FIELD_NAMES:
        assert name not in snapshot.yaml


def test_yaml_snapshot_module_is_pure() -> None:
    source = inspect.getsource(yaml_snapshot)
    for forbidden in ("sqlalchemy", "urllib", "requests", "httpx", "app.modules.memory"):
        assert forbidden not in source
    assert "memory." not in source


def test_yaml_snapshot_is_frozen() -> None:
    snapshot = render_yaml_snapshot(
        customer_id=ORG_A, report=_report(), inventory=_inventory(), pir=_pir()
    )
    with pytest.raises(PydanticValidationError):
        snapshot.digest = DIGEST_A  # type: ignore[misc]


# --- AC3: provider keys ------------------------------------------------------


def test_provider_key_ref_shape_and_bounds() -> None:
    ref = provider_key_ref(ORG_A, ANALYST_A, "in_contour")
    assert ref == (
        f"vault://cyberjab/customers/{ORG_A}/analysts/{ANALYST_A}/in_contour-key"
    )
    assert len(ref) <= 200
    assert validate_provider_key_ref(ref) == ref
    for bad in (
        "https://vault/cyberjab/x",
        "vault://",
        f"vault://cyberjab/customers/{ORG_A}/analysts/{ANALYST_A}/wrong-suffix",
        f"vault://other/customers/{ORG_A}/analysts/{ANALYST_A}/in_contour-key",
        f"vault://cyberjab/{'a' * 201}",
    ):
        with pytest.raises(ValidationError):
            validate_provider_key_ref(bad)


def test_provider_key_dto_hides_the_value() -> None:
    body = ProviderKeyIn(providerAlias="openai", apiKey=RAW_KEY)
    assert body.apiKey.get_secret_value() == RAW_KEY
    assert RAW_KEY not in repr(body)
    assert RAW_KEY not in str(body.model_dump())
    assert RAW_KEY not in body.model_dump_json()
    assert body.model_dump(mode="json")["apiKey"] == "**********"
    with pytest.raises(PydanticValidationError):
        ProviderKeyIn.model_validate({"providerAlias": "openai", "apiKey": "short"})
    with pytest.raises(PydanticValidationError):
        ProviderKeyIn.model_validate(
            {"providerAlias": "openai", "apiKey": RAW_KEY, "extra": "x"}
        )
    with pytest.raises(PydanticValidationError):
        ProviderKeyIn.model_validate({"providerAlias": "not_a_provider", "apiKey": RAW_KEY})


def test_audit_payload_is_ref_and_mask_only() -> None:
    payload = audit_payload("vault://cyberjab/x", KEY_MASK)
    assert payload == {"apiKeyRef": "vault://cyberjab/x", "keyMask": KEY_MASK}
    assert set(payload) == {"apiKeyRef", "keyMask"}
    assert RAW_KEY not in json.dumps(payload)


def test_write_provider_key_writes_only_the_vault_ref_and_two_field_audit() -> None:
    store = _RecordingStore()
    audit = _RecordingAudit()
    vault = InMemoryVaultWriter()
    ref = provider_key_ref(ORG_A, ANALYST_A, "in_contour")
    with socket_guard():
        out = write_provider_key(
            store=store,
            audit=audit,
            vault=vault,
            customer_id=ORG_A,
            user_id=ANALYST_A,
            body=ProviderKeyIn(providerAlias="in_contour", apiKey=RAW_KEY),
        )
    assert vault.writes == [ref]
    assert vault.resolve(ref) == RAW_KEY
    assert store.rows == {(ORG_A, ANALYST_A, "in_contour"): ref}
    assert out.apiKeyRef == ref
    assert out.keyMask == KEY_MASK
    assert audit.actions == [keys.KEY_WRITTEN_ACTION]
    assert audit.payloads == [{"apiKeyRef": ref, "keyMask": KEY_MASK}]
    blob = json.dumps(audit.payloads) + repr(out) + out.model_dump_json() + repr(vault)
    assert RAW_KEY not in blob


def test_write_provider_key_scopes_the_ref_to_the_calling_analyst() -> None:
    store = _RecordingStore()
    audit = _RecordingAudit()
    write_provider_key(
        store=store,
        audit=audit,
        vault=InMemoryVaultWriter(),
        customer_id=ORG_A,
        user_id=ANALYST_B,
        body=ProviderKeyIn(providerAlias="openrouter", apiKey=RAW_KEY),
    )
    ref = provider_key_ref(ORG_A, ANALYST_B, "openrouter")
    assert store.rows == {(ORG_A, ANALYST_B, "openrouter"): ref}
    assert "analysts" in ref and str(ANALYST_B) in ref


def test_missing_provider_key_fails_closed_without_a_server_fallback() -> None:
    with pytest.raises(ForbiddenError) as error:
        key_ref_for_provider(
            store=_RecordingStore(),
            customer_id=ORG_A,
            user_id=ANALYST_A,
            provider_alias="in_contour",
        )
    assert error.value.status_code == 403


def test_a_stored_provider_key_resolves_to_its_ref() -> None:
    store = _RecordingStore()
    ref = provider_key_ref(ORG_A, ANALYST_A, "openai")
    store.upsert(
        customer_id=ORG_A,
        user_id=ANALYST_A,
        provider_alias="openai",
        api_key_ref=ref,
    )
    assert (
        key_ref_for_provider(
            store=store,
            customer_id=ORG_A,
            user_id=ANALYST_A,
            provider_alias="openai",
        )
        == ref
    )
    with pytest.raises(ForbiddenError):
        key_ref_for_provider(
            store=store,
            customer_id=ORG_A,
            user_id=ANALYST_A,
            provider_alias="anthropic",
        )


def test_a_failed_vault_write_leaves_no_row_and_no_audit() -> None:
    class _BrokenVault(InMemoryVaultWriter):
        def write(self, *, ref: str, value: str) -> None:
            raise VaultWriteError(ref, status=503)

    store = _RecordingStore()
    audit = _RecordingAudit()
    with pytest.raises(ServiceUnavailableError) as error:
        write_provider_key(
            store=store,
            audit=audit,
            vault=_BrokenVault(),
            customer_id=ORG_A,
            user_id=ANALYST_A,
            body=ProviderKeyIn(providerAlias="in_contour", apiKey=RAW_KEY),
        )
    assert store.rows == {}
    assert audit.payloads == []
    assert RAW_KEY not in str(error.value)


# --- AC6: the LLM surface is tenant-free ------------------------------------


def test_llm_surface_has_no_tenant_field() -> None:
    tool_schemas.assert_llm_surface_tenant_free()
    models = tool_schemas.iter_llm_facing_models()
    assert LlmCandidateDraft in models
    for model in models:
        for name in model.model_fields:
            assert name not in tool_schemas.TENANT_FIELD_NAMES
    schema = json.dumps(tool_schemas.llm_surface_json_schema(), sort_keys=True)
    for name in tool_schemas.TENANT_FIELD_NAMES:
        assert f'"{name}"' not in schema


def test_llm_tool_names_are_the_read_only_set() -> None:
    assert set(tool_schemas.TOOL_NAMES) == {
        "extract_ttps",
        "map_to_attck",
        "check_telemetry_coverage",
        "draft_aql",
        "find_chokepoints",
    }


@pytest.mark.parametrize("field", sorted(tool_schemas.TENANT_FIELD_NAMES))
def test_llm_payload_with_a_tenant_field_is_schema_refused(field: str) -> None:
    with pytest.raises(LlmSchemaRefused) as error:
        parse_llm_candidate(_candidate(**{field: str(ORG_B)}))
    assert error.value.reason_code == SCHEMA_REFUSED
    assert error.value.status_code == 422


# --- database: the SQL store round-trips inside the caller's scope ----------


# The two append-only tables this ticket writes to reject DELETE through an
# immutable trigger, so the synthetic rows come out only with the guard off for
# one transaction -- the pattern ``tests/sql/0049_multiagent_cleanup.sql`` uses.
_GUARDED_TABLES: tuple[tuple[str, str], ...] = (
    ("multiagent.provider_keys", "trg_multiagent_provider_keys_immutable"),
    ("governance.audit_events", "trg_governance_audit_events_immutable"),
)


@contextmanager
def _guards_disabled(engine: Any) -> Iterator[Any]:
    """Run one transaction with the append-only guards off, then restore them.

    ``ENABLE TRIGGER`` is refused while FK trigger events from the deletes are
    still pending, so the restore runs in a fresh transaction.
    """
    from sqlalchemy import text

    try:
        with engine.begin() as connection:
            for table, trigger in _GUARDED_TABLES:
                connection.execute(
                    text(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
                )
            yield connection
    finally:
        with engine.begin() as connection:
            for table, trigger in _GUARDED_TABLES:
                connection.execute(
                    text(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")
                )


def _delete_scoped_rows(connection: Any) -> None:
    """Remove only the fixed M15-02 UUID family, children before parents."""
    from sqlalchemy import text

    connection.execute(
        text("DELETE FROM governance.audit_events WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM multiagent.provider_keys WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM identity.customer_access WHERE customer_id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )
    connection.execute(
        text("DELETE FROM identity.user_roles WHERE user_id IN (:a, :b)"),
        {"a": ANALYST_A, "b": ANALYST_B},
    )
    connection.execute(
        text("DELETE FROM identity.users WHERE id IN (:a, :b)"),
        {"a": ANALYST_A, "b": ANALYST_B},
    )
    connection.execute(
        text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
        {"a": ORG_A, "b": ORG_B},
    )


def _sql_store_harness() -> tuple[Any, Any]:
    from sqlalchemy import create_engine, text

    assert MIGRATOR_URL and RUNTIME_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    with _guards_disabled(migrator) as connection:
        version = str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )
        assert version == HEAD_REVISION, "0051 must be the head"
        _delete_scoped_rows(connection)
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M15-02 keys tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'M15-02 keys tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar')"
            ),
            {"a": ORG_A, "b": ORG_B},
        )
        for user in (ANALYST_A, ANALYST_B):
            email = f"m15k-{user.hex[-8:]}@test.local"
            connection.execute(
                text(
                    "INSERT INTO identity.users (id, email, display_name) "
                    "VALUES (:id, :email, :email) ON CONFLICT DO NOTHING"
                ),
                {"id": user, "email": email},
            )
            connection.execute(
                text(
                    "INSERT INTO identity.user_roles (user_id, role_name) "
                    "VALUES (:id, 'ANALYST') ON CONFLICT DO NOTHING"
                ),
                {"id": user},
            )
        connection.execute(
            text(
                "INSERT INTO identity.customer_access (user_id, customer_id, access_level) "
                "VALUES (:a, :org, 'write'), (:b, :org, 'write') ON CONFLICT DO NOTHING"
            ),
            {"a": ANALYST_A, "b": ANALYST_B, "org": ORG_A},
        )
    return migrator, runtime


def _teardown_scoped_rows(migrator: Any) -> None:
    with _guards_disabled(migrator) as connection:
        _delete_scoped_rows(connection)


def _scoped_session(runtime: Any, *, customer: uuid.UUID, user: uuid.UUID) -> Any:
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    session = Session(runtime)
    session.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )
    session.execute(
        text("SELECT set_config('app.user_id', :user, true)"),
        {"user": str(user)},
    )
    return session


@db
def test_sql_store_round_trips_inside_the_callers_scope() -> None:
    migrator, runtime = _sql_store_harness()
    try:
        ref = provider_key_ref(ORG_A, ANALYST_A, "in_contour")
        owner = keys.SqlProviderKeyStore(
            _scoped_session(runtime, customer=ORG_A, user=ANALYST_A)
        )
        try:
            owner.upsert(
                customer_id=ORG_A,
                user_id=ANALYST_A,
                provider_alias="in_contour",
                api_key_ref=ref,
            )
            assert (
                owner.read_ref(
                    customer_id=ORG_A,
                    user_id=ANALYST_A,
                    provider_alias="in_contour",
                )
                == ref
            )
            owner.session.commit()
        finally:
            owner.session.close()

        # A different analyst in the same tenant reads the definer projection:
        # it pins app.current_user_id(), so another analyst's ref is invisible.
        foreign = keys.SqlProviderKeyStore(
            _scoped_session(runtime, customer=ORG_A, user=ANALYST_B)
        )
        try:
            assert (
                foreign.read_ref(
                    customer_id=ORG_A,
                    user_id=ANALYST_A,
                    provider_alias="in_contour",
                )
                is None
            )
        finally:
            foreign.session.close()
    finally:
        _teardown_scoped_rows(migrator)
        runtime.dispose()
        migrator.dispose()


@db
def test_sql_provider_key_write_audits_ref_and_mask_only() -> None:
    migrator, runtime = _sql_store_harness()
    try:
        session = _scoped_session(runtime, customer=ORG_A, user=ANALYST_A)
        vault = InMemoryVaultWriter()
        try:
            result = write_provider_key(
                store=keys.SqlProviderKeyStore(session),
                audit=keys.SqlProviderKeyAuditSink(session, actor_id=ANALYST_A),
                vault=vault,
                customer_id=ORG_A,
                user_id=ANALYST_A,
                body=ProviderKeyIn(providerAlias="in_contour", apiKey=RAW_KEY),
            )
            session.commit()
        finally:
            session.close()

        ref = provider_key_ref(ORG_A, ANALYST_A, "in_contour")
        assert result.apiKeyRef == ref
        assert result.keyMask == KEY_MASK
        # The raw value reached the Vault port, never the database.
        assert vault.writes == [ref]

        from sqlalchemy import text

        with migrator.begin() as connection:
            stored = connection.execute(
                text(
                    "SELECT api_key_ref, key_mask FROM multiagent.provider_keys "
                    "WHERE customer_id = :c AND user_id = :u AND provider_alias = :p"
                ),
                {"c": ORG_A, "u": ANALYST_A, "p": "in_contour"},
            ).one()
            payloads = (
                connection.execute(
                    text(
                        "SELECT payload FROM governance.audit_events "
                        "WHERE customer_id = :c AND action = :a"
                    ),
                    {"c": ORG_A, "a": keys.KEY_WRITTEN_ACTION},
                )
                .scalars()
                .all()
            )
        assert stored == (ref, KEY_MASK)
        # The audit row is exactly {apiKeyRef, keyMask}: no derivative of the value.
        assert len(payloads) == 1
        assert payloads[0] == {"apiKeyRef": ref, "keyMask": KEY_MASK}
        assert RAW_KEY not in json.dumps(payloads[0])
    finally:
        _teardown_scoped_rows(migrator)
        runtime.dispose()
        migrator.dispose()
