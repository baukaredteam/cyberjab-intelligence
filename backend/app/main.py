"""FastAPI application factory."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import AppEnv, Settings
from app.core.db import (
    assert_unprivileged_runtime_role,
    create_db_engine,
    create_null_pool_engine,
    create_session_factory,
    database_is_reachable,
)
from app.core.errors import ErrorEnvelope, install_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.integrations.vault_reader import VaultSecretResolver
from app.integrations.vault_writer import (
    HttpVaultWriter,
    VaultConfigError,
    load_vault_settings,
)
from app.interfaces.analyst_api.analysis_routes import router as analysis_router
from app.interfaces.analyst_api.review_routes import router as review_router
from app.interfaces.analyst_api.router import router as analyst_router
from app.modules.agents.agent_pool import AgentPool, load_pool_limits

# Import every ORM model module so the declarative registry is complete in the
# real process (not only incidentally through tests).
from app.modules.analysis import models as _analysis_models  # noqa: F401
from app.modules.audit import models as _audit_models  # noqa: F401
from app.modules.customers import models as _customers_models  # noqa: F401
from app.modules.identity import models as _identity_models  # noqa: F401
from app.modules.intelligence import models as _intelligence_models  # noqa: F401
from app.modules.products import models as _products_models  # noqa: F401
from app.modules.relevance import models as _relevance_models  # noqa: F401
from app.modules.review import models as _review_models  # noqa: F401


class ReadyStatus(BaseModel):
    """Readiness answer; 503 means the database is not usable yet."""

    status: Literal["ready", "not_configured", "unreachable"]


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the analyst API. Settings are validated before anything is served."""
    resolved = settings or Settings()  # type: ignore[call-arg]
    configure_logging(resolved.log_level)
    engine = (
        create_db_engine(resolved.database_url) if resolved.database_url else None
    )
    denial_engine = (
        create_null_pool_engine(resolved.database_url)
        if resolved.database_url
        else None
    )
    concurrency, queue_size = load_pool_limits(os.environ)
    agent_pool = AgentPool(max_concurrency=concurrency, max_queue=queue_size)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await agent_pool.start()
        try:
            if engine is not None:
                assert_unprivileged_runtime_role(engine)
            yield
        finally:
            await agent_pool.stop()
            if engine is not None:
                engine.dispose()
            if denial_engine is not None:
                denial_engine.dispose()

    is_production = resolved.app_env is AppEnv.PRODUCTION
    app = FastAPI(
        title="CyberJab Analyst API",
        version="0.1.0",
        docs_url=None if is_production else "/docs",
        redoc_url=None,
        openapi_url=None if is_production else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.engine = engine
    app.state.denial_engine = denial_engine
    app.state.session_factory = create_session_factory(engine) if engine else None
    app.state.agent_pool = agent_pool
    # The Vault writer is deployment configuration, never a request field. An
    # incomplete or unsafe configuration leaves it unset: key writes then answer
    # 503 and nothing falls back to a database column or a server key.
    try:
        vault_settings = load_vault_settings(os.environ)
    except VaultConfigError as exc:
        logging.getLogger(__name__).warning("Vault writer disabled: %s", exc)
        vault_settings = None
    app.state.vault_writer = (
        HttpVaultWriter(vault_settings) if vault_settings is not None else None
    )
    app.state.vault_secret_resolver = (
        VaultSecretResolver(vault_settings) if vault_settings is not None else None
    )
    app.state.threadlinqs_live_enabled = (
        os.environ.get("THREADLINQS_LIVE_ENABLED", "").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    app.include_router(analyst_router)
    app.include_router(analysis_router)
    app.include_router(review_router)

    @app.get(
        "/health",
        tags=["health"],
        responses={500: {"model": ErrorEnvelope}},
    )
    def health() -> dict[str, str]:
        """Liveness: the process is up. Dependency checks live on /ready."""
        return {"status": "ok"}

    @app.get(
        "/ready",
        tags=["health"],
        responses={
            200: {"model": ReadyStatus},
            503: {"model": ReadyStatus},
            500: {"model": ErrorEnvelope},
        },
    )
    def ready(request: Request) -> JSONResponse:
        """Readiness: the database is configured, reachable and safely scoped."""
        current_engine = request.app.state.engine
        if current_engine is None:
            return JSONResponse(
                status_code=503, content=ReadyStatus(status="not_configured").model_dump()
            )
        if not database_is_reachable(current_engine):
            return JSONResponse(
                status_code=503, content=ReadyStatus(status="unreachable").model_dump()
            )
        return JSONResponse(status_code=200, content=ReadyStatus(status="ready").model_dump())

    return app
