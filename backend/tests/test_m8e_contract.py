"""M8-E contract: the additive M8 paths and their frozen DTO projections.

The snapshot is the committed analyst contract; these assertions pin the M8
additions without changing any pre-M8 path or schema.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.main import create_app
from tests.conftest import build_settings

SNAPSHOT = Path(__file__).resolve().parents[2] / "contracts" / "analyst" / "openapi.json"

M8_SCHEMAS = {
    "HypothesisProposalOut",
    "ReportContextRef",
    "CloudModelAuditOut",
    "CloudModelProviderConfigOut",
    "EgressPolicyOut",
    "EgressAuditOut",
    "QueryPreviewOut",
    "FeedReportLinkOut",
    "FeedReportLinkEventOut",
}

PROVIDER_CONFIG_FIELDS = {"alias", "modelRef", "enabled", "egressEnabled"}
FORBIDDEN_SECRET_FIELDS = {
    "endpoint",
    "endpointRef",
    "apiKey",
    "apiKeyRef",
    "key",
    "token",
    "prompt",
    "promptText",
    "reportBody",
    "organizationName",
}


def _contract() -> dict[str, Any]:
    assert SNAPSHOT.exists(), (
        "contracts/analyst/openapi.json is missing; run "
        "`uv run --directory backend python export_openapi.py`"
    )
    return json.loads(SNAPSHOT.read_text(encoding="utf-8"))


def test_m8_schemas_are_exported_additively() -> None:
    contract = _contract()
    assert set(contract["components"]["schemas"]) >= M8_SCHEMAS
    assert create_app(build_settings()).openapi() == contract


def test_cloud_provider_projection_is_neutral() -> None:
    schemas = _contract()["components"]["schemas"]
    provider = schemas["CloudModelProviderConfigOut"]
    assert set(provider["properties"]) == PROVIDER_CONFIG_FIELDS
    assert provider.get("additionalProperties") is not True
    audit = schemas["CloudModelAuditOut"]
    assert set(audit["properties"]) == {
        "id",
        "customerId",
        "providerAlias",
        "modelRef",
        "status",
        "promptTokens",
        "completionTokens",
        "costEstimate",
        "payloadDigest",
        "attempts",
        "createdAt",
    }


def test_no_secret_or_content_field_leaks_into_the_m8_schemas() -> None:
    schemas = _contract()["components"]["schemas"]
    for name in ("CloudModelProviderConfigOut", "CloudModelAuditOut", "ReportContextRef"):
        properties = set(schemas[name]["properties"])
        assert properties & FORBIDDEN_SECRET_FIELDS == set(), (name, properties)
    assert "text" not in schemas["ReportContextRef"]["properties"]
    assert "hypothesis" not in schemas["HypothesisProposalOut"]["properties"]
