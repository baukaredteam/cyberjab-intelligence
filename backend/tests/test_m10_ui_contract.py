"""M10-07 contract: M10 hunt routes are published additively for the UI.

The hidden M10-06 hunt routes and the M10-02 log-onboarding routes are part of
the analyst contract; the queue projection carries the CAS token the reviewer
UI must echo back on a decision, while the frozen card DTO stays unchanged.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from app.core.auth import Identity
from app.main import create_app
from app.modules.hunting import review_service
from app.modules.hunting.contracts import (
    HuntAdmiralty,
    HuntAqlDraft,
    HuntEvidenceQuote,
    HuntHypothesisCard,
)
from app.modules.hunting.review_service import (
    HuntHypothesisView,
    InMemoryHuntReviewStore,
    queue_hypotheses,
    record_generated_hypothesis_author,
)
from tests.conftest import build_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
SNAPSHOT = BACKEND_DIR.parent / "contracts" / "analyst" / "openapi.json"

M10_HUNT_PATHS = {
    "/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/queue",
    "/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}",
    "/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/"
    "{hypothesis_id}/decisions",
}
M10_ONBOARDING_PATHS = {
    "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads",
    "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads/"
    "{upload_id}/structure",
    "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads/"
    "{upload_id}/redaction-confirmations",
    "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads/"
    "{upload_id}/proposals",
    "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/suggestions/"
    "{suggestion_id}",
    "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/suggestions/"
    "{suggestion_id}/preview",
    "/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/suggestions/"
    "{suggestion_id}/decisions",
}


def _contract() -> dict[str, Any]:
    assert SNAPSHOT.exists()
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def _card() -> HuntHypothesisCard:
    digest = "a" * 64
    return HuntHypothesisCard(
        id=uuid.UUID("00000000-0000-4000-8000-000000001001"),
        customerId=uuid.UUID("00000000-0000-4000-8000-000000001002"),
        reportId=uuid.UUID("00000000-0000-4000-8000-000000001003"),
        reportDigest=digest,
        techniqueId="T1059.001",
        logSourceType="Windows Sysmon",
        statement="Synthetic hunt statement for the UI contract.",
        evidence=[
            HuntEvidenceQuote(
                quote="Synthetic verified sentence.",
                reportRevisionId=uuid.UUID("00000000-0000-4000-8000-000000001004"),
                reportDigest=digest,
                verified=True,
            )
        ],
        admiralty=HuntAdmiralty(
            sourceReliability="B", informationCredibility="3", confidence="LOW"
        ),
        aqlDraft=HuntAqlDraft(
            query="SELECT * FROM events",
            mapping=[],
            staticCheck="PASS",
            note="draft only",
        ),
        status="PROPOSED",
        contentDigest="b" * 64,
        createdAt=datetime(2026, 12, 17, 8, 0, tzinfo=UTC),
    )


def test_m10_routes_are_in_the_frozen_contract_and_match_the_app() -> None:
    contract = _contract()
    paths = contract["paths"]
    assert set(paths) >= M10_HUNT_PATHS
    assert set(paths) >= M10_ONBOARDING_PATHS
    assert set(
        paths["/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/queue"]
    ) == {"get"}
    assert set(
        paths[
            "/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/"
            "{hypothesis_id}/decisions"
        ]
    ) == {"post"}
    assert create_app(build_settings()).openapi() == contract


def test_hunt_queue_exposes_revision_id_without_widening_the_card_dto() -> None:
    card = _card()
    store = InMemoryHuntReviewStore()
    revision = uuid.UUID("00000000-0000-4000-8000-000000001010")
    store.add(card, revision_id=revision)
    identity = Identity(
        user_id=uuid.UUID("00000000-0000-4000-8000-000000001020"),
        email="analyst@example.test",
        display_name="Analyst",
        roles=("ANALYST",),
        customer_ids=(card.customerId,),
    )
    queue = queue_hypotheses(identity, customer_id=card.customerId, store=store)
    assert len(queue) == 1
    assert isinstance(queue[0], HuntHypothesisView)
    assert queue[0].revisionId == revision
    assert queue[0].id == card.id
    # The frozen card DTO keeps its exact key set (no revisionId leak).
    assert "revisionId" not in card.model_dump(mode="json")


def test_generation_hook_records_author_once(monkeypatch: pytest.MonkeyPatch) -> None:
    card = _card()
    author = uuid.UUID("00000000-0000-4000-8000-000000001030")
    event_id = uuid.UUID("00000000-0000-4000-8000-000000001031")
    store = InMemoryHuntReviewStore()
    store.add(card)
    calls: list[tuple[Any, uuid.UUID, uuid.UUID, uuid.UUID]] = []

    def fake_record(
        session: Any,
        *,
        customer_id: uuid.UUID,
        hypothesis_id: uuid.UUID,
        author_id: uuid.UUID,
    ) -> uuid.UUID:
        calls.append((session, customer_id, hypothesis_id, author_id))
        return event_id

    monkeypatch.setattr(review_service, "record_hypothesis_author", fake_record)
    session = cast(Any, object())
    first = record_generated_hypothesis_author(
        session,
        customer_id=card.customerId,
        hypothesis_id=card.id,
        author_id=author,
        store=store,
    )
    assert first == event_id
    assert calls == [(session, card.customerId, card.id, author)]

    store.authors[(card.customerId, card.id)] = author
    second = record_generated_hypothesis_author(
        session,
        customer_id=card.customerId,
        hypothesis_id=card.id,
        author_id=author,
        store=store,
    )
    assert second == author
    assert len(calls) == 1


def test_queue_and_detail_contract_carry_revision_id() -> None:
    schemas = _contract()["components"]["schemas"]
    for name in ("HuntHypothesisView",):
        assert name in schemas
        assert "revisionId" in schemas[name]["properties"]
        assert "statement" in schemas[name]["properties"]
    queue_get = _contract()["paths"][
        "/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/queue"
    ]["get"]
    detail_get = _contract()["paths"][
        "/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}"
    ]["get"]
    assert queue_get["responses"]["200"]["content"]["application/json"]["schema"]
    assert detail_get["responses"]["200"]["content"]["application/json"]["schema"]
