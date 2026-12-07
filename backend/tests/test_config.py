"""Fail-closed configuration matrix (AC-16)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import AppEnv, AuthMode, Settings

VALID_SECRET = "a" * 32


def _settings(monkeypatch: pytest.MonkeyPatch, **env: str | None) -> Settings:
    for key in (
        "APP_ENV",
        "AUTH_MODE",
        "ENABLE_DEV_IDENTITY",
        "ENABLE_OPERATOR_API",
        "SESSION_SECRET",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        if value is not None:
            monkeypatch.setenv(key, value)
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize("raw_env", [None, "", "prod", "Production ", "staging"])
def test_app_env_must_be_a_known_value(
    monkeypatch: pytest.MonkeyPatch, raw_env: str | None
) -> None:
    with pytest.raises(ValidationError):
        _settings(monkeypatch, APP_ENV=raw_env, AUTH_MODE="mock")


def test_auth_mode_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        _settings(monkeypatch, APP_ENV="development", AUTH_MODE=None)


@pytest.mark.parametrize(
    ("env", "auth_mode", "dev_identity", "secret"),
    [
        ("production", "mock", None, VALID_SECRET),
        ("production", "oidc", "1", VALID_SECRET),
        ("production", "oidc", None, None),
        ("production", "oidc", None, "short"),
    ],
)
def test_production_refuses_unsafe_configuration(
    monkeypatch: pytest.MonkeyPatch,
    env: str,
    auth_mode: str,
    dev_identity: str | None,
    secret: str | None,
) -> None:
    with pytest.raises(ValidationError):
        _settings(
            monkeypatch,
            APP_ENV=env,
            AUTH_MODE=auth_mode,
            ENABLE_DEV_IDENTITY=dev_identity,
            SESSION_SECRET=secret,
            DATABASE_URL="postgresql+psycopg://cyberjab_app@localhost/cyberjab_dev",
        )


def test_production_without_database_url_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        _settings(
            monkeypatch,
            APP_ENV="production",
            AUTH_MODE="oidc",
            SESSION_SECRET=VALID_SECRET,
        )


def test_production_with_oidc_and_strong_secret_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(
        monkeypatch,
        APP_ENV="production",
        AUTH_MODE="oidc",
        SESSION_SECRET=VALID_SECRET,
        DATABASE_URL="postgresql+psycopg://cyberjab_app@localhost/cyberjab_dev",
    )
    assert settings.app_env is AppEnv.PRODUCTION
    assert settings.auth_mode is AuthMode.OIDC


def test_unknown_log_level_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        _settings(
            monkeypatch,
            APP_ENV="development",
            AUTH_MODE="mock",
            LOG_LEVEL="LOUD",
        )


def test_development_allows_mock_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(
        monkeypatch,
        APP_ENV="development",
        AUTH_MODE="mock",
        ENABLE_DEV_IDENTITY="1",
    )
    assert settings.enable_dev_identity is True


def test_operator_api_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch, APP_ENV="development", AUTH_MODE="mock")
    assert settings.enable_operator_api is False


def test_operator_api_can_be_enabled_outside_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    development = _settings(
        monkeypatch,
        APP_ENV="development",
        AUTH_MODE="mock",
        ENABLE_OPERATOR_API="1",
    )
    testing = _settings(
        monkeypatch,
        APP_ENV="test",
        AUTH_MODE="mock",
        ENABLE_OPERATOR_API="1",
    )
    assert development.enable_operator_api is True
    assert testing.enable_operator_api is True


def test_production_refuses_the_operator_api(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        _settings(
            monkeypatch,
            APP_ENV="production",
            AUTH_MODE="oidc",
            SESSION_SECRET=VALID_SECRET,
            DATABASE_URL="postgresql+psycopg://cyberjab_app@localhost/cyberjab_dev",
            ENABLE_OPERATOR_API="1",
        )


def test_dev_identity_is_refused_outside_development(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValidationError):
        _settings(
            monkeypatch,
            APP_ENV="test",
            AUTH_MODE="mock",
            ENABLE_DEV_IDENTITY="1",
        )
