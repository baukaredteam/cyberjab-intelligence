"""Recompute relevance for every organization and report.

    DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev \
        uv run --directory backend python scripts/recompute_relevance.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.modules.relevance.service import recompute_all  # noqa: E402

LOCK_KEY = 741_852_963


def main() -> None:
    url = os.environ.get("DATABASE_URL_MIGRATOR")
    if not url:
        raise SystemExit("DATABASE_URL_MIGRATOR is required")
    engine = create_engine(url)
    try:
        with engine.connect() as lock_connection:
            # Single-writer: two concurrent recomputes would race on unique constraints.
            lock_connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": LOCK_KEY})
            try:
                with Session(engine) as session, session.begin():
                    created = recompute_all(session)
            finally:
                lock_connection.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY}
                )
    finally:
        engine.dispose()
    print(f"new match revisions: {created}")


if __name__ == "__main__":
    main()
