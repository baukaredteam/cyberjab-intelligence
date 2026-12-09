"""M7-AB rework regressions from the independent Verifier review.

Three defects, one test each:

* P1-2 — a repeated feed proposal must be an idempotent 201, never a 500
  (the old dedup key read a `content_digest` the definer projection omitted).
* P2-1 — an upload analysed under a thread it does not belong to is a 404,
  never a 500 from the blocked INSERT.
* P2-2 — the proposal author's access is never fabricated: a revoked author
  is refused before any inventory/declaration write.

The database cases run against the real test database at the current head and
are skipped when the URLs are unset.
"""

from __future__ import annotations

import base64
import json
import os
import uuid
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.config import AppEnv
from app.core.errors import ForbiddenError, NotFoundError
from app.integrations.field_suggestion_port.mock_adapter import MockFieldSuggestionPort
from app.interfaces.analyst_api.feed_routes import router as feed_router
from app.main import create_app
from app.modules.customers.field_onboarding import (
    ChatMessageIn,
    RevisionProposalRequest,
    SuggestionRequest,
    ThreadCreateIn,
    UploadIn,
    analyze_upload,
    append_message,
    create_thread,
    decide_suggestion,
    store_upload,
)
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"

db = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

MUTABLE_TABLES = (
    "intel.feed_item_ratings",
    "intel.feed_items",
    "intel.feed_sources",
    "intel.mcp_sources",
    "onboarding.field_suggestions",
    "onboarding.uploaded_files",
    "onboarding.chat_messages",
    "onboarding.chat_threads",
    "customers.revision_approvals",
    "customers.field_catalog_entries",
    "customers.inventory_revisions",
    "m6.environment_declarations",
    "governance.audit_events",
)

LOG_LINE = (
    '{"srcip":"198.51.100.10","dstip":"203.0.113.20","action":"deny",'
    '"user":"analyst","bytes":120}\n'
)


def _alembic(*arguments: str) -> None:
    import subprocess

    assert MIGRATOR_URL
    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    environment = os.environ.copy()
    environment["DATABASE_URL_MIGRATOR"] = MIGRATOR_URL
    environment.pop("PGOPTIONS", None)
    result = subprocess.run(
        ["uv", "run", "alembic", *arguments],
        cwd=backend,
        env=environment,
        capture_output=True,
        text=True,
        timeout=240,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _version(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text("SELECT version_num FROM public.alembic_version")
            ).scalar_one()
        )


def _ensure_head(engine: Engine) -> None:
    _alembic("upgrade", "head")
    assert _version(engine)


def _purge(engine: Engine, customer: uuid.UUID, users: Sequence[uuid.UUID]) -> None:
    with engine.begin() as connection:
        for table in MUTABLE_TABLES:
            connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        for table in MUTABLE_TABLES:
            if table not in {"governance.audit_events"}:
                connection.execute(
                    text(f"DELETE FROM {table} WHERE customer_id = :customer"),
                    {"customer": customer},
                )
        connection.execute(
            text("DELETE FROM governance.audit_events WHERE customer_id = :customer"),
            {"customer": customer},
        )
        for table in MUTABLE_TABLES:
            connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        connection.execute(
            text("DELETE FROM identity.customer_access WHERE customer_id = :customer"),
            {"customer": customer},
        )
        connection.execute(
            text(
                "DELETE FROM identity.user_roles "
                "WHERE user_id = ANY(CAST(:users AS uuid[]))"
            ),
            {"users": list(users)},
        )
        connection.execute(
            text("DELETE FROM identity.users WHERE id = ANY(CAST(:users AS uuid[]))"),
            {"users": list(users)},
        )
        connection.execute(
            text("DELETE FROM customers.organizations WHERE id = :customer"),
            {"customer": customer},
        )


def _create_user(
    connection: Any, customer: uuid.UUID, roles: Sequence[str]
) -> tuple[uuid.UUID, str]:
    user_id = uuid.uuid4()
    email = f"m7ab-{user_id.hex[:10]}@test.local"
    connection.execute(
        text(
            "INSERT INTO identity.users (id, email, display_name) "
            "VALUES (:id, :email, :email)"
        ),
        {"id": user_id, "email": email},
    )
    for role in roles:
        connection.execute(
            text(
                "INSERT INTO identity.user_roles (user_id, role_name) "
                "VALUES (:id, :role) ON CONFLICT DO NOTHING"
            ),
            {"id": user_id, "role": role},
        )
    connection.execute(
        text(
            "INSERT INTO identity.customer_access "
            "(user_id, customer_id, access_level) VALUES (:id, :customer, 'write')"
        ),
        {"id": user_id, "customer": customer},
    )
    return user_id, email


