"""Backfill truthful author audit for fixture-imported profile revisions.

Run as the migrator role, idempotently:

    DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev \
        uv run --directory backend python scripts/backfill_fixture_author.py

Only INSERTs audit rows: the revision and existing audit history are never
updated or deleted. `occurred_at` is the revision's own `created_at`; the actor
is the stable fixture-importer, never an approver. Re-running reports 0.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.modules.customers.importing import (  # noqa: E402
    backfill_fixture_authors,
    ensure_fixture_actor,
)
from app.modules.identity import models as _identity_models  # noqa: E402, F401


def main() -> None:
    url = os.environ.get("DATABASE_URL_MIGRATOR")
    if not url:
        raise SystemExit("DATABASE_URL_MIGRATOR is required")
    engine = create_engine(url)
    try:
        with Session(engine) as session, session.begin():
            actor_id = ensure_fixture_actor(session)
            inserted = backfill_fixture_authors(session, actor_id)
        print(f"backfilled {inserted} profile author audit row(s)")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
