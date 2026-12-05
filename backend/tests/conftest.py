"""Shared test fixtures."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import AppEnv, AuthMode, Settings
from app.main import create_app


def build_settings(**overrides: object) -> Settings:
    """Build explicit test settings that ignore the ambient environment."""
    values: dict[str, object] = {
        "app_env": AppEnv.TEST,
        "auth_mode": AuthMode.MOCK,
        "database_url": None,
        "database_url_migrator": None,
        "enable_dev_identity": False,
        "log_level": "INFO",
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(build_settings())) as test_client:
        yield test_client
