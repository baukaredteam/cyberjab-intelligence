"""FastAPI factory for the operator API.

This is a second application on purpose: `create_app()` (analyst) never imports
or mounts the operator router, so the frozen analyst contract cannot grow an
operator path by accident. The factory is fail-closed when the flag is off and
refuses production even if a caller bypasses settings validation.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import AppEnv, Settings
from app.core.db import (
    assert_unprivileged_runtime_role,
    create_db_engine,
    create_null_pool_engine,
    create_session_factory,
)
from app.core.errors import install_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging
from app.integrations.intelligence_port.mock_adapter import MockIntelligenceAdapter
from app.interfaces.operator_api.router import router as operator_router

# Register the operations mappers in the real process, not only through tests.
from app.operations import models as _operations_models  # noqa: F401


def create_operator_app(settings: Settings | None = None) -> FastAPI:
    """Build the operator API only when it is explicitly enabled."""
    resolved = settings or Settings()  # type: ignore[call-arg]
    if resolved.app_env is AppEnv.PRODUCTION:
        raise RuntimeError("The operator API is not available in production")
    if not resolved.enable_operator_api:
        raise RuntimeError("ENABLE_OPERATOR_API is false; the operator API is fail-closed")

    configure_logging(resolved.log_level)
    engine = (
        create_db_engine(resolved.database_url) if resolved.database_url else None
    )
    denial_engine = (
        create_null_pool_engine(resolved.database_url)
        if resolved.database_url
        else None
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            if engine is not None:
                assert_unprivileged_runtime_role(engine)
            yield
        finally:
            if engine is not None:
                engine.dispose()
            if denial_engine is not None:
                denial_engine.dispose()

    app = FastAPI(
        title="CyberJab Operator API",
        version="0.1.0",
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = resolved
    app.state.engine = engine
    app.state.denial_engine = denial_engine
    app.state.session_factory = create_session_factory(engine) if engine else None
    app.state.intelligence_port = MockIntelligenceAdapter()
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)
    app.include_router(operator_router)
    return app
