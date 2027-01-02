"""M15-SVC-01 closed contracts for the background Threadlinqs sync worker.

The worker runs outside the request path: a scheduled entrypoint syncs the free
Threadlinqs discovery feed, buys each new or updated threat exactly once through
the shared global cache, and fans one deterministic hypothesis per client out of
the job context into the existing H1 queue. Everything here is ``extra="forbid"``
and frozen: an unknown field can never influence a credit decision, a digest or
a tenant.

Two invariants are structural:

* the client list and its approved inventory travel in ``JobContext`` only -- a
  tenant-looking field inside a feed item is data and never selects an address;
* ``CachedThreat`` is customer-free, so the shared global cache can never carry
  client data.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DIGEST_PATTERN = r"^[0-9a-f]{64}$"
TECHNIQUE_ID_PATTERN = r"^T\d{4}(?:\.\d{3})?$"
MAX_EXTERNAL_ID = 300
MAX_REASON_CODES = 32
MAX_APPROVED_TECHNIQUES = 64
MAX_CUSTOMERS_PER_JOB = 256

# One run either completes, stops fail-closed at a provider/budget boundary, or
# fails unexpectedly. ``STOPPED`` always carries a reason code and an audit row.
SyncStatus = Literal["COMPLETED", "STOPPED", "FAILED"]

# Closed stop/outcome vocabulary; the four ticket stops are api_cap_reached,
# rate_limited, credits_required and budget_stop.
SyncReasonCode = Literal[
    "ok",
    "no_new_data",
    "kill_switch",
    "budget_stop",
    "credits_required",
    "api_cap_reached",
    "rate_limited",
    "account_unavailable",
    "denied",
]

HypothesisVerdict = Literal["PASS", "FAIL"]


class ClientTarget(BaseModel):
    """One client the job fans out to; the tenant comes from the job context.

    ``approvedTechniques`` is the client's approved inventory as a bounded,
    closed list of technique ids; it is the only inventory input the
    deterministic generator reads and it never reaches the shared cache.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    reportRevisionId: uuid.UUID
    inventoryRevisionId: uuid.UUID
    inventoryDigest: str = Field(pattern=DIGEST_PATTERN)
    approvedTechniques: tuple[str, ...] = Field(
        default=(), max_length=MAX_APPROVED_TECHNIQUES
    )


class JobContext(BaseModel):
    """The scheduled job input: a run id and the client list, nothing else.

    The worker reads no client from a feed field; this list is the sole source
    of ``customerId`` for every fan-out.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    runId: uuid.UUID
    customers: tuple[ClientTarget, ...] = Field(
        min_length=1, max_length=MAX_CUSTOMERS_PER_JOB
    )


class SyncFeedItem(BaseModel):
    """One discovery summary; the free feed carries no report body.

    ``digest`` folds the fields that make an entry new or updated, so a changed
    title or publish time is a delta even when the external id is unchanged.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    externalId: str = Field(min_length=1, max_length=MAX_EXTERNAL_ID)
    publishedAt: datetime
    locked: bool = False
    digest: str = Field(pattern=DIGEST_PATTERN)
    title: str = ""


class CachedThreat(BaseModel):
    """One customer-free threat copy shared by every client.

    There is deliberately no ``customerId``: the shared global cache is
    customer-free by construction, and every client reads this same copy.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    externalId: str = Field(min_length=1, max_length=MAX_EXTERNAL_ID)
    payloadDigest: str = Field(pattern=DIGEST_PATTERN)
    publishedAt: datetime
    title: str = ""
    techniques: tuple[str, ...] = Field(default=(), max_length=MAX_APPROVED_TECHNIQUES)
    locked: bool = False
    source: str = Field(default="", max_length=64)


class HypothesisArtifact(BaseModel):
    """The deterministic hypothesis verdict a client's fan-out carries.

    The verdict, its reason codes and its score are computed by code; the LLM
    path is never on this route (0 LLM / 0 cloud).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    reportRevisionId: uuid.UUID
    inventoryRevisionId: uuid.UUID
    artifactId: uuid.UUID | None = None
    queueRef: str | None = Field(default=None, max_length=200)
    verdict: HypothesisVerdict
    reasonCodes: tuple[str, ...] = Field(default=(), max_length=MAX_REASON_CODES)
    score: int = Field(ge=0, le=100)


class ClientFanout(BaseModel):
    """One client's fan-out record: the client plus its deterministic artifact.

    ``customerId`` is copied from the job context; it is never derived from a
    feed field.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    customerId: uuid.UUID
    reportRevisionId: uuid.UUID
    inventoryRevisionId: uuid.UUID
    artifactId: uuid.UUID | None = None
    queueRef: str | None = Field(default=None, max_length=200)
    verdict: HypothesisVerdict
    reasonCodes: tuple[str, ...] = Field(default=(), max_length=MAX_REASON_CODES)
    score: int = Field(ge=0, le=100)


class SyncRun(BaseModel):
    """One sync run's durable outcome, shared by every client."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: uuid.UUID
    startedAt: datetime
    cursorBefore: str | None = Field(default=None, max_length=200)
    cursorAfter: str | None = Field(default=None, max_length=200)
    threatsFetched: int = Field(ge=0)
    creditsSpent: int = Field(ge=0)
    status: SyncStatus
    reasonCode: SyncReasonCode


__all__ = [
    "DIGEST_PATTERN",
    "MAX_APPROVED_TECHNIQUES",
    "MAX_CUSTOMERS_PER_JOB",
    "MAX_EXTERNAL_ID",
    "MAX_REASON_CODES",
    "TECHNIQUE_ID_PATTERN",
    "CachedThreat",
    "ClientFanout",
    "ClientTarget",
    "HypothesisArtifact",
    "HypothesisVerdict",
    "JobContext",
    "SyncFeedItem",
    "SyncReasonCode",
    "SyncRun",
    "SyncStatus",
]
