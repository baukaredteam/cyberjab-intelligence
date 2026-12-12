"""Production wiring for the metadata-only cloud hypothesis port (M8-E E4).

The cloud adapter never resolves an audit sink itself: this module builds the
one real sink, ``SqlCloudAuditSink(session, actor_id=identity.user_id)``, so a
cloud attempt (including a kill-switch refusal) becomes an append-only
``governance.audit_events`` row with the caller as actor. There is no
``InMemoryAuditSink`` fallback in this path.

The provider config is read from the process environment (or an injected
mapping for tests); the endpoint host must be in
``MODEL_ENDPOINT_HOST_ALLOWLIST`` or selection fails closed.

M9-05 adds the analyst path: ``build_analyst_hypothesis_model`` requires the
per-call ``vault://`` reference resolved from ``agents.analyst_keys``. A missing
reference is a closed ``403`` before any transport, secret read or model call;
the server-side ``CLOUD_MODEL_API_KEY_REF`` is never a fallback there.
``build_hypothesis_model`` remains the M8-E E6 preview wiring and is not used
for an analyst run.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import cast

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import ForbiddenError
from app.integrations.model_port.cloud_model_adapter import (
    HttpTransport,
    HypothesisModelPort,
    select_hypothesis_model,
)
from app.integrations.model_port.cloud_model_config import (
    SecretResolver,
    load_cloud_model_config,
    validate_api_key_ref,
)
from app.modules.agents.hypothesis_bridge import SqlCloudAuditSink


def _state_transport(request: Request) -> HttpTransport | None:
    return cast(
        HttpTransport | None, getattr(request.app.state, "cloud_transport", None)
    )


def _state_secret_resolver(request: Request) -> SecretResolver | None:
    return cast(
        SecretResolver | None,
        getattr(request.app.state, "cloud_secret_resolver", None),
    )


def build_hypothesis_model(
    request: Request,
    identity: Identity,
    session: Session,
    *,
    env: Mapping[str, str] | None = None,
    transport: HttpTransport | None = None,
    secret_resolver: SecretResolver | None = None,
    api_key_ref: str | None = None,
) -> HypothesisModelPort:
    """Select the preview port with the caller's SQL audit sink.

    Legacy M8-E E6 wiring: when no per-call reference is supplied it explicitly
    uses the server-side config reference. An analyst run must use
    ``build_analyst_hypothesis_model`` instead.
    """
    active_env = os.environ if env is None else env
    config = load_cloud_model_config(active_env)
    sink = SqlCloudAuditSink(session, actor_id=identity.user_id)
    effective_ref = api_key_ref
    if effective_ref is None and config is not None:
        effective_ref = config.apiKeyRef
    return select_hypothesis_model(
        config,
        transport=transport if transport is not None else _state_transport(request),
        secret_resolver=(
            secret_resolver
            if secret_resolver is not None
            else _state_secret_resolver(request)
        ),
        audit_sink=sink,
        api_key_ref=effective_ref,
        env=active_env,
    )


def build_analyst_hypothesis_model(
    request: Request,
    identity: Identity,
    session: Session,
    *,
    api_key_ref: str,
    env: Mapping[str, str] | None = None,
    transport: HttpTransport | None = None,
    secret_resolver: SecretResolver | None = None,
) -> HypothesisModelPort:
    """Build the per-call model for one analyst; fail closed without a key.

    ``api_key_ref`` comes from ``agents.analyst_keys`` through
    ``analyst_keys.key_ref_for_run``. It is the only reference this path can
    resolve; a missing or malformed reference is refused before selection, so
    no server key, transport or model object exists.
    """
    if not api_key_ref:
        raise ForbiddenError("Analyst API key is not configured")
    validate_api_key_ref(api_key_ref)
    active_env = os.environ if env is None else env
    config = load_cloud_model_config(active_env)
    sink = SqlCloudAuditSink(session, actor_id=identity.user_id)
    return select_hypothesis_model(
        config,
        transport=transport if transport is not None else _state_transport(request),
        secret_resolver=(
            secret_resolver
            if secret_resolver is not None
            else _state_secret_resolver(request)
        ),
        audit_sink=sink,
        api_key_ref=api_key_ref,
        env=active_env,
    )


__all__ = ["build_analyst_hypothesis_model", "build_hypothesis_model"]
