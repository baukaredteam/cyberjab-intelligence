"""Import synthetic organization profiles and intelligence reports.

    DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev \
        uv run --directory backend python scripts/import_fixtures.py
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
    FIXTURE_ACTOR_EMAIL,
    fixture_actor_id,
    import_profile,
    parse_profile_file,
)
from app.modules.identity import models as _identity_models  # noqa: E402, F401
from app.modules.intelligence.importing import import_report, parse_report_file  # noqa: E402

ROOT = BACKEND_ROOT.parent
ORGANIZATIONS = ROOT / "fixtures" / "organizations"
REPORTS = ROOT / "fixtures" / "reports"


def main() -> None:
    url = os.environ.get("DATABASE_URL_MIGRATOR")
    if not url:
        raise SystemExit("DATABASE_URL_MIGRATOR is required")
    engine = create_engine(url)
    try:
        with Session(engine) as session, session.begin():
            actor_id = fixture_actor_id(session)
            if actor_id is None:
                raise SystemExit(
                    f"fixture actor {FIXTURE_ACTOR_EMAIL} is missing; run seed.py"
                )
            for path in sorted(ORGANIZATIONS.glob("*.yaml")):
                org_id, created = import_profile(
                    session, parse_profile_file(path), actor_id=actor_id
                )
                print(f"profile {path.name}: {org_id} {'new revision' if created else 'unchanged'}")
            for path in sorted(REPORTS.glob("*.yaml")):
                report_id, created = import_report(session, parse_report_file(path))
                state = "new revision" if created else "unchanged"
                print(f"report  {path.name}: {report_id} {state}")
    finally:
        engine.dispose()
    sys.exit(0)


if __name__ == "__main__":
    main()
