"""Safe error envelope: no stack traces or provider details reach the analyst."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.logging import get_correlation_id

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base class for errors that are safe to show to the analyst."""

    status_code = 400
    code = "BAD_REQUEST"
    message = "Bad request"

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.message
        super().__init__(self.message)


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"
    message = "Not found"


class ForbiddenError(AppError):
    status_code = 403
    code = "FORBIDDEN"
    message = "Forbidden"


class ConflictError(AppError):
    status_code = 409
    code = "CONFLICT"
    message = "Conflict"


def error_body(code: str, message: str) -> dict[str, str]:
    """Build the analyst-safe error envelope."""
    return {
        "code": code,
        "message": message,
        "correlation_id": get_correlation_id(),
    }


def install_error_handlers(app: FastAPI) -> None:
    """Register handlers for safe errors and for unexpected exceptions."""

    @app.exception_handler(AppError)
    async def handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.code, exc.message),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error: %s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content=error_body("INTERNAL", "Internal server error"),
        )
