"""Immutable artifact store: validate, canonicalize, digest and append.

Writes go only through the `harness.append_artifact` definer; reads go only
through the tenant-scoped projections. `append_artifact` is idempotent on
`(run_id, artifact_type, digest)` and returns the existing row id on replay.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ValidationError
from app.modules.harness.contracts import (
    AdvanceArtifact,
    HarnessAdvanceBlocked,
    HarnessArtifactForbidden,
    RunContext,
    assert_safe_value,
    digest_body,
    sqlstate,
)

_ARTIFACT_COLUMNS = (
    "id, revision_id, customer_id, run_id, stage, artifact_type, schema_version, "
    "parent_artifact_id, body, digest, report_id, report_revision_id, report_digest, "
    "profile_revision_id, inventory_revision_id, status, created_by, created_at, "
    "updated_at"
)

# artifact_type -> (contract model, owning stage).
_CONTRACTS: dict[str, tuple[type[RunContext], str]] = {
    "RUN_CONTEXT": (RunContext, "S0"),
}


@dataclass(frozen=True)
class ValidatedArtifact:
    artifact_type: str
    stage: str
    schema_version: int
    parent_artifact_id: uuid.UUID | None
    body: dict[str, Any]
    digest: str
    report_id: uuid.UUID | None
    report_revision_id: uuid.UUID | None
    report_digest: str | None
    profile_revision_id: uuid.UUID | None
    inventory_revision_id: uuid.UUID | None


def validate_artifact_input(payload: AdvanceArtifact) -> ValidatedArtifact:
    """Validate an API artifact body against its frozen contract and digest it."""
    contract = _CONTRACTS.get(payload.artifactType)
    if contract is None:
        raise ValidationError("artifact contract is not available in the harness core")
    model_type, expected_stage = contract
    if payload.stage != expected_stage:
        raise ValidationError("artifact stage does not match its contract")
    assert_safe_value(payload.body)
    try:
        parsed = model_type.model_validate(payload.body)
    except PydanticValidationError as exc:
        raise ValidationError("artifact body failed the contract") from exc
    body: dict[str, Any] = parsed.model_dump(mode="json")
    assert_safe_value(body)
    return ValidatedArtifact(
        artifact_type=payload.artifactType,
        stage=payload.stage,
        schema_version=payload.schemaVersion,
        parent_artifact_id=payload.parentArtifactId,
        body=body,
        digest=digest_body(body),
        report_id=parsed.reportId,
        report_revision_id=parsed.reportRevisionId,
        report_digest=parsed.reportDigest,
        profile_revision_id=parsed.profileRevisionId,
        inventory_revision_id=parsed.inventoryRevisionId,
    )


def seal_stage_artifact(
    artifact_type: str,
    stage: str,
    model: BaseModel,
    *,
    report_id: uuid.UUID | None = None,
    report_revision_id: uuid.UUID | None = None,
    report_digest: str | None = None,
    profile_revision_id: uuid.UUID | None = None,
    inventory_revision_id: uuid.UUID | None = None,
    parent_artifact_id: uuid.UUID | None = None,
) -> ValidatedArtifact:
    """Seal a stage-produced contract model into a digest-bound artifact."""
    body: dict[str, Any] = model.model_dump(mode="json")
    assert_safe_value(body)
    return ValidatedArtifact(
        artifact_type=artifact_type,
        stage=stage,
        schema_version=1,
        parent_artifact_id=parent_artifact_id,
        body=body,
        digest=digest_body(body),
        report_id=report_id,
        report_revision_id=report_revision_id,
        report_digest=report_digest,
        profile_revision_id=profile_revision_id,
        inventory_revision_id=inventory_revision_id,
    )


class ArtifactStore:
    """Tenant-scoped artifact writer/reader over the harness definers."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def append(
        self,
        *,
        customer_id: uuid.UUID,
        run_id: uuid.UUID,
        artifact: ValidatedArtifact,
        created_by: uuid.UUID | None,
    ) -> tuple[uuid.UUID, bool]:
        """Append once; return (artifact_id, created) with idempotent replay."""
        candidate = uuid.uuid4()
        try:
            with self.session.begin_nested():
                returned = self.session.execute(
                    text(
                        "SELECT harness.append_artifact("
                        ":id, :customer, :run, :stage, :artifact_type, :version, "
                        ":parent, CAST(:body AS jsonb), :digest, :report, :revision, "
                        ":report_digest, :profile, :inventory, :created_by)"
                    ),
                    {
                        "id": candidate,
                        "customer": customer_id,
                        "run": run_id,
                        "stage": artifact.stage,
                        "artifact_type": artifact.artifact_type,
                        "version": artifact.schema_version,
                        "parent": artifact.parent_artifact_id,
                        "body": _json(artifact.body),
                        "digest": artifact.digest,
                        "report": artifact.report_id,
                        "revision": artifact.report_revision_id,
                        "report_digest": artifact.report_digest,
                        "profile": artifact.profile_revision_id,
                        "inventory": artifact.inventory_revision_id,
                        "created_by": created_by,
                    },
                ).scalar_one()
        except DBAPIError as exc:
            state = sqlstate(exc)
            if state == "42501":
                raise HarnessArtifactForbidden(
                    customer_id=customer_id, run_id=run_id
                ) from exc
            if state == "23503":
                raise HarnessAdvanceBlocked(
                    "ARTIFACT_PIN_NOT_FOUND",
                    customer_id=customer_id,
                    run_id=run_id,
                ) from exc
            if state == "23505":
                raise ConflictError("Active artifact already exists for this stage") from exc
            if state == "40001":
                raise ConflictError("Stale harness revision") from exc
            if state == "23514":
                raise ValidationError("artifact append was rejected") from exc
            raise
        artifact_id = uuid.UUID(str(returned))
        return artifact_id, artifact_id == candidate

    def get(self, customer_id: uuid.UUID, artifact_id: uuid.UUID) -> dict[str, Any] | None:
        row = self.session.execute(
            text(
                f"SELECT {_ARTIFACT_COLUMNS} FROM harness.authorized_artifact("
                ":artifact_id, :customer_ids)"
            ),
            {"artifact_id": artifact_id, "customer_ids": [customer_id]},
        ).mappings().first()
        return dict(row) if row is not None else None

    def list_for_run(
        self, customer_id: uuid.UUID, run_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        rows = self.session.execute(
            text(
                f"SELECT {_ARTIFACT_COLUMNS} FROM harness.authorized_artifacts("
                ":run_id, :customer_ids)"
            ),
            {"run_id": run_id, "customer_ids": [customer_id]},
        ).mappings()
        return [dict(row) for row in rows]


def _json(payload: Mapping[str, Any]) -> str:
    import json

    return json.dumps(dict(payload), sort_keys=True, separators=(",", ":"))


__all__ = [
    "ArtifactStore",
    "ValidatedArtifact",
    "seal_stage_artifact",
    "validate_artifact_input",
]
