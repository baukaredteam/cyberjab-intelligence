"""Per-analyst provider keys: a ``vault://`` reference and a two-field audit (M15-02).

The database row is a reference, never a value. `write_provider_key` writes the
raw key straight to the injected `VaultWriter` and stores only
``vault://cyberjab/customers/{cid}/analysts/{uid}/{alias}-key``; the audit sink
is handed the reference and an opaque mask and never the value, so a leak
through a payload is not possible by construction. Runtime reads only the
calling analyst's key through ``key_ref_for_provider``; a missing row is a
closed ``403`` with no server-side fallback.

The store and audit sink are ports. The domain logic is pure and unit-tested
with in-memory fakes; `SqlProviderKeyStore` and `SqlProviderKeyAuditSink` are
the database adapters used by the API layer (M15-07).
"""

from __future__ import annotations

import re
import uuid
from typing import Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.errors import (
    ForbiddenError,
    ServiceUnavailableError,
    ValidationError,
)
from app.integrations.vault_writer import VaultWriteError, VaultWriter
from app.modules.audit.service import record as record_audit
from app.modules.multiagent.contracts import ProviderKeyIn, ProviderKeyOut

KEY_WRITTEN_ACTION = "PROVIDER_KEY_WRITTEN"
OBJECT_TYPE = "provider_key"
MAX_REF_LENGTH = 200
# Constant and derivable from nothing: a prefix, a suffix or a digest of the
# value would still be a leak. The mask only says "a key is stored".
KEY_MASK = "************"

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
REF_PATTERN = re.compile(
    rf"^vault://cyberjab/customers/(?P<customer>{_UUID})/analysts/"
    rf"(?P<user>{_UUID})/(?P<alias>[a-z_]{{1,24}})-key$"
)


class ProviderKeyStore(Protocol):
    """The persistence port: one row per ``(customer, user, provider)``."""

    def upsert(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
        api_key_ref: str,
    ) -> None: ...

    def read_ref(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
    ) -> str | None: ...


class ProviderKeyAuditSink(Protocol):
    """The audit port: it receives the reference and the mask, never the value."""

    def append(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
        api_key_ref: str,
        key_mask: str,
        action: str,
    ) -> None: ...


def provider_key_ref(
    customer_id: uuid.UUID, user_id: uuid.UUID, provider_alias: str
) -> str:
    """The single tenant-scoped reference shape for one analyst and provider."""
    ref = (
        f"vault://cyberjab/customers/{customer_id}/analysts/{user_id}"
        f"/{provider_alias}-key"
    )
    return validate_provider_key_ref(ref)


def validate_provider_key_ref(ref: str) -> str:
    if len(ref) > MAX_REF_LENGTH or REF_PATTERN.fullmatch(ref) is None:
        raise ValidationError(
            "provider key reference must be a vault:// path for one analyst"
        )
    return ref


def audit_payload(api_key_ref: str, key_mask: str) -> dict[str, str]:
    """The frozen audit payload: a reference and an opaque mask, nothing else."""
    return {"apiKeyRef": api_key_ref, "keyMask": key_mask}


def write_provider_key(
    *,
    store: ProviderKeyStore,
    audit: ProviderKeyAuditSink,
    vault: VaultWriter,
    customer_id: uuid.UUID,
    user_id: uuid.UUID,
    body: ProviderKeyIn,
    action: str = KEY_WRITTEN_ACTION,
) -> ProviderKeyOut:
    """Write the raw value to Vault, store the reference, audit ref and mask."""
    raw = body.apiKey.get_secret_value()
    ref = provider_key_ref(customer_id, user_id, body.providerAlias)
    try:
        vault.write(ref=ref, value=raw)
    except VaultWriteError as exc:
        # The adapter message already carries only ref and status; keep the
        # client envelope generic and never chain the value.
        raise ServiceUnavailableError(f"vault write failed: {exc.ref}") from None
    finally:
        raw = ""
    store.upsert(
        customer_id=customer_id,
        user_id=user_id,
        provider_alias=body.providerAlias,
        api_key_ref=ref,
    )
    audit.append(
        customer_id=customer_id,
        user_id=user_id,
        provider_alias=body.providerAlias,
        api_key_ref=ref,
        key_mask=KEY_MASK,
        action=action,
    )
    return ProviderKeyOut(apiKeyRef=ref, keyMask=KEY_MASK)


def key_ref_for_provider(
    *,
    store: ProviderKeyStore,
    customer_id: uuid.UUID,
    user_id: uuid.UUID,
    provider_alias: str,
) -> str:
    """The calling analyst's reference, or a closed 403 when it is absent."""
    ref = store.read_ref(
        customer_id=customer_id,
        user_id=user_id,
        provider_alias=provider_alias,
    )
    if ref is None:
        raise ForbiddenError("No provider key is configured for the calling analyst")
    return validate_provider_key_ref(ref)


class SqlProviderKeyStore:
    """Database adapter over the append-only ``multiagent.provider_keys`` table.

    The insert relies on the 0049 RLS insert policy (``customer_id =
    ANY(app.current_customer_ids())``); the read goes through the definer
    ``multiagent.key_ref_for_provider`` which additionally pins the caller's
    own ``app.current_user_id()``.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
        api_key_ref: str,
    ) -> None:
        self.session.execute(
            text(
                "INSERT INTO multiagent.provider_keys "
                "(customer_id, user_id, provider_alias, api_key_ref) VALUES "
                "(CAST(:customer_id AS uuid), CAST(:user_id AS uuid), "
                ":provider_alias, :api_key_ref) "
                "ON CONFLICT (customer_id, user_id, provider_alias) DO NOTHING"
            ),
            {
                "customer_id": customer_id,
                "user_id": user_id,
                "provider_alias": provider_alias,
                "api_key_ref": api_key_ref,
            },
        )

    def read_ref(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
    ) -> str | None:
        value = self.session.execute(
            text(
                "SELECT multiagent.key_ref_for_provider("
                "CAST(:customer_id AS uuid), CAST(:user_id AS uuid), "
                ":provider_alias)"
            ),
            {
                "customer_id": customer_id,
                "user_id": user_id,
                "provider_alias": provider_alias,
            },
        ).scalar()
        return str(value) if value is not None else None


class SqlProviderKeyAuditSink:
    """Append the key event inside the caller's transaction, ref and mask only."""

    def __init__(self, session: Session, *, actor_id: uuid.UUID) -> None:
        self.session = session
        self.actor_id = actor_id

    def append(
        self,
        *,
        customer_id: uuid.UUID,
        user_id: uuid.UUID,
        provider_alias: str,
        api_key_ref: str,
        key_mask: str,
        action: str,
    ) -> None:
        record_audit(
            self.session,
            actor_id=self.actor_id,
            action=action,
            object_type=OBJECT_TYPE,
            object_id=self.actor_id,
            customer_id=customer_id,
            payload=audit_payload(api_key_ref, key_mask),
        )


__all__ = [
    "KEY_MASK",
    "KEY_WRITTEN_ACTION",
    "MAX_REF_LENGTH",
    "OBJECT_TYPE",
    "REF_PATTERN",
    "ProviderKeyAuditSink",
    "ProviderKeyStore",
    "SqlProviderKeyAuditSink",
    "SqlProviderKeyStore",
    "audit_payload",
    "key_ref_for_provider",
    "provider_key_ref",
    "validate_provider_key_ref",
    "write_provider_key",
]
