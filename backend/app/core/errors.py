"""Safe error envelope: no stack traces or provider details reach the analyst."""

from __future__ import annotations

import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import correlation_id

logger = logging.getLogger(__name__)


class ErrorEnvelope(BaseModel):
    """The only error shape the analyst contract exposes."""

    code: str
    message: str
    correlation_id: str


class AppError(Exception):
    """Base class for errors that are safe to show to the analyst.

    `detail` is for the server log only; the client always receives the
    class-level `message`.
    """

    status_code = 400
    code = "BAD_REQUEST"
    message = "Bad request"

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail
        super().__init__(detail or self.message)


class ValidationError(AppError):
    status_code = 422
    code = "VALIDATION"
    message = "Validation failed"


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

    def __init__(self, detail: str | None = None, *, message: str | None = None) -> None:
        # A caller may expose a safe, specific message (e.g. a revision number).
        if message is not None:
            self.message = message
        super().__init__(detail)


class ServiceUnavailableError(AppError):
    status_code = 503
    code = "SERVICE_UNAVAILABLE"
    message = "Service unavailable"


class InternalError(AppError):
    status_code = 500
    code = "INTERNAL"
    message = "Internal server error"


def _correlation_id(request: Request) -> str:
    state = request.scope.get("state") or {}
    value = state.get("correlation_id")
    return value if isinstance(value, str) else ""


def error_body(code: str, message: str, correlation: str) -> dict[str, str]:
    """Build the analyst-safe error envelope."""
    return {"code": code, "message": message, "correlation_id": correlation}


def _json_error(
    status_code: int,
    code: str,
    message: str,
    request: Request,
    extra_headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    correlation = _correlation_id(request)
    headers = dict(extra_headers or {})
    if correlation:
        headers["X-Request-ID"] = correlation
    return JSONResponse(
        status_code=status_code,
        content=error_body(code, message, correlation),
        headers=headers or None,
    )


_HTTP_CODES = {
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION",
}


def install_error_handlers(app: FastAPI) -> None:
    """Register handlers for safe errors and for unexpected exceptions."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        if exc.detail:
            logger.info("App error detail (%s): %s", exc.code, exc.detail)
        return _json_error(exc.status_code, exc.code, exc.message, request)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        message = {
            401: "Unauthorized",
            403: "Forbidden",
            404: "Not found",
            405: "Method not allowed",
            409: "Conflict",
        }.get(exc.status_code, "Request failed")
        return _json_error(exc.status_code, code, message, request, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        logger.info(
            "Validation error fields: %s", sorted({str(e["loc"]) for e in exc.errors()})
        )
        return _json_error(422, "VALIDATION", "Request validation failed", request)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        cid = _correlation_id(request)
        token = correlation_id.set(cid or "-")
        try:
            logger.exception(
                "Unhandled error: %s",
                type(exc).__name__,
                extra={"correlation_id": cid or "-"},
            )
        finally:
            correlation_id.reset(token)
        return _json_error(500, "INTERNAL", "Internal server error", request)
