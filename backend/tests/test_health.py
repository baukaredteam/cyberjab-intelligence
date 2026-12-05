"""Health endpoint and correlation ID behavior."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "env": "test"}


def test_correlation_id_is_echoed(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "test-correlation-id"})
    assert response.headers["x-request-id"] == "test-correlation-id"


def test_correlation_id_is_generated(client: TestClient) -> None:
    response = client.get("/health")
    assert response.headers["x-request-id"]
