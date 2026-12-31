"""P2: a 0033 downgrade must not erase relational memory without a waiver."""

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
GUARD_MESSAGE = "memory history"
HEAD_REVISION = "0049"
GUARD_HEAD_REVISION = "0033"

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
        environment["PGOPTIONS"] = (
            "-c app.allow_m5_memory_drop=true "
            "-c app.allow_m6_r4_drop=true"
        )
    else:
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


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('memory.records')")
            ).scalar_one()
            is not None
        )


def _seed_record(engine: Engine) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    """Seed one valid shared memory record plus the claim it cites."""
    with engine.begin() as connection:
        source = connection.execute(
            text(
                "SELECT sr.id, sr.report_revision_id, rr.revision_no "
                "FROM intelligence.source_refs sr "
                "JOIN intelligence.report_revisions rr "
                "ON rr.id = sr.report_revision_id "
                "ORDER BY sr.id LIMIT 1"
            )
        ).first()
        user = connection.execute(
            text("SELECT id FROM identity.users ORDER BY id LIMIT 1")
        ).scalar_one()
        if source is None:
            pytest.skip("no versioned source_ref fixture is available")
        claim_key = uuid.uuid4()
        claim_id = uuid.uuid4()
        digest = uuid.uuid4().hex * 2
        connection.execute(
            text(
                "INSERT INTO assessment.claims ("
                "id, claim_key, revision_no, content_digest, statement, "
                "claim_kind, provenance, source_ref_id, source_revision_no, "
                "created_by) VALUES ("
                ":id, :claim_key, 1, :digest, '0033 downgrade probe', 'FACT', "
                "'CURATED', :source_ref, :source_revision, :user)"
            ),
            {
                "id": claim_id,
                "claim_key": claim_key,
                "digest": digest,
                "source_ref": source[0],
                "source_revision": source[2],
                "user": user,
            },
        )
        record_id = uuid.uuid4()
        connection.execute(
            text(
                "INSERT INTO memory.records ("
                "id, customer_id, entity_type, entity_id, revision_id, "
                "source_refs, epistemic_class, status, scope_key, "
                "content_digest, statement, uncertainty, rationale, occurred_at, "
                "retention_until) VALUES ("
                ":id, NULL, 'CLAIM', :claim_key, :claim_id, "
                "CAST(:source_refs AS jsonb), 'DECISION', 'ACCEPTED', "
                "'0033-downgrade-probe', :digest, 'probe decision', 'LOW', "
                "'probe rationale', now(), now() + interval '5 years')"
            ),
            {
                "id": record_id,
                "claim_key": claim_key,
                "claim_id": claim_id,
                "source_refs": (
                    '[{"entity":"CLAIM","revisionId":"' + str(claim_id) + '",'
                    '"digest":"' + digest + '"}]'
                ),
                "digest": digest,
            },
        )
    return record_id, claim_id, claim_key, user


def _reset(engine: Engine, claim_id: uuid.UUID) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE memory.records DISABLE TRIGGER trg_memory_records_immutable")
        )
        connection.execute(
            text(
                "ALTER TABLE memory.relationships DISABLE TRIGGER "
                "trg_memory_relationships_immutable"
            )
        )
        connection.execute(text("DELETE FROM memory.relationships"))
        connection.execute(text("DELETE FROM memory.records"))
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE memory.records ENABLE TRIGGER trg_memory_records_immutable")
        )
        connection.execute(
            text(
                "ALTER TABLE memory.relationships ENABLE TRIGGER "
                "trg_memory_relationships_immutable"
            )
        )
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE assessment.claims DISABLE TRIGGER "
                "trg_assessment_claims_immutable"
            )
        )
        connection.execute(
            text("DELETE FROM assessment.claims WHERE id = :id"), {"id": claim_id}
        )
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE assessment.claims ENABLE TRIGGER "
                "trg_assessment_claims_immutable"
            )
        )


def _ensure_guard_revision(engine: Engine) -> None:
    """Stand on 0033 so `downgrade -1` exercises the 0033 memory guard."""
    _ensure_head(engine)
    stepped = _alembic("downgrade", GUARD_HEAD_REVISION)
    assert stepped.returncode == 0, stepped.stdout + stepped.stderr
    assert _version(engine) == GUARD_HEAD_REVISION


def test_a_memory_record_blocks_the_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _, claim_id, _, _ = _seed_record(migrator_engine)
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_HEAD_REVISION
        assert _table_exists(migrator_engine)

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) == "0032"
        assert not _table_exists(migrator_engine)
    finally:
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        _reset(migrator_engine, claim_id)
    assert _version(migrator_engine) == HEAD_REVISION
