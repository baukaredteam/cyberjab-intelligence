"""M6-R4-A: bounded ADEF declarations, digest stability and append-only revisions.

The parser tests need no database. The revision tests run against the real test
database at head 0034; they are skipped when the test database URLs are unset.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.core.parsing import BoundedParseError
from app.modules.customers.environment import (
    DECLARATION_VERSION,
    UNSAFE_TEXT_MARKERS,
    DeclarationParseError,
    EnvironmentDeclarationIn,
    commit_environment_declaration,
    declaration_digest,
    declaration_scope_key,
    get_declaration_summary,
    latest_declaration,
    parse_environment_declaration,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "environments"
RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BACKEND_DIR = Path(__file__).resolve().parents[1]
HEAD_REVISION = "0038"

CUSTOMER_A = uuid.UUID("00000000-0000-4000-8000-00000006a0a1")
CUSTOMER_B = uuid.UUID("00000000-0000-4000-8000-00000006a0b1")

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)


def _valid_bytes() -> bytes:
    return (FIXTURES / "m6r4_synthetic_environment_valid.yaml").read_bytes()


def _declaration() -> EnvironmentDeclarationIn:
    return parse_environment_declaration(_valid_bytes())


def _variant(command_line_alias: str) -> EnvironmentDeclarationIn:
    data = json.loads(
        json.dumps(
            {
                "version": DECLARATION_VERSION,
                "provenance": "declared",
                "sources": [
                    {
                        "name": "endpoint-telemetry",
                        "scope": "edr-endpoint",
                        "fields": ["process_name"],
                    }
                ],
                "fields": [
                    {
                        "name": "process_name",
                        "type": "text",
                        "aliases": [command_line_alias, "image"],
                        "values": [],
                    }
                ],
            }
        )
    )
    return EnvironmentDeclarationIn.model_validate(data)


# --- parser: bounded ADEF subset (AC-01) -----------------------------------


def test_valid_declaration_parses_and_aliases_are_field_synonyms() -> None:
    declaration = _declaration()
    assert declaration.version == 1
    assert [source.name for source in declaration.sources] == [
        "endpoint-telemetry",
        "identity-events",
    ]
    # `fields[].aliases` is a synonym list, not a YAML anchor/alias node.
    process_name = next(
        field for field in declaration.fields if field.name == "process_name"
    )
    assert process_name.aliases == ["image", "executable"]
    assert declaration.provenance == "declared"


def test_oversize_fixture_is_rejected_at_the_size_limit() -> None:
    raw = (FIXTURES / "m6r4_synthetic_environment_oversize.yaml").read_bytes()
    with pytest.raises(DeclarationParseError) as error:
        parse_environment_declaration(raw)
    assert error.value.code == "SIZE_LIMIT"
    assert isinstance(error.value, BoundedParseError)


def test_depth_over_the_limit_is_rejected() -> None:
    document = "version: 1\n" + "".join(
        f"{'  ' * index}k{index}:\n" for index in range(25)
    )
    with pytest.raises(DeclarationParseError) as error:
        parse_environment_declaration(document.encode())
    assert error.value.code == "DEPTH_LIMIT"


def test_key_count_over_the_limit_is_rejected() -> None:
    document = "version: 1\n" + "".join(f"k{index}: 1\n" for index in range(10_001))
    with pytest.raises(DeclarationParseError) as error:
        parse_environment_declaration(document.encode())
    assert error.value.code == "KEY_LIMIT"


def test_node_bomb_is_rejected_within_the_budget() -> None:
    document = "version: 1\nsources: [" + ", ".join(["x"] * 30_000) + "]\n"
    with pytest.raises(DeclarationParseError) as error:
        parse_environment_declaration(document.encode())
    assert error.value.code == "SIZE_LIMIT"


def test_yaml_anchor_alias_fixture_is_rejected() -> None:
    raw = (FIXTURES / "m6r4_synthetic_environment_aliased.yaml").read_bytes()
    with pytest.raises(DeclarationParseError) as error:
        parse_environment_declaration(raw)
    assert error.value.code == "YAML_ALIAS"


def test_duplicate_key_fixture_is_rejected() -> None:
    raw = (FIXTURES / "m6r4_synthetic_environment_duplicate.yaml").read_bytes()
    with pytest.raises(DeclarationParseError) as error:
        parse_environment_declaration(raw)
    assert error.value.code == "DUPLICATE_KEY"


def test_unsafe_text_markers_are_exactly_the_importing_markers() -> None:
    assert len(UNSAFE_TEXT_MARKERS) == 8


@pytest.mark.parametrize("marker", UNSAFE_TEXT_MARKERS)
def test_unsafe_text_marker_is_rejected(marker: str) -> None:
    document = (
        "version: 1\n"
        "sources:\n"
        "  - name: endpoint-telemetry\n"
        "    scope: edr-endpoint\n"
        "    fields: [process_name]\n"
        "fields:\n"
        "  - name: process_name\n"
        "    type: text\n"
        "    aliases: [" + json.dumps(marker) + "]\n"
    )
    with pytest.raises(DeclarationParseError) as error:
        parse_environment_declaration(document.encode())
    assert error.value.code == "UNSAFE_TEXT"


def test_digest_is_stable_under_key_and_list_permutation() -> None:
    original = _declaration()
    data: dict[str, Any] = yaml.safe_load(_valid_bytes())
    data["fields"] = list(reversed(data["fields"]))
    data["sources"] = list(reversed(data["sources"]))
    data["fields"] = [
        {**field, "aliases": list(reversed(field["aliases"]))}
        for field in data["fields"]
    ]
    permuted = parse_environment_declaration(
        yaml.safe_dump(data, sort_keys=True).encode()
    )
    assert declaration_digest(original) == declaration_digest(permuted)
    assert len(declaration_digest(original)) == 64


def test_provider_shaped_keys_are_refused() -> None:
    data: dict[str, Any] = yaml.safe_load(_valid_bytes())
    for key in ("provider", "providerName", "protocol", "spend", "rawError"):
        with pytest.raises(ValidationError):
            EnvironmentDeclarationIn.model_validate({**data, key: "x"})


def test_closed_field_type_and_undeclared_source_field_are_refused() -> None:
    data: dict[str, Any] = yaml.safe_load(_valid_bytes())
    unknown_type = json.loads(json.dumps(data))
    unknown_type["fields"][0]["type"] = "ip"
    with pytest.raises(ValidationError):
        EnvironmentDeclarationIn.model_validate(unknown_type)

    undeclared = json.loads(json.dumps(data))
    undeclared["sources"][0]["fields"].append("not_declared")
    with pytest.raises(ValidationError):
        EnvironmentDeclarationIn.model_validate(undeclared)


def test_declaration_scope_key_is_server_derived() -> None:
    assert declaration_scope_key(CUSTOMER_A) == f"customer:{CUSTOMER_A}"
    data: dict[str, Any] = yaml.safe_load(_valid_bytes())
    assert "scope_key" not in data
    assert "scopeKey" not in data


# --- database: revisions, scope and append-only storage (AC-01, AC-05) ----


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


@pytest.fixture
def tenants(migrated: Engine) -> Iterator[dict[str, Any]]:
    assert MIGRATOR_URL
    engine = migrated
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:a, 'M6-R4-A tenant A', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar'), "
                "(:b, 'M6-R4-A tenant B', 'aviation', ARRAY['Kazakhstan'], "
                "ARRAY['synthetic'], 'qradar') ON CONFLICT DO NOTHING"
            ),
            {"a": CUSTOMER_A, "b": CUSTOMER_B},
        )
    yield {"a": CUSTOMER_A, "b": CUSTOMER_B}
    _purge(engine)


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
            connection.execute(
                text(
                    "DELETE FROM m6.generation_runs "
                    "WHERE customer_id IN (:a, :b)"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text(
                    "DELETE FROM m6.hypothesis_proposals "
                    "WHERE customer_id IN (:a, :b)"
                ),
                {"a": CUSTOMER_A, "b": CUSTOMER_B},
            )
            connection.execute(
                text(
                    "DELETE FROM m6.environment_declarations "
                    "WHERE customer_id IN (:a, :b)"
                ),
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
    expected_revision: int | None = None,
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
            expected_revision=expected_revision,
        )
        session.commit()
    return outcome


def _sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None) or getattr(
        error.orig, "pgcode", None
    )


@db
def test_the_migration_head_is_the_current_chain(migrated: Engine) -> None:
    assert _version(migrated) == "0038"


@db
def test_first_revision_is_appended_and_a_repeat_is_idempotent(
    migrated: Engine, tenants: dict[str, Any]
) -> None:
    declaration = _declaration()
    first = _commit(
        migrated, customer_id=tenants["a"], allowed=[tenants["a"]], declaration=declaration
    )
    assert first.created is True
    assert first.summary.revisionNo == 1
    assert first.summary.customerId == tenants["a"]
    assert len(first.summary.declarationDigest) == 64

    repeat = _commit(
        migrated, customer_id=tenants["a"], allowed=[tenants["a"]], declaration=declaration
    )
    assert repeat.created is False
    assert repeat.summary.id == first.summary.id

    with migrated.connect() as connection:
        count = connection.execute(
            text(
                "SELECT count(*) FROM m6.environment_declarations "
                "WHERE customer_id = :customer"
            ),
            {"customer": tenants["a"]},
        ).scalar_one()
    assert count == 1


@db
def test_changed_declaration_appends_the_next_revision(
    migrated: Engine, tenants: dict[str, Any]
) -> None:
    first = _commit(
        migrated,
        customer_id=tenants["a"],
        allowed=[tenants["a"]],
        declaration=_variant("cmdline"),
    )
    second = _commit(
        migrated,
        customer_id=tenants["a"],
        allowed=[tenants["a"]],
        declaration=_variant("command"),
    )
    assert first.summary.revisionNo == 1
    assert second.created is True
    assert second.summary.revisionNo == 2
    assert second.summary.declarationDigest != first.summary.declarationDigest


@db
def test_stale_expected_revision_is_a_conflict(
    migrated: Engine, tenants: dict[str, Any]
) -> None:
    _commit(
        migrated,
        customer_id=tenants["a"],
        allowed=[tenants["a"]],
        declaration=_variant("first"),
    )
    with pytest.raises(ConflictError) as error:
        _commit(
            migrated,
            customer_id=tenants["a"],
            allowed=[tenants["a"]],
            declaration=_variant("second"),
            expected_revision=0,
        )
    assert error.value.status_code == 409


@db
def test_foreign_customer_is_not_found(
    migrated: Engine, tenants: dict[str, Any]
) -> None:
    with pytest.raises(NotFoundError) as error:
        _commit(
            migrated,
            customer_id=tenants["b"],
            allowed=[tenants["a"]],
            declaration=_declaration(),
        )
    assert error.value.status_code == 404


@db
def test_foreign_revision_summary_is_not_found(
    migrated: Engine, tenants: dict[str, Any]
) -> None:
    first = _commit(
        migrated, customer_id=tenants["a"], allowed=[tenants["a"]], declaration=_declaration()
    )
    with Session(bind=migrated) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(tenants["a"])},
        )
        found = get_declaration_summary(
            session,
            customer_id=tenants["a"],
            revision_id=first.summary.id,
            allowed_customer_ids=[tenants["a"]],
        )
        assert found.id == first.summary.id
        with pytest.raises(NotFoundError) as error:
            get_declaration_summary(
                session,
                customer_id=tenants["a"],
                revision_id=uuid.uuid4(),
                allowed_customer_ids=[tenants["a"]],
            )
        assert error.value.status_code == 404
        head = latest_declaration(
            session,
            customer_id=tenants["a"],
            allowed_customer_ids=[tenants["a"]],
        )
        assert head is not None
        assert head.id == first.summary.id


@db
def test_direct_select_under_app_is_denied(runtime_engine: Engine) -> None:
    with (
        pytest.raises(DBAPIError) as error,
        runtime_engine.connect() as connection,
    ):
        connection.execute(text("SELECT count(*) FROM m6.environment_declarations"))
    assert _sqlstate(error.value) == "42501"


@db
def test_append_only_rls_and_grants_are_exact(runtime_engine: Engine) -> None:
    with runtime_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT "
                " has_table_privilege('cyberjab_app', "
                "  'm6.environment_declarations', 'INSERT'),"
                " has_table_privilege('cyberjab_app', "
                "  'm6.environment_declarations', 'SELECT'),"
                " has_table_privilege('cyberjab_app', "
                "  'm6.hypothesis_proposals', 'INSERT'),"
                " has_table_privilege('cyberjab_app', "
                "  'm6.hypothesis_proposals', 'SELECT'),"
                " has_table_privilege('cyberjab_app', "
                "  'm6.generation_runs', 'INSERT'),"
                " has_table_privilege('cyberjab_app', "
                "  'm6.technique_requirements', 'INSERT')"
            )
        ).one()
        assert row[0] is True
        assert row[1] is False
        assert row[2] is True
        assert row[3] is False
        assert row[4] is True
        assert row[5] is False
        forced = connection.execute(
            text(
                "SELECT count(*) FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'm6' "
                "AND c.relname IN ('environment_declarations', "
                "  'technique_requirements', 'hypothesis_proposals', "
                "  'generation_runs') "
                "AND c.relrowsecurity AND c.relforcerowsecurity"
            )
        ).scalar_one()
    assert forced == 4


@db
def test_update_and_delete_under_app_are_denied(runtime_engine: Engine) -> None:
    for statement in (
        "UPDATE m6.environment_declarations SET revision_no = 99",
        "DELETE FROM m6.environment_declarations",
    ):
        with (
            pytest.raises(DBAPIError) as error,
            runtime_engine.begin() as connection,
        ):
            connection.execute(text(statement))
        assert _sqlstate(error.value) == "42501"


@db
def test_definer_projection_is_scope_bound(
    migrated: Engine, tenants: dict[str, Any]
) -> None:
    _commit(
        migrated, customer_id=tenants["a"], allowed=[tenants["a"]], declaration=_declaration()
    )
    _commit(
        migrated, customer_id=tenants["b"], allowed=[tenants["b"]], declaration=_declaration()
    )
    with Session(bind=migrated) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(tenants["a"])},
        )
        rows = session.execute(
            text(
                "SELECT customer_id FROM m6.authorized_declarations("
                "  CAST(:scope AS text), CAST(:ids AS uuid[]))"
            ),
            {
                "scope": declaration_scope_key(tenants["a"]),
                "ids": [tenants["a"]],
            },
        ).all()
    assert rows
    assert {row[0] for row in rows} == {tenants["a"]}


@db
def test_definer_projections_intersect_the_server_scope(
    migrated: Engine, tenants: dict[str, Any]
) -> None:
    first_a = _commit(
        migrated,
        customer_id=tenants["a"],
        allowed=[tenants["a"]],
        declaration=_declaration(),
    )
    first_b = _commit(
        migrated,
        customer_id=tenants["b"],
        allowed=[tenants["b"]],
        declaration=_declaration(),
    )
    tenant_seed = (
        (
            tenants["a"],
            "00000000-0000-4000-8000-00000007b0a1",
            "00000000-0000-4000-8000-00000007c0a1",
            "a",
        ),
        (
            tenants["b"],
            "00000000-0000-4000-8000-00000007b0b1",
            "00000000-0000-4000-8000-00000007c0b1",
            "b",
        ),
    )
    declarations = {tenants["a"]: first_a, tenants["b"]: first_b}
    with migrated.begin() as connection:
        for customer, proposal_id, run_id, suffix in tenant_seed:
            summary = declarations[customer].summary
            connection.execute(
                text(
                    "INSERT INTO m6.hypothesis_proposals ("
                    "id, customer_id, declaration_revision_id, "
                    "declaration_digest, technique_id, discriminator, "
                    "discriminator_digest, title, log_sources, rationale, "
                    "content_digest, status) VALUES ("
                    ":id, :customer, :declaration, :digest, 'T1059', "
                    ":discriminator, repeat(:suffix, 64), :title, "
                    "ARRAY['endpoint-telemetry'], 'synthetic', "
                    "repeat(:suffix, 64), 'PROPOSED')"
                ),
                {
                    "id": proposal_id,
                    "customer": customer,
                    "declaration": summary.id,
                    "digest": summary.declarationDigest,
                    "discriminator": f"process_name is powershell.exe {suffix}",
                    "suffix": suffix,
                    "title": f"0034 scope probe {suffix}",
                },
            )
            connection.execute(
                text(
                    "INSERT INTO m6.generation_runs ("
                    "id, customer_id, declaration_revision_id, "
                    "declaration_digest, technique_id, discriminator_digest, "
                    "status, reason, proposal_ids) VALUES ("
                    ":id, :customer, :declaration, :digest, 'T1059', "
                    "repeat(:suffix, 64), 'generated', 'synthetic scope probe', "
                    "CAST(:proposal_ids AS uuid[]))"
                ),
                {
                    "id": run_id,
                    "customer": customer,
                    "declaration": summary.id,
                    "digest": summary.declarationDigest,
                    "suffix": suffix,
                    "proposal_ids": [proposal_id],
                },
            )

    def scoped(projection: str, ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
        with Session(bind=migrated) as session:
            session.execute(
                text("SELECT set_config('app.customer_ids', :ids, true)"),
                {"ids": str(tenants["a"])},
            )
            return [
                row[0]
                for row in session.execute(
                    text(
                        f"SELECT customer_id FROM m6.{projection}("
                        "CAST(:ids AS uuid[]))"
                    ),
                    {"ids": [str(item) for item in ids]},
                ).all()
            ]

    # Negative: tenant A's session cannot read tenant B through its own argument.
    assert scoped("authorized_proposals", [tenants["b"]]) == []
    assert scoped("authorized_generation_runs", [tenants["b"]]) == []
    with Session(bind=migrated) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(tenants["a"])},
        )
        forged = session.execute(
            text(
                "SELECT customer_id FROM m6.authorized_declarations("
                "  CAST(:scope AS text), CAST(:ids AS uuid[]))"
            ),
            {
                "scope": declaration_scope_key(tenants["b"]),
                "ids": [str(tenants["b"])],
            },
        ).all()
    assert forged == []

    # Positive: the same projections still return the server-scoped tenant A.
    assert set(scoped("authorized_proposals", [tenants["a"]])) == {
        tenants["a"]
    }
    assert set(
        scoped("authorized_generation_runs", [tenants["a"]])
    ) == {tenants["a"]}
    with Session(bind=migrated) as session:
        session.execute(
            text("SELECT set_config('app.customer_ids', :ids, true)"),
            {"ids": str(tenants["a"])},
        )
        own = session.execute(
            text(
                "SELECT customer_id FROM m6.authorized_declarations("
                "  CAST(:scope AS text), CAST(:ids AS uuid[]))"
            ),
            {
                "scope": declaration_scope_key(tenants["a"]),
                "ids": [str(tenants["a"])],
            },
        ).all()
    assert own
    assert {row[0] for row in own} == {tenants["a"]}
