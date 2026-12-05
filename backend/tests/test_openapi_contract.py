"""The committed OpenAPI snapshot is the frozen analyst contract (M1-01)."""

from __future__ import annotations

import json
from pathlib import Path

from app.main import create_app
from tests.conftest import build_settings

SNAPSHOT = Path(__file__).resolve().parents[2] / "contracts" / "analyst" / "openapi.json"


def test_openapi_matches_frozen_snapshot() -> None:
    assert SNAPSHOT.exists(), (
        "contracts/analyst/openapi.json is missing; run "
        "`uv run --directory backend python export_openapi.py`"
    )
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    current = create_app(build_settings()).openapi()
    assert current == expected
