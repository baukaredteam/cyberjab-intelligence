"""Application configuration with fail-closed startup validation."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal, Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_SESSION_SECRET = "dev-only-insecure-session-secret"


class AppEnv(StrEnum):
    """Deployment environment. There is no default: it must be set explicitly."""

    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class AuthMode(StrEnum):
    """Authentication adapter. There is no default: it must be set explicitly."""

    MOCK = "mock"
    OIDC = "oidc"


class Settings(BaseSettings):
    """Runtime settings loaded from the environment or a local `.env` file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnv
    auth_mode: AuthMode
    database_url: str | None = None
    database_url_migrator: str | None = None
    enable_dev_identity: bool = False
    enable_operator_api: bool = False
    session_secret: str = DEFAULT_DEV_SESSION_SECRET
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @model_validator(mode="after")
    def _validate_fail_closed(self) -> Self:
        if self.app_env is AppEnv.PRODUCTION:
            if self.auth_mode is AuthMode.MOCK:
                raise ValueError("AUTH_MODE=mock is forbidden in production")
            if self.enable_dev_identity:
                raise ValueError("ENABLE_DEV_IDENTITY is forbidden in production")
            if self.enable_operator_api:
                raise ValueError("ENABLE_OPERATOR_API is forbidden in production")
            if not self.database_url:
                raise ValueError("DATABASE_URL is required in production")
            if (
                self.session_secret == DEFAULT_DEV_SESSION_SECRET
                or len(self.session_secret) < 16
            ):
                raise ValueError(
                    "SESSION_SECRET must be a non-default value of at least 16 characters "
                    "in production"
                )
        if self.enable_dev_identity and self.app_env is not AppEnv.DEVELOPMENT:
            raise ValueError("ENABLE_DEV_IDENTITY is only allowed when APP_ENV=development")
        return self