def _seed_feed(connection: Any, customer: uuid.UUID) -> uuid.UUID:
    scope = f"customer:{customer}"
    mcp_id = uuid.uuid4()
    source_id = uuid.uuid4()
    item_id = uuid.uuid4()
    connection.execute(
        text(
            "INSERT INTO intel.mcp_sources ("
            "id, customer_id, scope_key, url, auth_mode, auth_secret_ref, "
            "tool_allowlist, sync_schedule, enabled, source_reliability, status) "
            "VALUES (:id, :customer, :scope, 'https://intel.threadlinqs.com/mcp', "
            "'token_header', 'vault://m7ab/rework/source', "
            "ARRAY['list_reports'], '*/15 * * * *', true, 'B', 'ACTIVE')"
        ),
        {"id": mcp_id, "customer": customer, "scope": scope},
    )
    connection.execute(
        text(
            "INSERT INTO intel.feed_sources ("
            "id, customer_id, scope_key, mcp_source_id, channel_key, "
            "source_reliability, status) VALUES ("
            ":id, :customer, :scope, :mcp, 'primary', 'B', 'ACTIVE')"
        ),
        {"id": source_id, "customer": customer, "scope": scope, "mcp": mcp_id},
    )
    connection.execute(
        text(
            "INSERT INTO intel.feed_items ("
            "id, customer_id, scope_key, source_id, external_id, content_digest, "
            "raw, tlp) VALUES ("
            ":id, :customer, :scope, :source, 'rework-report', :digest, "
            "CAST(:raw AS jsonb), 'CLEAR')"
        ),
        {
            "id": item_id,
            "customer": customer,
            "scope": scope,
            "source": source_id,
            "digest": "a" * 64,
            "raw": json.dumps(
                {
                    "title": "M7-AB rework report",
                    "indicators": ["198.51.100.10"],
                    "ttps": ["T1071"],
                    "references": ["https://example.invalid/rework"],
                }
            ),
        },
    )
    return item_id


def _session(
    engine: Engine, customer: uuid.UUID, user_id: uuid.UUID | None = None
) -> Session:
    session = Session(bind=engine)
    session.execute(
        text("SELECT set_config('app.customer_ids', :ids, true)"),
        {"ids": str(customer)},
    )
    if user_id is not None:
        session.execute(
            text("SELECT set_config('app.user_id', :user, true)"),
            {"user": str(user_id)},
        )
    return session


def _identity(
    user: tuple[uuid.UUID, str], roles: Sequence[str], customer: uuid.UUID
) -> Identity:
    return Identity(
        user_id=user[0],
        email=user[1],
        display_name=user[1],
        roles=tuple(roles),
        customer_ids=(customer,),
    )


@pytest.fixture(scope="module")
def database() -> Iterator[tuple[Engine, Engine]]:
    assert RUNTIME_URL and MIGRATOR_URL
    migrator = create_engine(MIGRATOR_URL)
    runtime = create_engine(RUNTIME_URL)
    try:
        _ensure_head(migrator)
        yield migrator, runtime
    finally:
        migrator.dispose()
        runtime.dispose()


@pytest.fixture
def harness(database: tuple[Engine, Engine]) -> Iterator[dict[str, Any]]:
    migrator, runtime = database
    customer = uuid.uuid4()
    users: list[uuid.UUID] = []
    try:
        with migrator.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO customers.organizations "
                    "(id, name, sector, geo, platforms, siem) VALUES "
                    "(:id, 'M7-AB rework tenant', 'aviation', "
                    "ARRAY['Kazakhstan'], ARRAY['synthetic'], 'qradar')"
                ),
                {"id": customer},
            )
            for role in ("ANALYST", "REVIEWER", "CUSTOMER_STEWARD"):
                connection.execute(
                    text(
                        "INSERT INTO identity.roles (name) VALUES (:role) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {"role": role},
                )
            proposer = _create_user(
                connection, customer, ("ANALYST", "CUSTOMER_STEWARD")
            )
            reviewer = _create_user(
                connection, customer, ("REVIEWER", "CUSTOMER_STEWARD")
            )
            users.extend((proposer[0], reviewer[0]))
            item_id = _seed_feed(connection, customer)

        settings = build_settings(
            app_env=AppEnv.DEVELOPMENT,
            enable_dev_identity=True,
            database_url=RUNTIME_URL,
        )
        app = create_app(settings)
        parent = APIRouter(prefix=BASE)
        parent.include_router(feed_router)
        app.include_router(parent)
        with TestClient(app) as client:
            yield {
                "customer": customer,
                "proposer": proposer,
                "reviewer": reviewer,
                "item": item_id,
                "client": client,
                "migrator": migrator,
                "runtime": runtime,
            }
    finally:
        _purge(migrator, customer, users)


@db
def test_m7a_repeated_proposal_is_an_idempotent_201(harness: dict[str, Any]) -> None:
    client: TestClient = harness["client"]
    headers = {"X-Dev-User": harness["proposer"][1]}
    body = {"itemId": str(harness["item"])}

    first = client.post(
        f"{BASE}/customers/{harness['customer']}/feed-proposals",
        json=body,
        headers=headers,
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"{BASE}/customers/{harness['customer']}/feed-proposals",
        json=body,
        headers=headers,
    )
    assert second.status_code == 201, second.text
    assert [row["id"] for row in second.json()] == [
        row["id"] for row in first.json()
    ]
    with harness["migrator"].connect() as connection:
        stored = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM intel.feed_item_ratings "
                    "WHERE customer_id = :customer AND record_kind = 'PROPOSAL'"
                ),
                {"customer": harness["customer"]},
            ).scalar_one()
        )
    assert stored == 2


