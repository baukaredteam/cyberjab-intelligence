"""0028 downgrade must not drop validation history or a new hypothesis state."""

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
HEAD_REVISION = "0051"
GUARD_HEAD_REVISION = "0027"
GUARD_MESSAGE = "app.allow_m4_status_drop"

pytestmark = pytest.mark.skipif(
    not MIGRATOR_URL, reason="TEST_DATABASE_URL_MIGRATOR is not set"
)


@pytest.fixture(scope="module")
def migrator_engine() -> Iterator[Engine]:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    yield engine
    engine.dispose()


def _alembic(
    *arguments: str, waiver: bool = False, budget_waiver: bool = False
) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    flags = [
        "-c app.allow_m5_release_drop=true",
        "-c app.allow_m5_delivery_drop=true",
        "-c app.allow_m5_fts_drop=true",
        "-c app.allow_m5_memory_drop=true",
        "-c app.allow_m6_r4_drop=true",
    ]
    if waiver:
        flags.append("-c app.allow_m4_status_drop=true")
    if budget_waiver:
        flags.append("-c app.allow_budget_history_drop=true")
    if flags:
        environment["PGOPTIONS"] = " ".join(flags)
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


def _create_validation_state(engine: Engine) -> dict[str, str]:
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT mr.id, mr.customer_id, mr.report_id, mr.profile_revision_id "
                "FROM relevance.match_revisions mr "
                "WHERE mr.profile_revision_id IS NOT NULL "
                "AND NOT EXISTS (SELECT 1 FROM analysis.analyses a "
                "                WHERE a.match_revision_id = mr.id) "
                "ORDER BY mr.created_at, mr.id LIMIT 1"
            )
        ).first()
        users = connection.execute(
            text(
                "SELECT email, id FROM identity.users "
                "WHERE email IN ('analyst@cyberjab.local', 'reviewer@cyberjab.local')"
            )
        ).all()
    if row is None:
        pytest.skip("no unused match revision fixture is available")
    author = next(uid for email, uid in users if email == "analyst@cyberjab.local")
    analysis_id = uuid.uuid4()
    hypothesis_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO analysis.analyses ("
                "id, customer_id, report_id, match_revision_id, "
                "profile_revision_id, title, created_by) VALUES ("
                ":id, :customer_id, :report_id, :match_revision_id, "
                ":profile_revision_id, '0028 downgrade guard', :author)"
            ),
            {
                "id": analysis_id,
                "customer_id": row[1],
                "report_id": row[2],
                "match_revision_id": row[0],
                "profile_revision_id": row[3],
                "author": author,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypotheses ("
                "id, analysis_id, customer_id, author_id, status, "
                "current_revision_id) VALUES ("
                ":id, :analysis_id, :customer_id, :author, "
                "'OBSERVATION_SUPPORTED', NULL)"
            ),
            {
                "id": hypothesis_id,
                "analysis_id": analysis_id,
                "customer_id": row[1],
                "author": author,
            },
        )
        connection.execute(
            text(
                "INSERT INTO analysis.hypothesis_revisions ("
                "id, hypothesis_id, customer_id, revision_no, statement, "
                "rationale, alternatives, criteria, content_digest, author_id) "
                "VALUES (:id, :hypothesis_id, :customer_id, 1, "
                "'0028 downgrade guard', 'guard', 'none', 'scope', :digest, :author)"
            ),
            {
                "id": revision_id,
                "hypothesis_id": hypothesis_id,
                "customer_id": row[1],
                "digest": "0" * 64,
                "author": author,
            },
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET current_revision_id = :revision_id "
                "WHERE id = :hypothesis_id"
            ),
            {"revision_id": revision_id, "hypothesis_id": hypothesis_id},
        )
        connection.execute(
            text(
                "INSERT INTO analysis.observations ("
                "id, hypothesis_revision_id, customer_id, scope, period_start, "
                "period_end, method, result, verifier_id) VALUES ("
                ":id, :revision_id, :customer_id, 'guard', DATE '2026-11-01', "
                "DATE '2026-11-30', 'synthetic', 'OBSERVED', :author)"
            ),
            {
                "id": uuid.uuid4(),
                "revision_id": revision_id,
                "customer_id": row[1],
                "author": author,
            },
        )
    return {
        "analysis_id": str(analysis_id),
        "hypothesis_id": str(hypothesis_id),
        "revision_id": str(revision_id),
        "customer_id": str(row[1]),
        "author_id": str(author),
    }


def _resolve_with_new_revision(
    engine: Engine, state: dict[str, str]
) -> None:
    """A human decision moves the new state back through a new revision."""
    new_revision = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO analysis.hypothesis_revisions ("
                "id, hypothesis_id, customer_id, revision_no, statement, "
                "rationale, alternatives, criteria, content_digest, author_id) "
                "VALUES (:id, :hypothesis_id, :customer_id, 2, "
                "'0028 resolved by new revision', 'human decision', 'none', "
                "'scope', :digest, :author)"
            ),
            {
                "id": new_revision,
                "hypothesis_id": state["hypothesis_id"],
                "customer_id": state["customer_id"],
                "digest": "1" * 64,
                "author": state["author_id"],
            },
        )
        connection.execute(
            text(
                "UPDATE analysis.hypotheses SET status = 'APPROVED', "
                "current_revision_id = :revision_id WHERE id = :hypothesis_id"
            ),
            {
                "revision_id": new_revision,
                "hypothesis_id": state["hypothesis_id"],
            },
        )


def test_downgrade_0028_requires_the_status_waiver_and_no_new_state(
    migrator_engine: Engine,
) -> None:
    if _version(migrator_engine) != HEAD_REVISION:
        upgraded = _alembic("upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    assert _version(migrator_engine) == HEAD_REVISION

    state = _create_validation_state(migrator_engine)

    refused = _alembic("downgrade", GUARD_HEAD_REVISION, budget_waiver=True)
    output = refused.stdout + refused.stderr
    assert refused.returncode != 0, output
    assert GUARD_MESSAGE in output
    assert _version(migrator_engine) == HEAD_REVISION

    waived = _alembic(
        "downgrade", GUARD_HEAD_REVISION, waiver=True, budget_waiver=True
    )
    waived_output = waived.stdout + waived.stderr
    assert waived.returncode != 0, waived_output
    assert "new state" in waived_output
    assert _version(migrator_engine) == HEAD_REVISION

    _resolve_with_new_revision(migrator_engine, state)

    dropped = _alembic(
        "downgrade", GUARD_HEAD_REVISION, waiver=True, budget_waiver=True
    )
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    assert _version(migrator_engine) == GUARD_HEAD_REVISION

    with migrator_engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT to_regclass('analysis.observations')")
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                text("SELECT to_regclass('analysis.validation_outcomes')")
            ).scalar_one()
            is None
        )

    restored = _alembic("upgrade", "head")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert _version(migrator_engine) == HEAD_REVISION
    with migrator_engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM analysis.observations")
            ).scalar_one()
            == 0
        )
