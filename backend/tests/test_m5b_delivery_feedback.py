"""M5-B delivery history and feedback hook: human fact, DRAFT task, zero egress."""

from __future__ import annotations

import hashlib
import os
import socket
import uuid
from collections.abc import Iterator
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.config import AppEnv
from app.interfaces.analyst_api.delivery_routes import router as delivery_router
from app.interfaces.analyst_api.export_routes import router as export_router
from app.main import create_app
from app.modules.products.feedback import (
    add_business_hours,
    audit_window,
    sla_verdict,
)
from tests.conftest import build_settings

RUNTIME_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATOR_URL = os.environ.get("TEST_DATABASE_URL_MIGRATOR")
BASE = "/api/analyst/v1"

pytestmark = pytest.mark.skipif(
    not RUNTIME_URL or not MIGRATOR_URL,
    reason="TEST_DATABASE_URL(_MIGRATOR) are not set",
)

ANALYST = {"X-Dev-User": "analyst@cyberjab.local"}
REVIEWER = {"X-Dev-User": "reviewer@cyberjab.local"}
LIMITED = {"X-Dev-User": "limited@cyberjab.local"}


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert RUNTIME_URL
    settings = build_settings(
        app_env=AppEnv.DEVELOPMENT,
        enable_dev_identity=True,
        database_url=RUNTIME_URL,
    )
    app = create_app(settings)
    # M5-E registers these routers in the shared analyst router; the slice mounts
    # them here so both flows are exercised end to end without touching M5-E.
    app.include_router(export_router)
    app.include_router(delivery_router)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def no_egress(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Block anything that is not the local test database, and record attempts."""
    calls: list[str] = []
    loopback = {"localhost", "127.0.0.1", "::1"}
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo
    real_create_connection = socket.create_connection

    def host_of(address: object) -> object:
        if isinstance(address, tuple) and address:
            return address[0]
        return address

    def guarded_connect(self: socket.socket, address: object) -> None:
        host = host_of(address)
        if str(host) not in loopback:
            calls.append(str(host))
            raise AssertionError("unexpected external network call")
        real_connect(self, address)  # type: ignore[arg-type]

    def guarded_getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        if str(host) not in loopback:
            calls.append(str(host))
            raise AssertionError("unexpected external network call")
        return real_getaddrinfo(host, *args, **kwargs)  # type: ignore[arg-type]

    def guarded_create_connection(
        address: object, *args: object, **kwargs: object
    ) -> socket.socket:
        host = host_of(address)
        if str(host) not in loopback:
            calls.append(str(host))
            raise AssertionError("unexpected external network call")
        return real_create_connection(address, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    return calls


def _me(client: TestClient, headers: dict[str, str]) -> str:
    body = client.get(f"{BASE}/me", headers=headers).json()
    return str(body["id"])


def _org_id(client: TestClient, name: str) -> str:
    rows = client.get(f"{BASE}/customers", headers=ANALYST).json()
    return next(row["id"] for row in rows if row["name"] == name)


def _fresh_match_revision(org_id: str) -> str:
    """Clone a well-formed MATCH revision for one tenant (same shape as a re-import)."""
    assert MIGRATOR_URL
    org = uuid.UUID(org_id)
    engine = create_engine(MIGRATOR_URL)
    revision_id = uuid.uuid4()
    digest = hashlib.sha256(revision_id.bytes).hexdigest()
    try:
        with engine.begin() as connection:
            current = connection.execute(
                text(
                    "SELECT mr.id, mr.match_id "
                    "FROM relevance.match_revisions mr "
                    "JOIN relevance.matches m ON m.id = mr.match_id "
                    "WHERE m.customer_id = :org AND mr.outcome = 'MATCH' "
                    "AND mr.factors <> '[]'::jsonb "
                    "ORDER BY mr.created_at DESC, mr.revision_no DESC LIMIT 1"
                ),
                {"org": org},
            ).one()
            next_no = int(
                connection.execute(
                    text(
                        "SELECT coalesce(max(revision_no), 0) + 1 "
                        "FROM relevance.match_revisions WHERE match_id = :match"
                    ),
                    {"match": current[1]},
                ).scalar_one()
            )
            connection.execute(
                text(
                    "INSERT INTO relevance.match_revisions "
                    "(id, match_id, customer_id, report_id, report_revision_id, "
                    "profile_revision_id, pir_revision_id, inventory_revision_id, "
                    "overrides_revision_id, revision_no, rule_version, outcome, "
                    "rationale, factors, content_digest, actor) "
                    "SELECT :new_id, match_id, customer_id, report_id, "
                    "report_revision_id, profile_revision_id, pir_revision_id, "
                    "inventory_revision_id, overrides_revision_id, :revision_no, "
                    "rule_version, outcome, rationale, factors, :digest, 'system' "
                    "FROM relevance.match_revisions WHERE id = :current"
                ),
                {
                    "new_id": revision_id,
                    "revision_no": next_no,
                    "digest": digest,
                    "current": current[0],
                },
            )
            connection.execute(
                text(
                    "UPDATE relevance.matches SET current_revision_id = :revision, "
                    "effective_revision_id = :revision WHERE id = :match"
                ),
                {"revision": revision_id, "match": current[1]},
            )
    finally:
        engine.dispose()
    return str(revision_id)


def _approved_analysis(
    client: TestClient, organization: str = "Northwind Aviation"
) -> dict[str, str]:
    org_id = _org_id(client, organization)
    match_revision_id = _fresh_match_revision(org_id)
    started = client.post(
        f"{BASE}/analyses",
        json={
            "match_revision_id": match_revision_id,
            "title": "Delivery flow",
            "statement": "Initial",
            "rationale": "Initial",
        },
        headers=ANALYST,
    ).json()
    edited = client.patch(
        f"{BASE}/analyses/{started['id']}/hypothesis",
        json={
            "expected_revision": started["hypothesis"]["current_revision"]["revision_no"],
            "statement": f"Deliverable {uuid.uuid4()}",
            "rationale": "Rationale",
            "alternatives": "Alternative",
            "criteria": "Criterion",
        },
        headers=ANALYST,
    ).json()
    revision = edited["hypothesis"]["current_revision"]
    submitted = client.post(
        f"{BASE}/analyses/{started['id']}/submit",
        json={"expected_revision": revision["revision_no"]},
        headers=ANALYST,
    )
    assert submitted.status_code == 200, submitted.text
    approved = client.post(
        f"{BASE}/analyses/{started['id']}/review-decisions",
        json={
            "revision_id": revision["id"],
            "decision": "APPROVE",
            "rationale": "Approved for delivery",
        },
        headers=REVIEWER,
    )
    assert approved.status_code == 200, approved.text
    return {
        "analysis_id": started["id"],
        "revision_id": revision["id"],
        "org_id": org_id,
    }


def _product(
    client: TestClient,
    analysis_id: str,
    *,
    title: str = "Delivery draft",
    drafter: dict[str, str] = ANALYST,
) -> dict[str, object]:
    created = client.post(
        f"{BASE}/products",
        json={"analysis_id": analysis_id, "title": title, "body": "Synthetic body."},
        headers=drafter,
    )
    assert created.status_code == 200, created.text
    return created.json()  # type: ignore[no-any-return]


def _revision_id(product: dict[str, object]) -> str:
    revision = product["current_revision"]
    assert isinstance(revision, dict)
    return str(revision["id"])


def _export(client: TestClient, product: dict[str, object]) -> dict[str, object]:
    revision = _revision_id(product)
    exported = client.post(
        f"{BASE}/products/{product['id']}/exports",
        json={
            "revision_id": revision,
            "expected_revision_id": revision,
            "format": "md",
        },
        headers=REVIEWER,
    )
    assert exported.status_code == 200, exported.text
    return exported.json()  # type: ignore[no-any-return]


def _deliver(
    client: TestClient,
    product: dict[str, object],
    export_id: str,
    *,
    actor_id: str | None = None,
    headers: dict[str, str] = REVIEWER,
    note: str | None = None,
    revision_id: str | None = None,
    expected_revision_id: str | None = None,
    extra: dict[str, object] | None = None,
) -> object:
    revision = revision_id or _revision_id(product)
    body: dict[str, object] = {
        "revision_id": revision,
        "export_id": export_id,
        "actor_id": actor_id or _me(client, headers),
        "expected_revision_id": expected_revision_id or revision,
    }
    if note is not None:
        body["note"] = note
    if extra:
        body.update(extra)
    return client.post(
        f"{BASE}/products/{product['id']}/deliveries", json=body, headers=headers
    )


def _scalar(sql: str, params: dict[str, object] | None = None) -> object:
    assert MIGRATOR_URL
    engine = create_engine(MIGRATOR_URL)
    try:
        with engine.connect() as connection:
            return connection.execute(text(sql), params or {}).scalar_one()
    finally:
        engine.dispose()


def _delivery_feedback_rows(delivery_id: str) -> tuple[int, int, int]:
    deliveries = int(
        _scalar(
            "SELECT count(*) FROM products.deliveries WHERE id = :id",
            {"id": delivery_id},
        )
    )
    feedbacks = int(
        _scalar(
            "SELECT count(*) FROM products.feedback_tasks WHERE delivery_id = :id",
            {"id": delivery_id},
        )
    )
    drafts = int(
        _scalar(
            "SELECT count(*) FROM products.feedback_tasks "
            "WHERE delivery_id = :id AND status = 'DRAFT'",
            {"id": delivery_id},
        )
    )
    return deliveries, feedbacks, drafts


def _product_counts(product_id: str) -> tuple[int, int, int]:
    deliveries = int(
        _scalar(
            "SELECT count(*) FROM products.deliveries WHERE product_id = :id",
            {"id": product_id},
        )
    )
    feedbacks = int(
        _scalar(
            "SELECT count(*) FROM products.feedback_tasks f "
            "JOIN products.deliveries d ON d.id = f.delivery_id "
            "WHERE d.product_id = :id",
            {"id": product_id},
        )
    )
    drafts = int(
        _scalar(
            "SELECT count(*) FROM products.feedback_tasks f "
            "JOIN products.deliveries d ON d.id = f.delivery_id "
            "WHERE d.product_id = :id AND f.status = 'DRAFT'",
            {"id": product_id},
        )
    )
    return deliveries, feedbacks, drafts


def _denied(sql: str, params: dict[str, object], customer_ids: str) -> str:
    """Run one write as cyberjab_app and return the SQLSTATE it raised."""
    assert RUNTIME_URL
    engine = create_engine(RUNTIME_URL)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                connection.execute(
                    text("SELECT set_config('app.customer_ids', :ids, true)"),
                    {"ids": customer_ids},
                )
                connection.execute(
                    text("SELECT set_config('app.user_id', :id, true)"),
                    {"id": "00000000-0000-4000-8000-000000000001"},
                )
                connection.execute(text(sql), params)
            except DBAPIError as error:
                transaction.rollback()
                return str(getattr(error.orig, "sqlstate", "") or error.orig)
            transaction.rollback()
    finally:
        engine.dispose()
    raise AssertionError(f"expected a denial for: {sql}")


def test_delivery_is_a_human_fact_and_opens_one_draft(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"])
    export = _export(client, product)
    reviewer_id = _me(client, REVIEWER)

    created = _deliver(
        client,
        product,
        str(export["id"]),
        actor_id=reviewer_id,
        note="Handed over https://intel.example.test/x and ops@example.test",
    )
    assert created.status_code == 201, created.text  # type: ignore[attr-defined]
    body = created.json()  # type: ignore[attr-defined]
    assert body["channel_code"] == "HUMAN_RECORDED"
    assert body["actor_id"] == reviewer_id
    assert body["feedback"]["status"] == "DRAFT"
    assert datetime.fromisoformat(body["feedback"]["due_at"]) > datetime.fromisoformat(
        body["occurred_at"]
    )
    assert "https://" not in body["note"]
    assert "@" not in body["note"]
    assert _delivery_feedback_rows(body["id"]) == (1, 1, 1)

    listed = client.get(
        f"{BASE}/products/{product['id']}/deliveries", headers=REVIEWER
    )
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [body["id"]]

    # The same artifact is a human fact recorded once, not duplicated.
    repeated = _deliver(
        client, product, str(export["id"]), actor_id=reviewer_id
    )
    assert repeated.status_code == 201, repeated.text  # type: ignore[attr-defined]
    assert repeated.json()["id"] == body["id"]  # type: ignore[attr-defined]
    assert _delivery_feedback_rows(body["id"]) == (1, 1, 1)

    assert (
        _denied(
            "UPDATE products.deliveries SET note = 'rewritten' WHERE id = :id",
            {"id": body["id"]},
            str(submitted["org_id"]),
        )
        == "42501"
    )
    assert (
        _denied(
            "DELETE FROM products.feedback_tasks WHERE delivery_id = :id",
            {"id": body["id"]},
            str(submitted["org_id"]),
        )
        == "42501"
    )


def test_delivery_refuses_the_author_and_foreign_scope(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"])
    export = _export(client, product)
    analyst_id = _me(client, ANALYST)

    own_author = _deliver(
        client, product, str(export["id"]), actor_id=analyst_id, headers=ANALYST
    )
    assert own_author.status_code == 403, own_author.text  # type: ignore[attr-defined]

    claimed = _deliver(client, product, str(export["id"]), actor_id=analyst_id)
    assert claimed.status_code == 403, claimed.text  # type: ignore[attr-defined]

    missing_export = _deliver(client, product, str(uuid.uuid4()))
    assert missing_export.status_code == 404, missing_export.text  # type: ignore[attr-defined]

    stale = _deliver(
        client,
        product,
        str(export["id"]),
        expected_revision_id=str(uuid.uuid4()),
    )
    assert stale.status_code == 409, stale.text  # type: ignore[attr-defined]
    assert stale.json()["message"] == "STALE_REVISION"  # type: ignore[attr-defined]

    # A second tenant hidden behind another product returns 404, not 403.
    other = _approved_analysis(client, "Meridian Fintech")
    foreign_product = _product(client, other["analysis_id"])
    foreign_export = _export(client, foreign_product)
    foreign = _deliver(
        client, foreign_product, str(foreign_export["id"]), headers=LIMITED
    )
    assert foreign.status_code == 404, foreign.text  # type: ignore[attr-defined]
    assert (
        client.get(
            f"{BASE}/products/{foreign_product['id']}/deliveries", headers=LIMITED
        ).status_code
        == 404
    )


def test_ten_exports_open_ten_drafts_without_egress(
    client: TestClient, no_egress: list[str]
) -> None:
    reviewer_id = _me(client, REVIEWER)
    product_ids: list[str] = []
    for index in range(10):
        submitted = _approved_analysis(client)
        product = _product(client, submitted["analysis_id"], title=f"Bulk {index}")
        export = _export(client, product)
        created = _deliver(
            client, product, str(export["id"]), actor_id=reviewer_id
        )
        assert created.status_code == 201, created.text  # type: ignore[attr-defined]
        product_ids.append(str(product["id"]))

    counts = [_product_counts(product_id) for product_id in product_ids]
    assert counts == [(1, 1, 1)] * 10

    outbox = _scalar("SELECT to_regclass('operations.outbox_events')")
    outbox_rows = (
        0
        if outbox is None
        else int(_scalar("SELECT count(*) FROM operations.outbox_events"))
    )
    assert outbox_rows == 0
    assert no_egress == []

    send_paths = [
        route.path
        for route in client.app.routes
        if "feedback" in getattr(route, "path", "")
    ]
    assert send_paths == []


def test_sla_is_measured_on_audit_events(client: TestClient) -> None:
    assert MIGRATOR_URL and RUNTIME_URL
    reviewer_id = _me(client, REVIEWER)
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"])
    export = _export(client, product)
    created = _deliver(client, product, str(export["id"]), actor_id=reviewer_id)
    assert created.status_code == 201, created.text  # type: ignore[attr-defined]
    body = created.json()  # type: ignore[attr-defined]

    detected = _scalar(
        "SELECT occurred_at FROM governance.audit_events "
        "WHERE action = 'product.delivery.recorded' "
        "AND payload ->> 'delivery_id' = :id",
        {"id": body["id"]},
    )
    assert isinstance(detected, datetime)

    def _triage(feedback_id: str, hours: int) -> datetime:
        triaged_at = add_business_hours(detected, hours)
        engine = create_engine(MIGRATOR_URL)
        try:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO governance.audit_events "
                        "(id, actor_id, action, object_type, object_id, "
                        "customer_id, correlation_id, payload, occurred_at) "
                        "VALUES (gen_random_uuid(), :actor, "
                        "'product.feedback.triaged', 'product', :product, "
                        ":customer, 'sla-test', CAST(:payload AS jsonb), :at)"
                    ),
                    {
                        "actor": reviewer_id,
                        "product": body["product_id"],
                        "customer": body["customer_id"],
                        "payload": (
                            '{"feedback_id": "' + feedback_id + '", '
                            '"delivery_id": "' + str(body["id"]) + '"}'
                        ),
                        "at": triaged_at,
                    },
                )
        finally:
            engine.dispose()
        return triaged_at

    def _window(feedback_id: str) -> tuple[datetime, datetime]:
        engine = create_engine(RUNTIME_URL)
        try:
            with Session(engine) as session, session.begin():
                session.execute(
                    text("SELECT set_config('app.customer_ids', :ids, true)"),
                    {"ids": str(body["customer_id"])},
                )
                session.execute(
                    text("SELECT set_config('app.user_id', :id, true)"),
                    {"id": reviewer_id},
                )
                window = audit_window(
                    session,
                    delivery_id=uuid.UUID(str(body["id"])),
                    feedback_id=uuid.UUID(feedback_id),
                )
        finally:
            engine.dispose()
        assert window is not None
        return window.detected_at, window.triaged_at

    # Within SLA: exactly two business hours from the recorded detection.
    _triage(str(body["feedback"]["id"]), 2)
    detected_at, triaged_at = _window(str(body["feedback"]["id"]))
    inside = sla_verdict(detected_at, triaged_at)
    assert inside.business_hours == 2.0
    assert inside.breached is False

    # A second delivery triaged after three business hours is a P1 breach.
    second_export = client.post(
        f"{BASE}/products/{product['id']}/exports",
        json={
            "revision_id": _revision_id(product),
            "expected_revision_id": _revision_id(product),
            "format": "json",
        },
        headers=REVIEWER,
    )
    assert second_export.status_code == 200, second_export.text
    second = _deliver(
        client, product, str(second_export.json()["id"]), actor_id=reviewer_id
    )
    assert second.status_code == 201, second.text  # type: ignore[attr-defined]
    second_body = second.json()  # type: ignore[attr-defined]
    _triage(str(second_body["feedback"]["id"]), 3)
    second_detected, second_triaged = _window(
        str(second_body["feedback"]["id"])
    )
    breach = sla_verdict(second_detected, second_triaged)
    assert breach.business_hours == 3.0
    assert breach.breached is True
    assert breach.severity == "P1"


def test_delivery_request_forbids_transport_fields(client: TestClient) -> None:
    submitted = _approved_analysis(client)
    product = _product(client, submitted["analysis_id"])
    export = _export(client, product)

    rejected = _deliver(
        client,
        product,
        str(export["id"]),
        extra={"provider": "live-provider", "transport": "smtp"},
    )
    assert rejected.status_code == 422, rejected.text  # type: ignore[attr-defined]
    assert _product_counts(str(product["id"]))[0] == 0
