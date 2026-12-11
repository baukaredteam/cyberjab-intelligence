"""Per-analyst cloud-model keys: Vault writes plus a ``vault://`` reference (M9-04).

The database row is a reference, never a value: `agents.analyst_keys` has a
``vault://`` CHECK and the app role writes it only through
`agents.upsert_analyst_key`. The API ingress is one narrow DTO whose value is a
``SecretStr`` — it prints as ``**********`` in every dump and is handed straight
to the injected `VaultWriter`.

Audit records the reference and an opaque mask. A prefix, a suffix, a digest or
any other derivative of the value is never written; `record_key_event` is the
only payload builder and it has exactly two fields.

Runtime reads the key of the calling analyst only. There is no fallback to a
server-side ``CLOUD_MODEL_API_KEY_REF``: a missing row is a closed ``403``.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    ForbiddenError,
    ServiceUnavailableError,
    ValidationError,
)
from app.core.policy import require_customer_access
from app.integrations.vault_writer import (
    VaultWriteError,
    VaultWriter,
)
from app.modules.audit.service import record as record_audit

KeyAction = Literal["ANALYST_KEY_WRITTEN", "ANALYST_KEY_ROTATED"]

KEY_WRITTEN_ACTION: KeyAction = "ANALYST_KEY_WRITTEN"
KEY_ROTATED_ACTION: KeyAction = "ANALYST_KEY_ROTATED"
OBJECT_TYPE = "analyst_key"

REF_PATTERN = re.compile(r"^vault://[A-Za-z0-9._/-]{1,200}$")
MAX_REF_LENGTH = 200
MIN_KEY_LENGTH = 8
MAX_KEY_LENGTH = 512
# Constant and derivable from nothing: a prefix, a suffix or a digest of the
# value would still be a leak. The mask only says "a key is stored".
KEY_MASK = "************"


class AnalystKeyIn(BaseModel):
    """The one narrow ingress DTO; `SecretStr` keeps the value out of dumps."""

    model_config = ConfigDict(extra="forbid")

    apiKey: SecretStr = Field(min_length=MIN_KEY_LENGTH, max_length=MAX_KEY_LENGTH)

    @field_validator("apiKey")
    @classmethod
    def _no_control_characters(cls, value: SecretStr) -> SecretStr:
        if any(character in value.get_secret_value() for character in "\r\n\t\0"):
            raise ValueError("analyst key contains control characters")
        return value


class AnalystKeyWriteOut(BaseModel):
    """The answer to a write/rotate: the reference and the opaque mask."""

    model_config = ConfigDict(extra="forbid")

    apiKeyRef: str = Field(min_length=1, max_length=MAX_REF_LENGTH)
    keyMask: str = Field(min_length=1, max_length=32)


class AnalystKeyOut(BaseModel):
    """The read projection from section 2.3; presence only, never the ref."""

    model_config = ConfigDict(extra="forbid")

    customerId: uuid.UUID
    userId: uuid.UUID
    apiKeyRefPresent: bool
    keyMask: str | None = None


def key_ref(customer_id: uuid.UUID, user_id: uuid.UUID) -> str:
    """The single tenant-scoped reference shape for one analyst."""
    ref = (
        f"vault://cyberjab/customers/{customer_id}/analysts/{user_id}"
        "/cloud-model-key"
    )
    return validate_ref(ref)


def validate_ref(ref: str) -> str:
    if len(ref) > MAX_REF_LENGTH or REF_PATTERN.fullmatch(ref) is None:
        raise ValidationError("analyst key reference must be a vault:// path")
    return ref


def _ids(identity: Identity, customer_id: uuid.UUID) -> list[uuid.UUID]:
    require_customer_access(identity, customer_id)
    return [customer_id]


def _row(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> Mapping[Any, Any] | None:
    return (
        session.execute(
            text(
                "SELECT customer_id, user_id, api_key_ref, updated_at "
                "FROM agents.authorized_analyst_keys(CAST(:ids AS uuid[])) "
                "WHERE user_id = CAST(:user_id AS uuid)"
            ),
            {"ids": [customer_id], "user_id": identity.user_id},
        )
        .mappings()
        .first()
    )


def get_key(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> AnalystKeyOut:
    """Return presence and mask for the calling analyst; never the value."""
    _ids(identity, customer_id)
    row = _row(session, identity, customer_id=customer_id)
    return AnalystKeyOut(
        customerId=customer_id,
        userId=identity.user_id,
        apiKeyRefPresent=row is not None,
        keyMask=KEY_MASK if row is not None else None,
    )


def key_ref_for_run(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> str:
    """The per-call reference, or a closed 403 when the analyst has none."""
    _ids(identity, customer_id)
    row = _row(session, identity, customer_id=customer_id)
    if row is None:
        raise ForbiddenError("Analyst API key is not configured")
    return validate_ref(str(row["api_key_ref"]))


def audit_payload(api_key_ref: str, key_mask: str) -> dict[str, str]:
    """The frozen audit payload: a reference and an opaque mask, nothing else."""
    return {"apiKeyRef": api_key_ref, "keyMask": key_mask}


class SqlAnalystKeyAuditSink:
    """Append the key event on its own connection, like ``SqlCloudAuditSink``.

    A write that later rolls back must not erase the fact that Vault was
    addressed, and the audit row must not share the request transaction.
    """

    def __init__(self, session: Session, *, actor_id: uuid.UUID) -> None:
        self.session = session
        self.actor_id = actor_id

    def append(
        self,
        *,
        customer_id: uuid.UUID,
        api_key_ref: str,
        key_mask: str,
        action: KeyAction,
    ) -> None:
        payload = audit_payload(api_key_ref, key_mask)
        bind = self.session.get_bind()
        if isinstance(bind, Engine):
            with Session(bind) as audit, audit.begin():
                audit.execute(
                    text("SELECT set_config('app.customer_ids', :ids, true)"),
                    {"ids": str(customer_id)},
                )
                audit.execute(
                    text("SELECT set_config('app.user_id', :user, true)"),
                    {"user": str(self.actor_id)},
                )
                record_audit(
                    audit,
                    actor_id=self.actor_id,
                    action=action,
                    object_type=OBJECT_TYPE,
                    object_id=self.actor_id,
                    customer_id=customer_id,
                    payload=payload,
                )
            return
        record_audit(
            self.session,
            actor_id=self.actor_id,
            action=action,
            object_type=OBJECT_TYPE,
            object_id=self.actor_id,
            customer_id=customer_id,
            payload=payload,
        )


def write_key(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    vault: VaultWriter,
    body: AnalystKeyIn,
    action: KeyAction = KEY_WRITTEN_ACTION,
) -> AnalystKeyWriteOut:
    """Write the raw value to Vault, store the reference, audit ref and mask."""
    _ids(identity, customer_id)
    raw = body.apiKey.get_secret_value()
    ref = key_ref(customer_id, identity.user_id)
    try:
        vault.write(ref=ref, value=raw)
    except VaultWriteError as exc:
        # The adapter message already carries only ref and status; keep the
        # client envelope generic and never chain the value.
        raise ServiceUnavailableError(f"vault write failed: {exc.ref}") from None
    finally:
        raw = ""
    session.execute(
        text(
            "SELECT agents.upsert_analyst_key("
            "CAST(:customer_id AS uuid), CAST(:ref AS text))"
        ),
        {"customer_id": customer_id, "ref": ref},
    )
    SqlAnalystKeyAuditSink(session, actor_id=identity.user_id).append(
        customer_id=customer_id,
        api_key_ref=ref,
        key_mask=KEY_MASK,
        action=action,
    )
    return AnalystKeyWriteOut(apiKeyRef=ref, keyMask=KEY_MASK)


def rotate_key(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    vault: VaultWriter,
    body: AnalystKeyIn,
) -> AnalystKeyWriteOut:
    """A rotation is a new value under the same reference and owner."""
    return write_key(
        session,
        identity,
        customer_id=customer_id,
        vault=vault,
        body=body,
        action=KEY_ROTATED_ACTION,
    )


__all__ = [
    "KEY_MASK",
    "KEY_ROTATED_ACTION",
    "KEY_WRITTEN_ACTION",
    "OBJECT_TYPE",
    "REF_PATTERN",
    "AnalystKeyIn",
    "AnalystKeyOut",
    "AnalystKeyWriteOut",
    "SqlAnalystKeyAuditSink",
    "audit_payload",
    "get_key",
    "key_ref",
    "key_ref_for_run",
    "rotate_key",
    "validate_ref",
    "write_key",
]
