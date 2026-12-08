"""Idempotent synthetic seed for local development and tests.

Runs as the migrator role (schema owner) because the runtime role is read-only.

    DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_dev \
        uv run --directory backend python scripts/seed.py
"""

from __future__ import annotations

import os
import uuid

from sqlalchemy import create_engine, text

NAMESPACE = uuid.UUID("6f1c6f8e-2d5a-4f5e-9c1e-1d2a3b4c5d6e")

ROLES = ("ANALYST", "REVIEWER", "SECURITY_ADMIN", "OPERATOR")

ORGANIZATIONS = [
    {
        "key": "org-a",
        "name": "Northwind Aviation",
        "sector": "aviation",
        "geo": ["Kazakhstan"],
        "platforms": ["windows"],
        "siem": "qradar",
    },
    {
        "key": "org-b",
        "name": "Meridian Fintech",
        "sector": "finance",
        "geo": ["Singapore"],
        "platforms": ["macos"],
        "siem": "splunk",
    },
]

USERS = [
    {
        "key": "analyst",
        "email": "analyst@cyberjab.local",
        "display_name": "Synthetic Analyst",
        "roles": ["ANALYST"],
        "orgs": ["org-a", "org-b"],
    },
    {
        "key": "reviewer",
        "email": "reviewer@cyberjab.local",
        "display_name": "Synthetic Reviewer",
        "roles": ["REVIEWER"],
        "orgs": ["org-a", "org-b"],
    },
    {
        "key": "limited",
        "email": "limited@cyberjab.local",
        "display_name": "Synthetic Limited Analyst",
        "roles": ["ANALYST"],
        "orgs": ["org-a"],
    },
    {
        "key": "steward",
        "email": "steward@cyberjab.local",
        "display_name": "Synthetic Customer Steward",
        "roles": ["CUSTOMER_STEWARD"],
        "orgs": ["org-a", "org-b"],
    },
    {
        "key": "operator",
        "email": "operator@cyberjab.local",
        "display_name": "Synthetic Operator",
        "roles": ["OPERATOR"],
        "orgs": [],
    },
    {
        "key": "fixture-importer",
        "email": "fixture-importer@cyberjab.local",
        "display_name": "Fixture Importer",
        "roles": [],
        "orgs": [],
    },
]


def stable_id(kind: str, key: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, f"{kind}:{key}")


def main() -> None:
    url = os.environ.get("DATABASE_URL_MIGRATOR")
    if not url:
        raise SystemExit("DATABASE_URL_MIGRATOR is required")
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            for role in ROLES:
                connection.execute(
                    text(
                        "INSERT INTO identity.roles (name) VALUES (:role) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {"role": role},
                )
            for org in ORGANIZATIONS:
                connection.execute(
                    text(
                        "INSERT INTO customers.organizations "
                        "(id, name, sector, geo, platforms, siem) "
                        "VALUES (:id, :name, :sector, :geo, :platforms, :siem) "
                        "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, "
                        "sector = EXCLUDED.sector, geo = EXCLUDED.geo, "
                        "platforms = EXCLUDED.platforms, siem = EXCLUDED.siem"
                    ),
                    {
                        "id": stable_id("organization", org["key"]),
                        "name": org["name"],
                        "sector": org["sector"],
                        "geo": org["geo"],
                        "platforms": org["platforms"],
                        "siem": org["siem"],
                    },
                )
            for user in USERS:
                connection.execute(
                    text(
                        "INSERT INTO identity.users (id, email, display_name) "
                        "VALUES (:id, :email, :display_name) "
                        "ON CONFLICT (id) DO UPDATE SET email = EXCLUDED.email, "
                        "display_name = EXCLUDED.display_name"
                    ),
                    {
                        "id": stable_id("user", user["key"]),
                        "email": user["email"],
                        "display_name": user["display_name"],
                    },
                )
                for role in user["roles"]:
                    connection.execute(
                        text(
                            "INSERT INTO identity.user_roles (user_id, role_name) "
                            "VALUES (:user_id, :role) ON CONFLICT DO NOTHING"
                        ),
                        {"user_id": stable_id("user", user["key"]), "role": role},
                    )
                for org_key in user["orgs"]:
                    connection.execute(
                        text(
                            "INSERT INTO identity.customer_access "
                            "(user_id, customer_id, access_level) "
                            "VALUES (:user_id, :customer_id, 'read') "
                            "ON CONFLICT DO NOTHING"
                        ),
                        {
                            "user_id": stable_id("user", user["key"]),
                            "customer_id": stable_id("organization", org_key),
                        },
                    )
                # Idempotent also for removals: stale rows for seeded users go away.
                connection.execute(
                    text(
                        "DELETE FROM identity.customer_access "
                        "WHERE user_id = :user_id AND customer_id <> ALL(:keep)"
                    ),
                    {
                        "user_id": stable_id("user", user["key"]),
                        "keep": [stable_id("organization", key) for key in user["orgs"]],
                    },
                )
                connection.execute(
                    text(
                        "DELETE FROM identity.user_roles "
                        "WHERE user_id = :user_id AND role_name <> ALL(:keep)"
                    ),
                    {
                        "user_id": stable_id("user", user["key"]),
                        "keep": user["roles"],
                    },
                )
    finally:
        engine.dispose()
    print("seed complete")


if __name__ == "__main__":
    main()
