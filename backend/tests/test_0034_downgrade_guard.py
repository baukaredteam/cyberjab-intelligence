"""P2: a 0034 downgrade must not erase environment declarations without a waiver."""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BACKEND_DIR = Path(__file__).resolve().parents[1]
GUARD_MESSAGE = "environment declarations"
HEAD_REVISION = "0050"
GUARD_HEAD_REVISION = "0034"

CUSTOMER = uuid.UUID("00000000-0000-4000-8000-00000007d0a1")
DECLARATION = uuid.UUID("00000000-0000-4000-8000-00000007d1a1")

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL, reason="TEST_DATABASE_URL_MIGRATOR is not set"
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


def _alembic(*arguments: str, waiver: bool = False) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    if waiver:
        environment["PGOPTIONS"] = "-c app.allow_m6_r4_drop=true"
    environment["PGOPTIONS"] = (
        environment.get("PGOPTIONS", "") + " -c app.allow_m8_a_drop=true -c app.allow_m11_drop=true"
    ).strip()

    environment["PGOPTIONS"] = (
        (environment.get("PGOPTIONS", "") + " -c app.allow_m15_drop=true").strip()
    )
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


def _ensure_head(engine: Engine) -> None:
    if _version(engine) != HEAD_REVISION:
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == HEAD_REVISION


def _ensure_guard_revision(engine: Engine) -> None:
    """Stand on 0034 so `downgrade -1` exercises the 0034 environment guard."""
    _ensure_head(engine)
    stepped = _alembic("downgrade", GUARD_HEAD_REVISION)
    assert stepped.returncode == 0, stepped.stdout + stepped.stderr
    assert _version(engine) == GUARD_HEAD_REVISION


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('m6.environment_declarations')")
            ).scalar_one()
            is not None
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:id, '0034 downgrade probe', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": CUSTOMER},
        )
        connection.execute(
            text(
                "INSERT INTO m6.environment_declarations ("
                "id, customer_id, revision_no, declaration_digest, scope_key, "
                "source_names, field_names, provenance, declaration) VALUES ("
                ":id, :customer, 1, repeat('a', 64), :scope, "
                "ARRAY['endpoint-telemetry'], ARRAY['process_name'], "
                "'declared', CAST(:body AS jsonb))"
            ),
            {
                "id": DECLARATION,
                "customer": CUSTOMER,
                "scope": f"customer:{CUSTOMER}",
                "body": (
                    '{"version":1,"provenance":"declared","sources":'
                    '[{"name":"endpoint-telemetry","scope":"edr-endpoint",'
                    '"fields":["process_name"]}],"fields":'
                    '[{"name":"process_name","type":"text","aliases":[],'
                    '"values":[]}]}'
                ),
            },
        )


def _count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT count(*) FROM m6.environment_declarations "
                    "WHERE customer_id = :customer"
                ),
                {"customer": CUSTOMER},
            ).scalar_one()
        )


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        if (
            connection.execute(
                text("SELECT to_regclass('m6.environment_declarations')")
            ).scalar_one()
            is not None
        ):
            connection.execute(
                text(
                    "ALTER TABLE m6.environment_declarations DISABLE TRIGGER "
                    "trg_m6_environment_declarations_immutable"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM m6.environment_declarations "
                    "WHERE customer_id = :customer"
                ),
                {"customer": CUSTOMER},
            )
            connection.execute(
                text(
                    "ALTER TABLE m6.environment_declarations ENABLE TRIGGER "
                    "trg_m6_environment_declarations_immutable"
                )
            )
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :id"),
            {"id": CUSTOMER},
        )


def test_a_declaration_blocks_the_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _seed(migrator_engine)
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_HEAD_REVISION
        assert _table_exists(migrator_engine)

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) != HEAD_REVISION
        assert not _table_exists(migrator_engine)
    finally:
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION


def test_a_repeated_upgrade_does_not_duplicate_a_revision(
    migrator_engine: Engine,
) -> None:
    _ensure_head(migrator_engine)
    _seed(migrator_engine)
    try:
        first = _alembic("upgrade", "head")
        assert first.returncode == 0, first.stdout + first.stderr
        assert _version(migrator_engine) == HEAD_REVISION
        assert _count(migrator_engine) == 1
    finally:
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION
