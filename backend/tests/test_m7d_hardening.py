"""M7-D hardening: poolless regression tests for the P2 fixes.

Covers the field-count refusal (P2-1), the source-url SSRF guard (P2-6) and the
feed adapter page bound (P2-5). Database-backed cases live in the M7-A/B/C
suites, where their harness already exists.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.db_errors import integrity_error
from app.core.errors import ConflictError, NotFoundError
from app.core.errors import ValidationError as AppValidationError
from app.integrations.field_suggestion_port.mock_adapter import MockFieldSuggestionPort
from app.integrations.mcp_source.config import McpConfigError, validate_url
from app.integrations.mcp_source.port import McpSourceConfig
from app.integrations.threadlinqs_feed_port.mock_adapter import MockThreadlinqsFeedPort
from app.integrations.threadlinqs_feed_port.port import FeedAdapterUnavailableError
from app.modules.customers import field_onboarding
from app.modules.customers.field_onboarding import (
    MAX_FIELDS,
    build_suggestion,
    suggest_from_text,
)
from app.modules.customers.log_parsers import parse_log


def _source_config() -> McpSourceConfig:
    return McpSourceConfig(
        config_id=uuid.uuid4(),
        customer_id=uuid.uuid4(),
        url="https://intel.threadlinqs.com/mcp",
        auth_mode="cimd_oauth",
        auth_secret_ref="vault://synthetic/m7a",
        tool_allowlist=("list_reports",),
        sync_schedule="interval:15m",
        enabled=True,
        source_reliability="B",
    )


class _OverflowMcp:
    """A list tool that ignores the requested limit."""

    def list_tools(self, config: McpSourceConfig) -> tuple[str, ...]:
        return ("list_reports",)

    def call_tool(
        self,
        config: McpSourceConfig,
        tool: str,
        args: Mapping[str, object],
    ) -> Mapping[str, object]:
        limit = int(args["limit"])  # type: ignore[arg-type]
        item = {
            "external_id": "synthetic-1",
            "published_at": "2026-01-01T00:00:00Z",
            "payload": {"title": "synthetic"},
        }
        return {"items": [item for _ in range(limit + 1)]}


def test_six_hundred_fields_are_a_422_not_a_500() -> None:
    document = json.dumps({f"field_{index}": index for index in range(600)})
    parsed = parse_log(document)
    assert len(parsed.field_names()) == 600

    with pytest.raises(field_onboarding.OnboardingParseError) as refused:
        build_suggestion(parsed, source_category="linux", product="synthetic")
    assert refused.value.code == "FIELD_LIMIT"

    with pytest.raises(AppValidationError) as http_error:
        suggest_from_text(
            document,
            source_category="linux",
            product="synthetic",
            mask_ips=False,
            mask_usernames=False,
            port=MockFieldSuggestionPort(),
        )
    assert http_error.value.status_code == 422
    assert http_error.value.code == "VALIDATION"


def test_the_field_limit_accepts_exactly_the_bound() -> None:
    document = json.dumps(
        {f"field_{index}": index for index in range(MAX_FIELDS)}
    )
    proposal, detected_format, provenance = suggest_from_text(
        document,
        source_category="linux",
        product="synthetic",
        mask_ips=False,
        mask_usernames=False,
        port=MockFieldSuggestionPort(),
    )
    assert detected_format == "json"
    assert provenance == "parser"
    assert len(proposal.fields) == MAX_FIELDS


@pytest.mark.parametrize(
    "url",
    [
        "https://localhost/mcp",
        "https://api.localhost/mcp",
        "https://127.0.0.1/mcp",
        "https://127.1/mcp",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/mcp",
        "https://172.16.4.4/mcp",
        "https://192.168.1.10/mcp",
        "https://100.64.0.1/mcp",
        "https://[::1]/mcp",
        "https://[fe80::1]/mcp",
        "https://[::ffff:127.0.0.1]/mcp",
        "https://metadata.google.internal/computeMetadata/v1",
        "https://printer.local/mcp",
        "https://2130706433/mcp",
        "https://0x7f000001/mcp",
    ],
)
def test_source_urls_cannot_target_internal_addresses(url: str) -> None:
    with pytest.raises(McpConfigError):
        validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://intel.threadlinqs.com/mcp",
        "https://8.8.8.8/mcp",
        "https://example.com/mcp",
    ],
)
def test_public_source_urls_stay_valid(url: str) -> None:
    assert validate_url(url) == url


def test_adapter_refuses_a_page_wider_than_the_requested_limit() -> None:
    port = MockThreadlinqsFeedPort(_OverflowMcp(), _source_config())
    with pytest.raises(FeedAdapterUnavailableError):
        port.list_since(None, 5)

class _PgError:
    def __init__(self, pgcode: str) -> None:
        self.pgcode = pgcode


def test_a_unique_race_is_a_409_and_a_vanished_parent_is_a_404() -> None:
    duplicate = IntegrityError("insert", {}, _PgError("23505"))
    mapped = integrity_error(duplicate, conflict="already exists")
    assert isinstance(mapped, ConflictError)
    assert mapped.status_code == 409

    vanished = IntegrityError("insert", {}, _PgError("23503"))
    missing = integrity_error(vanished, conflict="already exists", missing="gone")
    assert isinstance(missing, NotFoundError)
    assert missing.status_code == 404
