"""P2: a 0041 downgrade must not erase link audit history without a waiver."""

from __future__ import annotations

import os
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BACKEND_DIR = Path(__file__).resolve().parents[1]
GUARD_MESSAGE = "feed report link audit"
GUARD_REVISION = "0041"
HEAD_REVISION = "0050"

CUSTOMER = uuid.UUID("00000000-0000-4000-8000-000000041d00")
REPORT = uuid.UUID("00000000-0000-4000-8000-000000041d01")
REVISION = uuid.UUID("00000000-0000-4000-8000-000000041d02")
SOURCE_REF = uuid.UUID("00000000-0000-4000-8000-000000041d03")
EVENT = uuid.UUID("00000000-0000-4000-8000-000000041d04")
FEED_DIGEST = "a" * 64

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
    *arguments: str, waiver: bool = False, head_waiver: bool = False
) -> subprocess.CompletedProcess[str]:
    assert MIGRATOR_URL
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    flags: list[str] = ["-c app.allow_m11_drop=true"]
    if waiver:
        flags.append("-c app.allow_m8_c_drop=true")
    if head_waiver:
        # Stepping 0045 -> 0041 passes the 0045, 0044, 0043 and 0042 guards.
        flags.extend(
            [
                "-c app.allow_m10_drop=true",
                "-c app.allow_m9_drop=true",
                "-c app.allow_m8_f_drop=true",
            ]
        )
    if flags:
        environment["PGOPTIONS"] = " ".join(flags)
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


def _ensure_guard_revision(engine: Engine) -> None:
    """Stand on 0041 so `downgrade -1` exercises the 0041 guard."""
    if _version(engine) == HEAD_REVISION:
        result = _alembic("downgrade", GUARD_REVISION, head_waiver=True)
        assert result.returncode == 0, result.stdout + result.stderr
    elif _version(engine) != GUARD_REVISION:
        result = _alembic("upgrade", GUARD_REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
    assert _version(engine) == GUARD_REVISION


def _table_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('intel.feed_report_link_events')")
            ).scalar_one()
            is not None
        )


def _report_link_column_exists(engine: Engine) -> bool:
    with engine.connect() as connection:
        return bool(
            connection.execute(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_schema = 'intel' AND table_name = 'feed_items' "
                    "AND column_name = 'report_id'"
                )
            ).scalar_one()
        )


def _seed(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO customers.organizations "
                "(id, name, sector, geo, platforms, siem) VALUES "
                "(:id, '0041 downgrade probe', 'aviation', "
                "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": CUSTOMER},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.reports (id, source_key) VALUES "
                "(:id, 'feed:0041-downgrade-probe') ON CONFLICT DO NOTHING"
            ),
            {"id": REPORT},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.report_revisions ("
                "id, report_id, revision_no, title, summary, affected_platforms, "
                "applicability, sectors, geography, content_digest) VALUES ("
                ":id, :report, 1, '0041 downgrade report', 'synthetic', "
                "ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], "
                "ARRAY['Kazakhstan'], :digest) ON CONFLICT DO NOTHING"
            ),
            {"id": REVISION, "report": REPORT, "digest": FEED_DIGEST},
        )
        connection.execute(
            text(
                "INSERT INTO intelligence.source_refs "
                "(id, report_revision_id, source_kind, source_key) VALUES "
                "(:id, :revision, 'threadlinqs-feed', 'feed:0041-downgrade-probe') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": SOURCE_REF, "revision": REVISION},
        )
        connection.execute(
            text(
                "INSERT INTO intel.feed_report_link_events ("
                "id, customer_id, scope_key, feed_item_digest, report_id, "
                "report_digest, status) VALUES ("
                ":id, :customer, :scope, :digest, :report, :digest, 'LINKED')"
            ),
            {
                "id": EVENT,
                "customer": CUSTOMER,
                "scope": f"customer:{CUSTOMER}",
                "digest": FEED_DIGEST,
                "report": REPORT,
            },
        )


def _count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT count(*) FROM intel.feed_report_link_events "
                    "WHERE customer_id = :customer"
                ),
                {"customer": CUSTOMER},
            ).scalar_one()
        )


def _revision_count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text(
                    "SELECT count(*) FROM intelligence.report_revisions "
                    "WHERE report_id = :report"
                ),
                {"report": REPORT},
            ).scalar_one()
        )


def _set_guards(connection: Any, *, enable: bool) -> None:
    action = "ENABLE" if enable else "DISABLE"
    for table in (
        "intel.feed_report_link_events",
        "intelligence.source_refs",
        "intelligence.report_revisions",
    ):
        connection.execute(
            text(
                f"ALTER TABLE {table} {action} TRIGGER "
                f"trg_{table.replace('.', '_')}_immutable"
            )
        )


def _reset(engine: Engine) -> None:
    with engine.begin() as connection:
        _set_guards(connection, enable=False)
        connection.execute(
            text("DELETE FROM intel.feed_report_link_events WHERE customer_id = :c"),
            {"c": CUSTOMER},
        )
        connection.execute(
            text("DELETE FROM intelligence.source_refs WHERE id = :id"),
            {"id": SOURCE_REF},
        )
        connection.execute(
            text("DELETE FROM intelligence.report_revisions WHERE id = :id"),
            {"id": REVISION},
        )
        connection.execute(
            text("DELETE FROM intelligence.reports WHERE id = :id"), {"id": REPORT}
        )
        _set_guards(connection, enable=True)
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :id"),
            {"id": CUSTOMER},
        )


def test_journal_history_blocks_the_downgrade_until_the_owner_waives(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _seed(migrator_engine)
    try:
        refused = _alembic("downgrade", "-1")
        output = refused.stdout + refused.stderr
        assert refused.returncode != 0, output
        assert GUARD_MESSAGE in output
        assert _version(migrator_engine) == GUARD_REVISION
        assert _table_exists(migrator_engine)
        assert _count(migrator_engine) == 1

        waived = _alembic("downgrade", "-1", waiver=True)
        assert waived.returncode == 0, waived.stdout + waived.stderr
        assert _version(migrator_engine) == "0040"
        assert not _table_exists(migrator_engine)
        # A waived downgrade drops only the 0041 audit objects.
        assert _report_link_column_exists(migrator_engine)
        assert _revision_count(migrator_engine) == 1
    finally:
        if _version(migrator_engine) != HEAD_REVISION:
            upgraded = _alembic("upgrade", "head")
            assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION


def test_a_repeated_upgrade_does_not_duplicate_the_journal(
    migrator_engine: Engine,
) -> None:
    _ensure_guard_revision(migrator_engine)
    _seed(migrator_engine)
    try:
        repeated = _alembic("upgrade", "head")
        assert repeated.returncode == 0, repeated.stdout + repeated.stderr
        assert _version(migrator_engine) == HEAD_REVISION
        assert _count(migrator_engine) == 1
        assert _revision_count(migrator_engine) == 1
    finally:
        _reset(migrator_engine)
    assert _version(migrator_engine) == HEAD_REVISION