@db
def test_m7b_upload_under_a_foreign_thread_is_not_found(
    harness: dict[str, Any],
) -> None:
    proposer = _identity(
        harness["proposer"], ("ANALYST", "CUSTOMER_STEWARD"), harness["customer"]
    )
    customer = harness["customer"]
    payload = LOG_LINE.encode("utf-8")
    with _session(harness["runtime"], customer, proposer.user_id) as session:
        thread = create_thread(
            session,
            proposer,
            customer_id=customer,
            body=ThreadCreateIn(title="rework thread A"),
        )
        message = append_message(
            session,
            proposer,
            customer_id=customer,
            thread_id=thread.id,
            body=ChatMessageIn(
                threadId=thread.id, role="user", content="please onboard"
            ),
        )
        upload = store_upload(
            session,
            proposer,
            customer_id=customer,
            thread_id=thread.id,
            message_id=message.id,
            body=UploadIn(
                filename="rework.log",
                contentType="text/plain",
                contentBase64=base64.b64encode(payload).decode("ascii"),
            ),
        )
        other = create_thread(
            session,
            proposer,
            customer_id=customer,
            body=ThreadCreateIn(title="rework thread B"),
        )
        with pytest.raises(NotFoundError):
            analyze_upload(
                session,
                proposer,
                customer_id=customer,
                thread_id=other.id,
                upload_id=upload.id,
                request=SuggestionRequest(),
                port=MockFieldSuggestionPort(),
            )
        session.rollback()


@db
def test_m7b_revoked_author_access_denies_accept_without_writes(
    harness: dict[str, Any],
) -> None:
    proposer = _identity(
        harness["proposer"], ("ANALYST", "CUSTOMER_STEWARD"), harness["customer"]
    )
    reviewer = _identity(
        harness["reviewer"], ("REVIEWER", "CUSTOMER_STEWARD"), harness["customer"]
    )
    customer = harness["customer"]
    with _session(harness["runtime"], customer, proposer.user_id) as session:
        thread = create_thread(
            session,
            proposer,
            customer_id=customer,
            body=ThreadCreateIn(title="rework revoke thread"),
        )
        message = append_message(
            session,
            proposer,
            customer_id=customer,
            thread_id=thread.id,
            body=ChatMessageIn(
                threadId=thread.id, role="user", content="please onboard"
            ),
        )
        upload = store_upload(
            session,
            proposer,
            customer_id=customer,
            thread_id=thread.id,
            message_id=message.id,
            body=UploadIn(
                filename="rework.log",
                contentType="text/plain",
                contentBase64=base64.b64encode(LOG_LINE.encode("utf-8")).decode("ascii"),
            ),
        )
        suggestion = analyze_upload(
            session,
            proposer,
            customer_id=customer,
            thread_id=thread.id,
            upload_id=upload.id,
            request=SuggestionRequest(),
            port=MockFieldSuggestionPort(),
        )
        session.commit()

    with harness["migrator"].begin() as connection:
        connection.execute(
            text(
                "DELETE FROM identity.customer_access "
                "WHERE user_id = :user AND customer_id = :customer"
            ),
            {"user": proposer.user_id, "customer": customer},
        )

    with (
        _session(harness["runtime"], customer, reviewer.user_id) as session,
        pytest.raises(ForbiddenError),
    ):
        decide_suggestion(
            session,
            reviewer,
            customer_id=customer,
            suggestion_id=suggestion.id,
            request=RevisionProposalRequest(
                suggestionId=suggestion.id,
                expectedRevisionId=suggestion.id,
                decision="ACCEPT",
                rationale="revoked author must not be used",
            ),
        )
        session.commit()

    with harness["migrator"].connect() as connection:
        inventory = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM customers.inventory_revisions "
                    "WHERE customer_id = :customer"
                ),
                {"customer": customer},
            ).scalar_one()
        )
        declarations = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM m6.environment_declarations "
                    "WHERE customer_id = :customer"
                ),
                {"customer": customer},
            ).scalar_one()
        )
        accepted = int(
            connection.execute(
                text(
                    "SELECT count(*) FROM governance.audit_events "
                    "WHERE customer_id = :customer "
                    "AND action = 'FIELD_SUGGESTION_ACCEPTED'"
                ),
                {"customer": customer},
            ).scalar_one()
        )
    assert (inventory, declarations, accepted) == (0, 0, 0)
