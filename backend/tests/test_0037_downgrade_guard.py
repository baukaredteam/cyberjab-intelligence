"""P2: a 0037 downgrade must not erase agent history without a waiver.

Skipped until M7-B's `0036` migration has landed, because the local chain cannot
reach 0037 before it. That skip is reported as a PARTIAL, never as a pass.
"""

from __future__ import annotations

import json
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
HAS_0036 = any((BACKEND_DIR / "alembic" / "versions").glob("0036_*.py"))
GUARD_MESSAGE = "agent studio"
HEAD_REVISION = "0049"
GUARD_HEAD_REVISION = "0037"

CUSTOMER = uuid.UUID("00000000-0000-4000-8000-00000007c0a1")
USER = uuid.UUID("00000000-0000-4000-8000-00000007c1a1")
DEFINITION = uuid.UUID("00000000-0000-4000-8000-00000007c2a1")

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL or not HAS_0036,
    reason="TEST_DATABASE_URL_MIGRATOR is not set or 0036 has not landed (PARTIAL)",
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
        environment["PGOPTIONS"] = "-c app.allow_m7_c_drop=true"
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
        timeout=240,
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
    """Stand on 0037 so `downgrade -1` exercises the 0037 agent guard."""
    _ensure_head(engine)
    stepped = _alembic("downgrade", GUARD_HEAD_REVISION)
    assert stepped.returncode == 0, stepped.stdout + stepped.stderr
    assert _version(engine) == GUARD_HEAD_REVISION


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('agents.agent_definitions')")
            ).scalar_one()
            is not None
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:id, '0037 downgrade probe', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": CUSTOMER},
        )
        connection.execute(
            text(
                "INSERT INTO identity.users (id, email, display_name) VALUES "
                "(:id, '0037-downgrade@test.local', '0037 probe') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": USER},
        )
        connection.execute(
            text(
                "INSERT INTO agents.agent_definitions "
                "(customer_id, definition_id, version, name, role, "
                "system_prompt, skills, model, tool_allowlist, customer_scope, "
                "guardrails, output_schema, status, created_by) VALUES "
                "(:customer, :definition, 1, '0037 probe', "
                "'hunt_planner', 'synthetic probe', '[]'::jsonb, "
                "'neutral-probe', ARRAY['read_feed_item'], :customer, "
                "'{}'::jsonb, CAST(:output_schema AS jsonb), 'PROPOSED', :creator)"
            ),
            {
                "customer": CUSTOMER,
                "definition": DEFINITION,
                "creator": USER,
                "output_schema": json.dumps(
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {},
                    }
                ),
            },
        )


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        if (
            connection.execute(
                text("SELECT to_regclass('agents.agent_definitions')")
            ).scalar_one()
            is not None
        ):
            connection.execute(
                text(
                    "ALTER TABLE agents.agent_definitions DISABLE TRIGGER "
                    "trg_agents_agent_definitions_immutable"
                )
            )
            connection.execute(
                text(
                    "DELETE FROM agents.agent_definitions "
                    "WHERE definition_id = :id"
                ),
                {"id": DEFINITION},
            )
            connection.execute(
                text(
                    "ALTER TABLE agents.agent_definitions ENABLE TRIGGER "
                    "trg_agents_agent_definitions_immutable"
                )
            )
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM identity.users WHERE id = :id"), {"id": USER}
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :id"),
            {"id": CUSTOMER},
        )


def test_history_blocks_the_downgrade_until_the_owner_waives(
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


def test_a_repeated_upgrade_does_not_duplicate_a_definition(
    migrator_engine: Engine,
) -> None:
    _ensure_head(migrator_engine)
    _seed(migrator_engine)
    try:
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stdout + result.stderr
        with migrator_engine.connect() as connection:
            count = connection.execute(
                text(
                    "SELECT count(*) FROM agents.agent_definitions "
                    "WHERE customer_id = :customer"
                ),
                {"customer": CUSTOMER},
            ).scalar_one()
        assert count == 1
    finally:
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION
