"""Backfill truthful author audit for fixture-imported profile revisions.

Run as the migrator role, idempotently:

    DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev \
        uv run --directory backend python scripts/backfill_fixture_author.py

`seed.py` must have created `fixture-importer@cyberjab.local`; this script never
creates users. Only INSERTs audit rows: the revision and existing audit history
are never updated or deleted. `occurred_at` is the revision's own `created_at`.
By default only known fixture organizations are touched; any authorless profile
outside them aborts before a single INSERT unless `--allow-non-fixture` is given.
"""

from __future__ import annotations

import argparse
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
    parse_profile_file,
    require_fixture_actor,
)
from app.modules.identity import models as _identity_models  # noqa: E402, F401

FIXTURES = BACKEND_ROOT.parent / "fixtures" / "organizations"


def _fixture_names() -> list[str]:
    return [
        str(parse_profile_file(path)["company"])
        for path in sorted(FIXTURES.glob("*.yaml"))
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--allow-non-fixture",
        action="store_true",
        help="also backfill authorless profile revisions outside fixture orgs",
    )
    arguments = parser.parse_args()

    url = os.environ.get("DATABASE_URL_MIGRATOR")
    if not url:
        raise SystemExit("DATABASE_URL_MIGRATOR is required")
    engine = create_engine(url)
    try:
        with Session(engine) as session, session.begin():
            try:
                actor_id = require_fixture_actor(session)
            except RuntimeError as exc:
                raise SystemExit(str(exc)) from exc
            inserted = backfill_fixture_authors(
                session,
                actor_id,
                allowed_organization_names=_fixture_names(),
                allow_non_fixture=arguments.allow_non_fixture,
            )
        print(f"backfilled {inserted} profile author audit row(s)")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
