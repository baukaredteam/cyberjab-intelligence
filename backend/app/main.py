"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI

from app.core.config import AppEnv, Settings
from app.core.errors import install_error_handlers
from app.core.logging import CorrelationIdMiddleware, configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the analyst API. Settings are validated before anything is served."""
    resolved = settings or Settings()  # type: ignore[call-arg]
    configure_logging(resolved.log_level)

    app = FastAPI(
        title="CyberJab Analyst API",
        version="0.1.0",
        docs_url=None if resolved.app_env is AppEnv.PRODUCTION else "/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.state.settings = resolved
    app.add_middleware(CorrelationIdMiddleware)
    install_error_handlers(app)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        """Liveness check. DB readiness is added with the first DB-backed slice."""
        return {"status": "ok", "env": resolved.app_env.value}

    return app
