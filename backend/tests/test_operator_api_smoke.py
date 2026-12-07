"""Operator factory, DTO and normalization checks that need no database."""

from __future__ import annotations

import hashlib
import json

import pytest
from pydantic import ValidationError

from app.core.config import AppEnv, Settings
from app.integrations.intelligence_port.mock_adapter import MockIntelligenceAdapter
from app.integrations.intelligence_port.port import (
    AdapterUnavailableError,
    RawDocument,
)
from app.interfaces.operator_api.schemas import IngestionJobView, IngestionRequest
from app.operations.normalization import (
    NormalizedReport,
    dedupe_key,
    normalize,
)
from app.operator_main import create_operator_app
from tests.conftest import build_settings

OPERATOR_PATHS = {
    "/api/operator/v1/ingestions",
    "/api/operator/v1/ingestions/{job_id}",
    "/api/operator/v1/ingestions/{job_id}/retry",
    "/api/operator/v1/ingestions/drain",
    "/api/operator/v1/jobs",
    "/api/operator/v1/budget",
    "/api/operator/v1/adapter-calls",
}
DOMAIN_FIELDS = {
    "source_key",
    "title",
    "summary",
    "affected_platforms",
    "applicability",
    "sectors",
    "geography",
}


def test_factory_refuses_to_start_without_the_flag() -> None:
    with pytest.raises(RuntimeError, match="fail-closed"):
        create_operator_app(build_settings())


def test_factory_refuses_production_even_with_a_forged_settings_object() -> None:
    forged = Settings.model_construct(
        app_env=AppEnv.PRODUCTION,
        auth_mode="oidc",
        database_url="postgresql+psycopg://cyberjab_app@localhost/cyberjab",
        enable_operator_api=True,
    )
    with pytest.raises(RuntimeError, match="production"):
        create_operator_app(forged)


def test_operator_app_exposes_only_the_named_paths() -> None:
    app = create_operator_app(build_settings(enable_operator_api=True))
    assert set(app.openapi()["paths"]) == OPERATOR_PATHS


def test_operator_schemas_forbid_extra_fields() -> None:
    schemas = create_operator_app(build_settings(enable_operator_api=True)).openapi()[
        "components"
    ]["schemas"]
    for name in ("IngestionRequest", "IngestionJobView"):
        assert schemas[name]["additionalProperties"] is False


def test_ingestion_request_rejects_extra_and_unknown_document_keys() -> None:
    with pytest.raises(ValidationError):
        IngestionRequest.model_validate(
            {"document_key": "R1", "path": "../../etc/passwd"}
        )
    with pytest.raises(ValidationError):
        IngestionRequest.model_validate({"document_key": "R3"})
    assert IngestionRequest(document_key="R1").document_key == "R1"


def test_job_view_rejects_extra_fields() -> None:
    payload = {
        "job_id": "00000000-0000-4000-8000-000000000001",
        "status": "QUEUED",
        "result_revision_id": None,
        "error_category": None,
    }
    assert IngestionJobView.model_validate(payload).status == "QUEUED"
    with pytest.raises(ValidationError):
        IngestionJobView.model_validate({**payload, "raw_error": "boom"})


def test_normalized_report_rejects_claims_and_needs() -> None:
    with pytest.raises(ValidationError):
        NormalizedReport.model_validate(
            {
                "source_key": "mock-intake:R1",
                "title": "t",
                "summary": "s",
                "affected_platforms": [],
                "applicability": "partial",
                "sectors": [],
                "geography": [],
                "claims": ["should not be here"],
            }
        )


def test_normalization_drops_claims_needs_and_unknown_keys() -> None:
    adapter = MockIntelligenceAdapter()
    for document_key in ("R1", "R2", "with-unknown-keys"):
        report = normalize(
            adapter.fetch(document_key), document_key=document_key
        )
        dumped = report.model_dump()
        assert set(dumped) == DOMAIN_FIELDS
        assert report.source_key == f"mock-intake:{document_key}"
        assert "claims" not in dumped and "needs" not in dumped
        assert "provider_hint" not in dumped

    r1 = normalize(adapter.fetch("R1"), document_key="R1")
    unknown = normalize(
        adapter.fetch("with-unknown-keys"), document_key="with-unknown-keys"
    )
    assert unknown.title == r1.title
    assert unknown.summary == r1.summary
    assert unknown.affected_platforms == r1.affected_platforms
    # The operator namespace is part of the projection, so the digest differs.
    assert dedupe_key(unknown) != dedupe_key(r1)


def test_digest_is_canonical_sha256_of_the_seven_fields() -> None:
    report = normalize(MockIntelligenceAdapter().fetch("R1"), document_key="R1")
    canonical = json.dumps(
        report.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert dedupe_key(report) == expected
    assert len(dedupe_key(report)) == 64


def test_mock_adapter_has_a_fixed_allowlist() -> None:
    adapter = MockIntelligenceAdapter()
    with pytest.raises(AdapterUnavailableError):
        adapter.fetch("../../etc/passwd")
    with pytest.raises(AdapterUnavailableError):
        adapter.fetch("R3")


def test_normalization_rejects_missing_required_fields() -> None:
    raw = RawDocument(document_key="R1", content=b"title: only a title\n")
    with pytest.raises(ValueError, match="summary"):
        normalize(raw, document_key="R1")
