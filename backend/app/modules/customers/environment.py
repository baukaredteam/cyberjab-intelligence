"""Bounded ADEF environment declarations as immutable revisions (M6-R4-A).

Parsing reuses `app.core.parsing` unchanged: 1 MiB, depth 20, 10 000 keys,
25 000 nodes, a 5 s budget, no YAML anchors/aliases and duplicate-key rejection.
A YAML anchor/alias node is not `fields[].aliases`: the latter is a bounded list
of field synonyms and is part of the declaration, while a YAML alias node is
refused before the document can become a mapping.

The scope key is derived on the server from the customer id; a client never
supplies it. Revisions are append-only: the same digest at the head is a no-op,
changed content appends the next revision, and a stale `expected_revision`
raises a conflict (409 at the interface).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.core.parsing import BoundedParseError, load_bounded_yaml
from app.modules.customers.approval_service import lock_revision_writes
from app.modules.customers.importing import (
    UNSAFE_TEXT_MARKERS,
    assert_safe_content,
    canonical_digest,
)

DECLARATION_VERSION = 1
MAX_NAME = 120
MAX_SOURCES = 100
MAX_FIELDS = 500
MAX_ALIASES = 20
MAX_VALUES = 200

FieldType = Literal["text", "number", "boolean", "timestamp", "enum"]
Provenance = Literal["declared", "corrected"]
ParseFailure = Literal[
    "SIZE_LIMIT",
    "DEPTH_LIMIT",
    "KEY_LIMIT",
    "YAML_ALIAS",
    "DUPLICATE_KEY",
    "UNSAFE_TEXT",
]

__all__ = [
    "DECLARATION_VERSION",
    "UNSAFE_TEXT_MARKERS",
    "DeclarationCommitOutcome",
    "DeclarationParseError",
    "DeclarationSummaryOut",
    "DeclaredField",
    "DeclaredSource",
    "EnvironmentDeclarationIn",
    "canonical_digest",
    "commit_environment_declaration",
    "declaration_digest",
    "declaration_scope_key",
    "get_declaration_summary",
    "latest_declaration",
    "normalize_declaration",
    "parse_environment_declaration",
]


class DeclarationParseError(BoundedParseError):
    """A bounded-parser failure with a stable, non-provider failure code."""

    def __init__(self, code: ParseFailure, message: str) -> None:
        super().__init__(message)
        self.code = code


def _limit_code(message: str) -> ParseFailure:
    lowered = message.lower()
    if "alias" in lowered:
        return "YAML_ALIAS"
    if "duplicate" in lowered:
        return "DUPLICATE_KEY"
    if "nesting" in lowered:
        return "DEPTH_LIMIT"
    if "keys" in lowered:
        return "KEY_LIMIT"
    # Byte size, node bombs and the parse budget are composition limits: the
    # bounded parser reports them all before schema validation can run.
    return "SIZE_LIMIT"


class DeclaredField(BaseModel):
    """One declared field; `aliases` are synonyms, never YAML anchors."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME)
    type: FieldType
    aliases: list[str] = Field(default_factory=list, max_length=MAX_ALIASES)
    values: list[str] = Field(default_factory=list, max_length=MAX_VALUES)


class DeclaredSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME)
    scope: str = Field(min_length=1, max_length=MAX_NAME)
    fields: list[str] = Field(min_length=1, max_length=MAX_FIELDS)


class EnvironmentDeclarationIn(BaseModel):
    """A bounded ADEF declaration subset; unknown keys are refused (422)."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    sources: list[DeclaredSource] = Field(min_length=1, max_length=MAX_SOURCES)
    fields: list[DeclaredField] = Field(min_length=1, max_length=MAX_FIELDS)
    provenance: Provenance = "declared"

    @model_validator(mode="after")
    def _check_references(self) -> EnvironmentDeclarationIn:
        field_names = [field.name for field in self.fields]
        if len(field_names) != len(set(field_names)):
            raise ValueError("field names must be unique within a declaration")
        source_names = [source.name for source in self.sources]
        if len(source_names) != len(set(source_names)):
            raise ValueError("source names must be unique within a declaration")
        known = set(field_names)
        for source in self.sources:
            unknown = sorted(set(source.fields) - known)
            if unknown:
                raise ValueError(
                    f"source {source.name!r} references undeclared fields: "
                    + ", ".join(unknown)
                )
        for field in self.fields:
            if len(field.aliases) != len(set(field.aliases)):
                raise ValueError(f"field {field.name!r} has duplicate aliases")
            if any(not alias for alias in field.aliases):
                raise ValueError(f"field {field.name!r} has an empty alias")
        return self


class DeclarationSummaryOut(BaseModel):
    """Read-only projection consumed by the environment check and generator."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    revisionNo: int
    declarationDigest: str
    sourceNames: list[str]
    fieldNames: list[str]
    createdAt: datetime


@dataclass(frozen=True)
class DeclarationCommitOutcome:
    summary: DeclarationSummaryOut
    created: bool


def declaration_scope_key(customer_id: uuid.UUID) -> str:
    """The scope is server-derived; a client cannot choose it."""
    return f"customer:{customer_id}"


def normalize_declaration(
    declaration: EnvironmentDeclarationIn,
) -> dict[str, Any]:
    """Deterministic projection for the digest and JSONB storage.

    Names are sorted and aliases are sorted/deduplicated, so key order and list
    order in the source document cannot change the digest.
    """
    return {
        "version": declaration.version,
        "provenance": declaration.provenance,
        "sources": [
            {
                "name": source.name,
                "scope": source.scope,
                "fields": sorted(set(source.fields)),
            }
            for source in sorted(declaration.sources, key=lambda item: item.name)
        ],
        "fields": [
            {
                "name": field.name,
                "type": field.type,
                "aliases": sorted(set(field.aliases)),
                "values": list(field.values),
            }
            for field in sorted(declaration.fields, key=lambda item: item.name)
        ],
    }


