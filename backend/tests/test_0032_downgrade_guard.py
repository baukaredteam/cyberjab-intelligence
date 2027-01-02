"""P2: a 0032 downgrade must not erase the scoped search index without a waiver."""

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
GUARD_MESSAGE = "scoped search index"
HEAD_REVISION = "0050"
GUARD_HEAD_REVISION = "0031"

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
    options = [
        "-c app.allow_m5_memory_drop=true",
        "-c app.allow_m6_r4_drop=true",
    ]
    if waiver:
        options.append("-c app.allow_m5_fts_drop=true")
    environment["PGOPTIONS"] = " ".join(options)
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


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('search.search_documents')")
            ).scalar_one()
            is not None
        )


def _seed_document(engine: Engine) -> None:
    with engine.begin() as connection:
        customer_id = connection.execute(
            text(
                "SELECT id FROM customers.organizations "
                "ORDER BY name LIMIT 1"
            )
        ).scalar_one_or_none()
        if customer_id is None:
            pytest.skip("no seeded organization is available")
        connection.execute(
            text(
                "INSERT INTO search.search_documents "
                "(customer_id, entity_type, entity_id, revision_id, "
                " content_digest, title, body) VALUES "
                "(:customer_id, 'REPORT', :entity_id, :revision_id, "
                " :digest, '0032 guard probe', 'synthetic guard text') "
                "ON CONFLICT DO NOTHING"
            ),
            {
                "customer_id": customer_id,
                "entity_id": uuid.UUID("00000000-0000-4000-8000-0000000320f1"),
                "revision_id": uuid.UUID("00000000-0000-4000-8000-0000000321f1"),
                "digest": "f1" * 32,
            },
        )


def _assert_guarded(engine: Engine) -> None:
    _ensure_head(engine)
    _seed_document(engine)
    try:
        refused = _alembic("downgrade", GUARD_HEAD_REVISION)
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(engine) == HEAD_REVISION
        assert _table_exists(engine)

        waived = _alembic("downgrade", GUARD_HEAD_REVISION, waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(engine) == GUARD_HEAD_REVISION
        assert not _table_exists(engine)
    finally:
        if _version(engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(engine) == HEAD_REVISION


def test_a_seeded_index_blocks_the_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _assert_guarded(migrator_engine)


def test_an_empty_index_downgrades_without_a_waiver(
    migrator_engine: Engine,
) -> None:
    _ensure_head(migrator_engine)
    with migrator_engine.begin() as connection:
        connection.execute(text("DELETE FROM search.search_documents"))
        connection.execute(text("DELETE FROM search.revocations"))
    try:
        result = _alembic("downgrade", GUARD_HEAD_REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
        assert _version(migrator_engine) == GUARD_HEAD_REVISION
        assert not _table_exists(migrator_engine)
    finally:
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION
