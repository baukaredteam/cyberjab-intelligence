"""M6-R4-B: deterministic environment check against synthetic requirements.

The table-driven cases are pure: `EnvironmentCheck` is a snapshot built from an
already-loaded catalog and the head declaration, so `evaluate` performs no I/O
and opens no socket. The integration cases seed the synthetic catalog under the
migrator role and read it back only through `m6.authorized_requirements()`.
"""

from __future__ import annotations

import ast
import os
import socket
import subprocess
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.core.errors import ValidationError as AppValidationError
from app.modules.customers.environment import (
    DeclarationSummaryOut,
    EnvironmentDeclarationIn,
    commit_environment_declaration,
    parse_environment_declaration,
)
from app.modules.hunting.environment_check import (
    EnvironmentCheck,
    EnvironmentGap,
    EnvironmentResult,
    EnvironmentResultPort,
)
from app.modules.hunting.technique_requirements import (
    SYNTHETIC_REQUIREMENTS,
    load_requirements,
    seed_synthetic_requirements,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "environments"
MODULES = Path(__file__).resolve().parents[1] / "app" / "modules" / "hunting"
BACKEND_DIR = Path(__file__).resolve().parents[1]
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
HEAD_REVISION = "0034"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-00000006b0a1")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-00000006b0b1")
DIGEST = "a" * 64

FORBIDDEN_IMPORT_ROOTS = (
    "socket",
    "http",
    "urllib",
    "httpx",
    "requests",
    "openai",
    "anthropic",
    "app.integrations",
    "app.operations",
)

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _head(
    *,
    digest: str = DIGEST,
    source_names: Sequence[str] = ("endpoint-telemetry", "identity-events"),
    field_names: Sequence[str] = (
        "process_name",
        "command_line",
        "user_name",
        "source_ip",
    ),
) -> DeclarationSummaryOut:
    return DeclarationSummaryOut(
        id=uuid.UUID("00000000-0000-4000-8000-00000006b0f1"),
        customerId=CUSTOMER_A,
        revisionNo=1,
        declarationDigest=digest,
        sourceNames=list(source_names),
        fieldNames=list(field_names),
        createdAt=datetime(2026, 12, 9, tzinfo=UTC),
    )


def _check(*, head: DeclarationSummaryOut | None) -> EnvironmentCheck:
    return EnvironmentCheck(
        requirements={item.techniqueId: item for item in SYNTHETIC_REQUIREMENTS},
        head=head,
    )


# --- pure outcomes: sorted, named gaps (AC-02) -----------------------------


@pytest.mark.parametrize(
    ("technique_id", "expected_status", "expected_gaps"),
    [
        ("T9101", "READY", []),
        ("T9102", "BLOCKED_TELEMETRY", [("MISSING_FIELD", "mfa_result")]),
        (
            "T9103",
            "BLOCKED_TELEMETRY",
            [
                ("MISSING_FIELD", "a-field"),
                ("MISSING_FIELD", "z-field"),
                ("MISSING_SOURCE", "a-source"),
                ("MISSING_SOURCE", "z-source"),
            ],
        ),
        ("T9999", "BLOCKED_TELEMETRY", [("UNKNOWN_TECHNIQUE", "T9999")]),
    ],
)
def test_table_driven_outcomes_and_gap_order(
    technique_id: str,
    expected_status: str,
    expected_gaps: list[tuple[str, str]],
) -> None:
    result = _check(head=_head()).evaluate(technique_id, DIGEST)
    assert result.status == expected_status
    assert [(gap.kind, gap.name) for gap in result.gaps] == expected_gaps
    assert result.declarationDigest == DIGEST
    assert result.techniqueId == technique_id


def test_undeclared_environment_is_blocked_not_ready() -> None:
    result = _check(head=None).evaluate("T9101", DIGEST)
    assert result.status == "BLOCKED_TELEMETRY"
    assert [gap.model_dump() for gap in result.gaps] == [
        {"kind": "STALE_DECLARATION", "name": DIGEST}
    ]


def test_superseded_digest_is_a_conflict() -> None:
    check = _check(head=_head(digest="b" * 64))
    with pytest.raises(ConflictError) as error:
        check.evaluate("T9101", DIGEST)
    assert error.value.status_code == 409


@pytest.mark.parametrize("technique_id", ["", "T" * 65])
def test_out_of_bounds_technique_id_is_a_client_error(technique_id: str) -> None:
    with pytest.raises(AppValidationError) as error:
        _check(head=_head()).evaluate(technique_id, DIGEST)
    assert error.value.status_code == 422


@pytest.mark.parametrize("digest", ["", "a" * 63, "A" * 64, "z" * 64])
def test_malformed_declaration_digest_is_a_client_error(digest: str) -> None:
    with pytest.raises(AppValidationError) as error:
        _check(head=_head()).evaluate("T9101", digest)
    assert error.value.status_code == 422


def test_result_and_gap_forbid_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        EnvironmentResult.model_validate(
            {
                "status": "READY",
                "gaps": [],
                "declarationDigest": DIGEST,
                "techniqueId": "T9101",
                "providerName": "x",
            }
        )
    with pytest.raises(ValidationError):
        EnvironmentGap.model_validate(
            {"kind": "MISSING_SOURCE", "name": "x", "provider": "y"}
        )
    with pytest.raises(ValidationError):
        EnvironmentGap.model_validate({"kind": "PROVIDER_ERROR", "name": "x"})


def test_check_satisfies_the_frozen_environment_port() -> None:
    port: EnvironmentResultPort = _check(head=_head())
    assert port.evaluate("T9101", DIGEST).status == "READY"


def _fail_egress(*args: object, **kwargs: object) -> None:
    raise AssertionError(f"the environment check attempted network I/O: {args!r}")


def test_evaluate_is_deterministic_and_socket_free(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(socket, "socket", _fail_egress)
    monkeypatch.setattr(socket, "create_connection", _fail_egress)
    monkeypatch.setattr(httpx.Client, "send", _fail_egress)
    monkeypatch.setattr(httpx.AsyncClient, "send", _fail_egress)

    check = _check(head=_head())
    first = check.evaluate("T9103", DIGEST)
    second = check.evaluate("T9103", DIGEST)
    assert first.model_dump() == second.model_dump()
    assert first.status == "BLOCKED_TELEMETRY"


def test_modules_carry_no_network_or_provider_imports() -> None:
    for name in ("environment_check", "technique_requirements"):
        tree = ast.parse((MODULES / f"{name}.py").read_text(encoding="utf-8"))
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imports.add(node.module)
        hits = sorted(
            module
            for module in imports
            for root in FORBIDDEN_IMPORT_ROOTS
            if module == root or module.startswith(f"{root}.")
        )
        assert not hits, f"{name} imports network/provider code: {hits}"


# --- database: synthetic seed, head declaration and conflicts (AC-02) ------


def _alembic(*arguments: str) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    return subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def runtime_engine() -> Iterator[Engine]:
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def migrated(migrator_engine: Engine) -> Iterator[Engine]:
    if _version(migrator_engine) != HEAD_REVISION:
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    yield migrator_engine


def _delete_seeded_requirements(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE m6.technique_requirements DISABLE TRIGGER "
                "trg_m6_technique_requirements_immutable"
            )
        )
        connection.execute(
            text(
                "DELETE FROM m6.technique_requirements "
                "WHERE technique_id = ANY(CAST(:ids AS text[]))"
            ),
            {"ids": [item.techniqueId for item in SYNTHETIC_REQUIREMENTS]},
        )
        connection.execute(
            text(
                "ALTER TABLE m6.technique_requirements ENABLE TRIGGER "
                "trg_m6_technique_requirements_immutable"
            )
        )


@pytest.fixture
def synthetic_catalog(migrator_engine: Engine) -> Iterator[int]:
    with Session(bind=migrator_engine) as session:
        created = seed_synthetic_requirements(session)
        session.commit()
    yield created
    _delete_seeded_requirements(migrator_engine)


@pytest.fixture
def tenants(migrated: Engine) -> Iterator[dict[str, Any]]:
    with migrated.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M6-R4-B tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'M6-R4-B tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
    yield {"a": CUSTOMER_A, "b": CUSTOMER_B}
    _purge(migrated)