def declaration_digest(declaration: EnvironmentDeclarationIn) -> str:
    return canonical_digest(normalize_declaration(declaration), allow_nan=False)


def parse_environment_declaration(raw: bytes) -> EnvironmentDeclarationIn:
    """Parse bounded YAML and validate the ADEF subset; never widen a limit."""
    try:
        data = load_bounded_yaml(raw)
    except BoundedParseError as exc:
        raise DeclarationParseError(_limit_code(str(exc)), str(exc)) from exc
    try:
        assert_safe_content(data)
    except BoundedParseError as exc:
        raise DeclarationParseError("UNSAFE_TEXT", str(exc)) from exc
    return EnvironmentDeclarationIn.model_validate(data)


def _summary(row: Mapping[str, Any]) -> DeclarationSummaryOut:
    source_names = cast(Sequence[str], row["source_names"])
    field_names = cast(Sequence[str], row["field_names"])
    return DeclarationSummaryOut(
        id=cast(uuid.UUID, row["id"]),
        customerId=cast(uuid.UUID, row["customer_id"]),
        revisionNo=int(cast(int, row["revision_no"])),
        declarationDigest=str(row["declaration_digest"]),
        sourceNames=list(source_names),
        fieldNames=list(field_names),
        createdAt=cast(datetime, row["created_at"]),
    )


def _rows(
    session: Session, scope_key: str, customer_ids: Sequence[uuid.UUID]
) -> list[Mapping[str, Any]]:
    result = session.execute(
        text(
            "SELECT id, customer_id, revision_no, declaration_digest, scope_key, "
            "source_names, field_names, provenance, created_at "
            "FROM m6.authorized_declarations("
            "  CAST(:scope_key AS text), CAST(:customer_ids AS uuid[])) "
            "ORDER BY revision_no"
        ),
        {"scope_key": scope_key, "customer_ids": list(customer_ids)},
    )
    return [cast(Mapping[str, Any], row) for row in result.mappings().all()]


def latest_declaration(
    session: Session,
    *,
    customer_id: uuid.UUID,
    allowed_customer_ids: Sequence[uuid.UUID],
) -> DeclarationSummaryOut | None:
    """The head revision for one customer, or None when nothing is declared."""
    if customer_id not in set(allowed_customer_ids):
        raise NotFoundError("Customer not found")
    rows = _rows(session, declaration_scope_key(customer_id), [customer_id])
    return _summary(rows[-1]) if rows else None


def get_declaration_summary(
    session: Session,
    *,
    customer_id: uuid.UUID,
    revision_id: uuid.UUID,
    allowed_customer_ids: Sequence[uuid.UUID],
) -> DeclarationSummaryOut:
    """Read one exact revision; a foreign revision is a 404, not a 403."""
    if customer_id not in set(allowed_customer_ids):
        raise NotFoundError("Declaration not found")
    rows = _rows(session, declaration_scope_key(customer_id), [customer_id])
    for row in rows:
        if cast(uuid.UUID, row["id"]) == revision_id:
            return _summary(row)
    raise NotFoundError("Declaration not found")


def commit_environment_declaration(
    session: Session,
    *,
    customer_id: uuid.UUID,
    allowed_customer_ids: Sequence[uuid.UUID],
    declaration: EnvironmentDeclarationIn,
    expected_revision: int | None = None,
) -> DeclarationCommitOutcome:
    """Append the next revision under CAS and the shared revision lock.

    The same digest at the head is idempotent (no new row); changed content
    appends exactly one row. A caller that names an older `expected_revision`
    gets a conflict instead of silently overwriting a newer declaration.
    """
    if customer_id not in set(allowed_customer_ids):
        raise NotFoundError("Customer not found")

    scope_key = declaration_scope_key(customer_id)
    lock_revision_writes(session, customer_id, "environment-declaration")
    rows = _rows(session, scope_key, [customer_id])
    current_no = int(cast(int, rows[-1]["revision_no"])) if rows else 0

    if expected_revision is not None and expected_revision != current_no:
        raise ConflictError("Stale declaration: a newer revision exists")

    digest = declaration_digest(declaration)
    if rows and str(rows[-1]["declaration_digest"]) == digest:
        return DeclarationCommitOutcome(summary=_summary(rows[-1]), created=False)

    normalized = normalize_declaration(declaration)
    revision_id = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO m6.environment_declarations ("
            "id, customer_id, revision_no, declaration_digest, scope_key, "
            "source_names, field_names, provenance, declaration) VALUES ("
            ":id, :customer_id, :revision_no, :digest, :scope_key, "
            ":source_names, :field_names, :provenance, CAST(:declaration AS jsonb))"
        ),
        {
            "id": revision_id,
            "customer_id": customer_id,
            "revision_no": current_no + 1,
            "digest": digest,
            "scope_key": scope_key,
            "source_names": sorted(source.name for source in declaration.sources),
            "field_names": sorted(field.name for field in declaration.fields),
            "provenance": declaration.provenance,
            "declaration": json.dumps(normalized, sort_keys=True),
        },
    )
    for row in _rows(session, scope_key, [customer_id]):
        if cast(uuid.UUID, row["id"]) == revision_id:
            return DeclarationCommitOutcome(summary=_summary(row), created=True)
    # The row was inserted under the same transaction; a missing projection row
    # is a database inconsistency, not a client error.
    raise RuntimeError("the declaration revision was not readable after insert")
