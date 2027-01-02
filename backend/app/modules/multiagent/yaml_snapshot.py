"""Deterministic YAML snapshot from pinned revisions (M15-02, OQ-09).

The snapshot is not a second source of truth: it is a pure render of the three
pinned revisions the caller already loaded (report, inventory, PIR). Same
pinned revisions in, byte-identical YAML and digest out; a changed
``inventoryRevisionId`` changes the digest. Nothing here reads the database or
opens a network connection -- the function takes plain closed DTOs, so a read
of the relational memory store is not merely avoided, it is impossible.

The rendered YAML is tenant-free: it carries revision ids, digests and the
catalog lists a hunt needs, never ``customer_id``/``customerId``/``tenant_id``.
The tenant fence lives server-side in the caller and in RLS.
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.multiagent.contracts import DIGEST_PATTERN, TenantYamlSnapshot

SNAPSHOT_SCHEMA_VERSION = 1
_YAML_WIDTH = 100


class PinnedReport(BaseModel):
    """The pinned report revision: ids, digest and its log source types."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    revisionId: uuid.UUID
    digest: str = Field(pattern=DIGEST_PATTERN)
    version: int = Field(ge=1)
    logSourceTypes: tuple[str, ...] = ()

    @field_validator("logSourceTypes")
    @classmethod
    def _bounded(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        _check_terms(value, limit=32)
        return value


class PinnedInventory(BaseModel):
    """The pinned inventory revision: available sources and fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    revisionId: uuid.UUID
    digest: str = Field(pattern=DIGEST_PATTERN)
    version: int = Field(ge=1)
    logSourceTypes: tuple[str, ...] = ()
    fieldNames: tuple[str, ...] = ()

    @field_validator("logSourceTypes")
    @classmethod
    def _bounded_sources(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        _check_terms(value, limit=64)
        return value

    @field_validator("fieldNames")
    @classmethod
    def _bounded_fields(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        _check_terms(value, limit=512)
        return value


class PinnedPir(BaseModel):
    """The pinned PIR revision: the analyst's standing priorities."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    revisionId: uuid.UUID
    digest: str = Field(pattern=DIGEST_PATTERN)
    version: int = Field(ge=1)
    priorities: tuple[str, ...] = ()

    @field_validator("priorities")
    @classmethod
    def _bounded(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        _check_terms(value, limit=32)
        return value


def _check_terms(values: tuple[str, ...], *, limit: int) -> None:
    if len(values) > limit:
        raise ValueError("too many entries in the pinned snapshot")
    for value in values:
        if not 1 <= len(value) <= 120:
            raise ValueError("a pinned snapshot entry is out of bounds")


def _canonical_terms(values: tuple[str, ...]) -> list[str]:
    """A stable order and no duplicates: the same revision renders the same bytes."""
    return sorted(set(values))


def _revision(model: PinnedReport | PinnedInventory | PinnedPir) -> dict[str, Any]:
    return {
        "revisionId": str(model.revisionId),
        "digest": model.digest,
        "version": model.version,
    }


def _document(
    *,
    report: PinnedReport,
    inventory: PinnedInventory,
    pir: PinnedPir,
) -> dict[str, Any]:
    return {
        "schemaVersion": SNAPSHOT_SCHEMA_VERSION,
        "report": {
            **_revision(report),
            "logSourceTypes": _canonical_terms(report.logSourceTypes),
        },
        "inventory": {
            **_revision(inventory),
            "logSourceTypes": _canonical_terms(inventory.logSourceTypes),
            "fieldNames": _canonical_terms(inventory.fieldNames),
        },
        "pir": {
            **_revision(pir),
            "priorities": _canonical_terms(pir.priorities),
        },
    }


def render_yaml_snapshot(
    *,
    customer_id: uuid.UUID,
    report: PinnedReport,
    inventory: PinnedInventory,
    pir: PinnedPir,
) -> TenantYamlSnapshot:
    """Render the pinned context; the same revisions always give the same bytes."""
    text = yaml.safe_dump(
        _document(report=report, inventory=inventory, pir=pir),
        sort_keys=True,
        default_flow_style=False,
        allow_unicode=True,
        width=_YAML_WIDTH,
    )
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return TenantYamlSnapshot(
        yaml=text,
        digest=digest,
        customerId=customer_id,
        reportRevisionId=report.revisionId,
        inventoryRevisionId=inventory.revisionId,
        pirRevisionId=pir.revisionId,
    )


__all__ = [
    "SNAPSHOT_SCHEMA_VERSION",
    "PinnedInventory",
    "PinnedPir",
    "PinnedReport",
    "render_yaml_snapshot",
]
