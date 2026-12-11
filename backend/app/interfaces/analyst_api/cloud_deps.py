"""Production wiring for the metadata-only cloud hypothesis port (M8-E E4).

The cloud adapter never resolves an audit sink itself: this module builds the
one real sink, ``SqlCloudAuditSink(session, actor_id=identity.user_id)``, so a
cloud attempt (including a kill-switch refusal) becomes an append-only
``governance.audit_events`` row with the caller as actor. There is no
``InMemoryAuditSink`` fallback in this path.

The provider config is read from the process environment (or an injected
mapping for tests); the endpoint host must be in
``MODEL_ENDPOINT_HOST_ALLOWLIST`` or selection fails closed.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import cast

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.integrations.model_port.cloud_model_adapter import (
    HttpTransport,
    HypothesisModelPort,
    select_hypothesis_model,
)
from app.integrations.model_port.cloud_model_config import (
    SecretResolver,
    load_cloud_model_config,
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
) -> HypothesisModelPort:
    """Select the cloud/in-contour port with the caller's SQL audit sink."""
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
        env=active_env,
    )


__all__ = ["build_hypothesis_model"]
