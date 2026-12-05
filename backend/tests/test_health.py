"""Health, readiness and correlation ID behavior."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import build_settings


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_without_database_is_not_configured(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_configured"}


def test_correlation_id_is_echoed(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "test-correlation-id"})
    assert response.headers["x-request-id"] == "test-correlation-id"


def test_correlation_id_is_generated(client: TestClient) -> None:
    response = client.get("/health")
    assert response.headers["x-request-id"]


def test_correlation_id_with_header_injection_is_replaced(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "bad id with spaces"})
    assert response.headers["x-request-id"] != "bad id with spaces"


def test_correlation_id_is_not_duplicated(client: TestClient) -> None:
    response = client.get("/does-not-exist", headers={"X-Request-ID": "cid-404"})
    assert response.headers.get_list("x-request-id") == ["cid-404"]


def test_method_not_allowed_keeps_allow_header(client: TestClient) -> None:
    response = client.post("/health")
    assert response.status_code == 405
    assert response.headers.get("allow") == "GET"


def test_unexpected_error_has_envelope_and_correlation_header(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app: FastAPI = create_app(build_settings())
    app.add_api_route("/boom", _boom, methods=["GET"])
    with (
        TestClient(app, raise_server_exceptions=False) as client,
        caplog.at_level(logging.ERROR),
    ):
        response = client.get("/boom", headers={"X-Request-ID": "boom-id"})
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "INTERNAL"
    assert body["correlation_id"] == "boom-id"
    assert response.headers["x-request-id"] == "boom-id"
    records = [r for r in caplog.records if r.getMessage().startswith("Unhandled error")]
    assert records, "the 500 must be logged"
    assert getattr(records[0], "correlation_id", None) == "boom-id"


def test_not_found_uses_envelope(client: TestClient) -> None:
    response = client.get("/does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "NOT_FOUND"
    assert body["correlation_id"]


def test_method_not_allowed_uses_envelope(client: TestClient) -> None:
    response = client.post("/health")
    assert response.status_code == 405
    assert response.json()["code"] == "METHOD_NOT_ALLOWED"


def _boom() -> None:
    raise RuntimeError("boom")