def _purge(engine: Engine) -> None:
    with engine.begin() as connection:
        if (
            connection.execute(
                text("SELECT to_regclass('m6.environment_declarations')")
            ).scalar_one()
            is not None
        ):
            for table in (
                "m6.generation_runs",
                "m6.hypothesis_proposals",
                "m6.environment_declarations",
            ):
                connection.execute(
                    text(
                        f"ALTER TABLE {table} DISABLE TRIGGER "
                        f"trg_{table.replace('.', '_')}_immutable"
                    )
                )
            for table in (
                "m6.generation_runs",
                "m6.hypothesis_proposals",
                "m6.environment_declarations",
            ):
                connection.execute(
                    text(f"DELETE FROM {table} WHERE customer_id IN (:a, :b)"),
                    {"a": CUSTOMER_A, "b": CUSTOMER_B},
                )
            for table in (
                "m6.generation_runs",
                "m6.hypothesis_proposals",
                "m6.environment_declarations",
            ):
                connection.execute(
                    text(
                        f"ALTER TABLE {table} ENABLE TRIGGER "
                        f"trg_{table.replace('.', '_')}_immutable"
                    )
                )
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id IN (:a, :b)"),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )


def _commit(
    engine: Engine,
    *,
    customer_id: uuid.UUID,
    allowed: Sequence[uuid.UUID],
    declaration: EnvironmentDeclarationIn,
) -> Any:
    with Session(bind=engine) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": ",".join(str(item) for item in allowed)},
        )
        outcome = commit_environment_declaration(
            session,
            customer_id=customer_id,
            allowed_customer_ids=allowed,
            declaration=declaration,
        )
        session.commit()
    return outcome


def _check_from_session(engine: Engine, customer_id: uuid.UUID) -> EnvironmentCheck:
    with Session(bind=engine) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(customer_id)},
        )
        return EnvironmentCheck.from_session(
            session, customer_id=customer_id, allowed_customer_ids=[customer_id]
        )


@db
def test_synthetic_seed_is_idempotent(
    synthetic_catalog: int, migrator_engine: Engine
) -> None:
    assert synthetic_catalog == len(SYNTHETIC_REQUIREMENTS)
    with Session(bind=migrator_engine) as session:
        assert seed_synthetic_requirements(session) == 0
        session.commit()


@db
def test_catalog_reads_through_the_definer_projection(
    synthetic_catalog: int, runtime_engine: Engine
) -> None:
    with Session(bind=runtime_engine) as session:
        catalog = load_requirements(session)
    assert {item.techniqueId for item in SYNTHETIC_REQUIREMENTS} <= set(catalog)
    ready = catalog["T9101"]
    assert ready.requiredSources == ["endpoint-telemetry"]
    assert ready.requiredFields == ["process_name", "command_line"]


@db
def test_ready_blocked_and_stale_against_the_real_head(
    migrated: Engine, tenants: dict[str, Any], synthetic_catalog: int
) -> None:
    raw = (FIXTURES / "m6r4_synthetic_environment_valid.yaml").read_bytes()
    declaration = parse_environment_declaration(raw)
    first = _commit(
        migrated,
        customer_id=tenants["a"],
        allowed=[tenants["a"]],
        declaration=declaration,
    )
    digest = first.summary.declarationDigest

    ready_check = _check_from_session(migrated, tenants["a"])
    assert ready_check.evaluate("T9101", digest).status == "READY"
    blocked = ready_check.evaluate("T9102", digest)
    assert blocked.status == "BLOCKED_TELEMETRY"
    assert [(gap.kind, gap.name) for gap in blocked.gaps] == [
        ("MISSING_FIELD", "mfa_result")
    ]

    corrected = declaration.model_copy(update={"provenance": "corrected"})
    second = _commit(
        migrated,
        customer_id=tenants["a"],
        allowed=[tenants["a"]],
        declaration=corrected,
    )
    assert second.summary.declarationDigest != digest

    stale_check = _check_from_session(migrated, tenants["a"])
    with pytest.raises(ConflictError) as error:
        stale_check.evaluate("T9101", digest)
    assert error.value.status_code == 409
    assert (
        stale_check.evaluate("T9101", second.summary.declarationDigest).status
        == "READY"
    )


@db
def test_foreign_customer_is_not_found(
    migrated: Engine, tenants: dict[str, Any], synthetic_catalog: int
) -> None:
    with Session(bind=migrated) as session, pytest.raises(NotFoundError) as error:
        EnvironmentCheck.from_session(
            session, customer_id=tenants["b"], allowed_customer_ids=[tenants["a"]]
        )
    assert error.value.status_code == 404
