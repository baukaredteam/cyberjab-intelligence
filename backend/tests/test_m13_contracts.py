"""M13 H-08: OpenAPI delta against the 1d10236 baseline and generated.ts parity.

The baseline is frozen into this file as name lists and canonical SHA-256
digests, so the test runs in CI without git history. It proves:

* zero removed paths and zero removed schemas;
* exactly four new path groups / five new operations (see NEW_OPERATIONS);
* every pre-existing path item and every pre-existing schema is byte-identical
  to the baseline except the two documented extensions ExportOut.source_refs
  and FeedbackOut (status enum + nullable verdict/triaged_at/triaged_by);
* the frozen analyst DTOs, operator snapshot and generated.ts stay pinned.

``generated.ts`` is regenerated with openapi-typescript into a temporary file
and compared byte-for-byte whenever node + node_modules are available (the
local gate and the frontend CI job); the backend CI job has no node_modules,
so there the pinned SHA-256 of generated.ts is checked instead and the
frontend job's ``pnpm generate:api && git diff --exit-code`` remains the
regeneration proof.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, cast

from app.main import create_app
from app.operator_main import create_operator_app
from tests.conftest import build_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
ANALYST_SNAPSHOT = REPO_ROOT / "contracts" / "analyst" / "openapi.json"
OPERATOR_SNAPSHOT = REPO_ROOT / "contracts" / "operator" / "openapi.json"
GENERATED_TS = REPO_ROOT / "apps" / "analyst-web" / "src" / "api" / "generated.ts"
OPENAPI_TYPESCRIPT_CLI = (
    REPO_ROOT
    / "apps"
    / "analyst-web"
    / "node_modules"
    / "openapi-typescript"
    / "bin"
    / "cli.js"
)

# Four new path groups, five new operations: two on intel-notifications, one
# on the intel-notification detail, one on deliverables and one on triage.
NEW_PATHS: dict[str, list[str]] = {
    "/api/analyst/v1/customers/{customer_id}/intel-notifications": ["get", "post"],
    "/api/analyst/v1/customers/{customer_id}/intel-notifications/{notification_id}": [
        "get"
    ],
    "/api/analyst/v1/deliverables": ["get"],
    "/api/analyst/v1/feedback/{feedback_id}/triage": ["post"],
}
NEW_OPERATIONS = sorted((path, method) for path, methods in NEW_PATHS.items() for method in methods)

# V1-01 adds one manual report-import operation and three schemas on top of the
# frozen M13 delta; the 1d10236 baseline itself is unchanged.
V1_NEW_PATHS: dict[str, list[str]] = {
    "/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/imports": [
        "post"
    ],
}
V1_OPERATIONS = sorted(
    (path, method) for path, methods in V1_NEW_PATHS.items() for method in methods
)
V1_ADDED_SCHEMAS = ("ReportBodyIn", "ReportImportIn", "ReportImportOut")

# V3-02 adds the fetch-live operation and two schemas on top of the same frozen
# baseline; the shared EgressQueryArguments wire model gains the optional ``q``.
V3_NEW_PATHS: dict[str, list[str]] = {
    "/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/fetch-live": [
        "post"
    ],
}
V3_OPERATIONS = sorted(
    (path, method) for path, methods in V3_NEW_PATHS.items() for method in methods
)
V3_ADDED_SCHEMAS = ("LiveFetchIn", "LiveFetchOut")
V3_EXTENDED_SCHEMAS = ("EgressQueryArguments",)

# M15-07 adds the tenant-scoped multi-agent surface: nine paths carrying eleven
# operations, plus the closed schemas they introduce, on the same frozen
# baseline. The base paths and schemas stay byte-identical; only these are new.
M15_NEW_PATHS: dict[str, list[str]] = {
    "/api/analyst/v1/customers/{customer_id}/multiagent/profiles": ["post", "get"],
    "/api/analyst/v1/customers/{customer_id}/multiagent/profiles/{profile_id}:decide": [
        "post"
    ],
    "/api/analyst/v1/customers/{customer_id}/multiagent/provider-keys": ["post", "get"],
    "/api/analyst/v1/customers/{customer_id}/multiagent/tools": ["get"],
    "/api/analyst/v1/customers/{customer_id}/multiagent/runs": ["post"],
    "/api/analyst/v1/customers/{customer_id}/multiagent/runs/{run_id}": ["get"],
    "/api/analyst/v1/customers/{customer_id}/multiagent/runs/{run_id}/stream": ["get"],
    "/api/analyst/v1/customers/{customer_id}/multiagent/runs/{run_id}:promote": ["post"],
    "/api/analyst/v1/customers/{customer_id}/multiagent/memory": ["get"],
}
M15_OPERATIONS = sorted(
    (path, method) for path, methods in M15_NEW_PATHS.items() for method in methods
)
M15_ADDED_SCHEMAS = (
    "AgentMemoryOut",
    "AgentProfileIn",
    "AgentProfileOut",
    "CandidateOut",
    "CandidateRunDetailOut",
    "CandidateRunIn",
    "CandidateRunOut",
    "CandidateValidationOut",
    "ConsolidationOut",
    "ExecutionEvent",
    "ModelCallSummaryOut",
    "ProfileDecisionIn",
    "PromoteIn",
    "PromotionOut",
    "ProviderKeyEntry",
    "ProviderKeyIn",
    "ProviderKeyOut",
    "ProviderKeysOut",
    "ToolDescriptor",
    "WorkerTaskOut",
)

EXTENDED_SCHEMAS = ("ExportOut", "FeedbackOut")
ADDED_SCHEMAS = (
    "DeliverableOut",
    "DeliverableRevisionOut",
    "FeedbackTriageRequest",
    "HarnessArtifactRefOut",
    "IntelNotificationOut",
    "IntelNotificationRequest",
)

BASE_PATH_COUNT = 121
BASE_SCHEMA_COUNT = 207
BASE_PATHS_SHA256 = "f35eb95ffad40b00b8c37a8e4d586e56fe5c3f9eee07990217ffce3822120b8b"
BASE_SCHEMAS_SHA256 = "e481fd4c4e0eb8bc9fa8b91ef2274924adef810b38fc5047c389a2c00d1fd625"
EXTENDED_BASE_SHA256 = {
    "ExportOut": "68bc6740718f8aaf42fe34023861fa08827516f85643bb4cb54292295c0356c7",
    "FeedbackOut": "718a3b2b79a959114470040ecde61c6721771877753959370c87ef16f7e6c376",
}
V3_EXTENDED_BASE_SHA256 = {
    "EgressQueryArguments": (
        "1ec9d569c93184cf3c66e614b6cbdfbe2a78172124bf983994b294e010006c8c"
    ),
}
ADDED_SCHEMAS_SHA256 = "38273a9bf7ffe0db1bfb78e30cfea8587a8a5b192d8d0cf6c96316d56cb9c537"
FROZEN_DTO_SHA256 = {
    "ProductOut": "e93ea7e2380bf1179f0d88974f611131d3b14b3e4d62de03a8c30aa9e439103e",
    "ProductRevisionOut": "98e867055c47de0be687d5f5b449a39e4d7d286263772719749a7f84381ab7cc",
    "SourceRefOut": "d21e86c05ae86bccf9654d88886fda9bc84f095780fe0cf1e2d2cb4e170dedf2",
    "ProductDraftRequest": "afea4a9c7f12fe341795b92783a309bbc97b038011c26d2f921a93297bab9eca",
    "DeliveryOut": "e45666ffdd4028f9ef33592df7aaf213836502078ed3b0ad47e40707cacd8f41",
    "ExportRequest": "b12977282d4e91fcfefdeecfce5120ad3c304d836bb83b11a3c51e714d5fd396",
    "DeliveryRequest": "41bf928e5d80159fb27dbd5c1769021c187b5fc85527ff94c1bb14eb3796018d",
    "ErrorEnvelope": "730c8264a54e1191ea71919952efb2f22d6cbdedafbac4df917bb8b41a896d34",
}
OPERATOR_SHA256 = "2ecf56e82289201faaaf0e96bafb643d286f398317738138dc69c993d7717c9d"
OPERATOR_PATHS = [
    "/api/operator/v1/adapter-calls",
    "/api/operator/v1/budget",
    "/api/operator/v1/ingestions",
    "/api/operator/v1/ingestions/drain",
    "/api/operator/v1/ingestions/{job_id}",
    "/api/operator/v1/ingestions/{job_id}/retry",
    "/api/operator/v1/jobs",
]
PINNED_GENERATED_TS_SHA256 = (
    "4b3a7e4d02f1024e8897033d50d7f33240b10b30b05bc4efdbfdff9c23cd9242"
)
OPERATOR_ONLY_PROPERTIES = {
    "dedupe_key",
    "adapter_key",
    "invoke_count",
    "budget",
    "usage",
    "spend",
    "raw_error",
}

BASE_PATH_NAMES: tuple[str, ...] = (
    '/api/analyst/v1/analyses',
    '/api/analyst/v1/analyses/{analysis_id}',
    '/api/analyst/v1/analyses/{analysis_id}/history',
    '/api/analyst/v1/analyses/{analysis_id}/hypothesis',
    '/api/analyst/v1/analyses/{analysis_id}/observations',
    '/api/analyst/v1/analyses/{analysis_id}/review-decisions',
    '/api/analyst/v1/analyses/{analysis_id}/submit',
    '/api/analyst/v1/analyses/{analysis_id}/validation-outcomes',
    '/api/analyst/v1/assessment/admiralty-ratings',
    '/api/analyst/v1/assessment/admiralty-ratings/{rating_id}:review',
    '/api/analyst/v1/assessment/claims',
    '/api/analyst/v1/assessment/claims/{claim_id}',
    '/api/analyst/v1/assessment/claims/{claim_id}:review',
    '/api/analyst/v1/assessment/evidence',
    '/api/analyst/v1/customers',
    '/api/analyst/v1/customers/{customer_id}/agents/definitions',
    '/api/analyst/v1/customers/{customer_id}/agents/definitions/{definition_id}',
    '/api/analyst/v1/customers/{customer_id}/agents/definitions/{definition_id}/decisions',
    '/api/analyst/v1/customers/{customer_id}/agents/definitions/{definition_id}/enabled',
    '/api/analyst/v1/customers/{customer_id}/agents/definitions/{definition_id}/versions',
    '/api/analyst/v1/customers/{customer_id}/agents/hypotheses/from-feed',
    '/api/analyst/v1/customers/{customer_id}/agents/runs',
    '/api/analyst/v1/customers/{customer_id}/agents/runs/pooled',
    '/api/analyst/v1/customers/{customer_id}/agents/runs/{run_id}',
    '/api/analyst/v1/customers/{customer_id}/agents/sessions',
    '/api/analyst/v1/customers/{customer_id}/agents/sessions/{session_id}',
    '/api/analyst/v1/customers/{customer_id}/agents/skills',
    '/api/analyst/v1/customers/{customer_id}/agents/skills/{skill_id}',
    '/api/analyst/v1/customers/{customer_id}/agents/skills/{skill_id}/versions',
    '/api/analyst/v1/customers/{customer_id}/agents/workers',
    '/api/analyst/v1/customers/{customer_id}/agents/workers/{worker_id}',
    '/api/analyst/v1/customers/{customer_id}/agents/workers/{worker_id}/test-run',
    '/api/analyst/v1/customers/{customer_id}/analyst-keys',
    '/api/analyst/v1/customers/{customer_id}/analyst-keys/me',
    '/api/analyst/v1/customers/{customer_id}/analyst-keys/rotate',
    '/api/analyst/v1/customers/{customer_id}/cloud/audit',
    '/api/analyst/v1/customers/{customer_id}/cloud/hypotheses/{proposal_id}',
    '/api/analyst/v1/customers/{customer_id}/cloud/hypotheses/{proposal_id}/context',
    '/api/analyst/v1/customers/{customer_id}/cloud/model',
    '/api/analyst/v1/customers/{customer_id}/copilot/agents',
    '/api/analyst/v1/customers/{customer_id}/copilot/relevance/{report_id}/{report_revision_id}/explain',
    '/api/analyst/v1/customers/{customer_id}/copilot/sessions',
    '/api/analyst/v1/customers/{customer_id}/copilot/sessions/{session_id}',
    '/api/analyst/v1/customers/{customer_id}/copilot/sessions/{session_id}/messages',
    '/api/analyst/v1/customers/{customer_id}/copilot/suggestions/{suggestion_id}/apply',
    '/api/analyst/v1/customers/{customer_id}/copilot/suggestions/{suggestion_id}/discard',
    '/api/analyst/v1/customers/{customer_id}/egress/audit',
    '/api/analyst/v1/customers/{customer_id}/egress/sources/{source_id}',
    '/api/analyst/v1/customers/{customer_id}/egress/sources/{source_id}/preview',
    '/api/analyst/v1/customers/{customer_id}/feed-items',
    '/api/analyst/v1/customers/{customer_id}/feed-items/{item_id}/report-link',
    '/api/analyst/v1/customers/{customer_id}/feed-proposals',
    '/api/analyst/v1/customers/{customer_id}/feed-proposals/{proposal_id}/decisions',
    '/api/analyst/v1/customers/{customer_id}/feed-ratings',
    '/api/analyst/v1/customers/{customer_id}/feed-report-link-events',
    '/api/analyst/v1/customers/{customer_id}/feed-sources',
    '/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/fetch',
    '/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/status',
    '/api/analyst/v1/customers/{customer_id}/harness/report-run-context',
    '/api/analyst/v1/customers/{customer_id}/harness/runs',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/advance',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/cancel',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/h1/decisions',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/h2/decisions',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/h3/decisions',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/outcome',
    '/api/analyst/v1/customers/{customer_id}/harness/runs/{run_id}/timeline',
    '/api/analyst/v1/customers/{customer_id}/history',
    '/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/generate',
    '/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/queue',
    '/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}',
    '/api/analyst/v1/customers/{customer_id}/hunting/hypotheses/{hypothesis_id}/decisions',
    '/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}',
    '/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}/decisions',
    '/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/suggestions/{suggestion_id}/preview',
    '/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads',
    '/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/proposals',
    '/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/redaction-confirmations',
    '/api/analyst/v1/customers/{customer_id}/hunting/log-onboarding/uploads/{upload_id}/structure',
    '/api/analyst/v1/customers/{customer_id}/hypothesis-generations',
    '/api/analyst/v1/customers/{customer_id}/hypothesis-proposals',
    '/api/analyst/v1/customers/{customer_id}/hypothesis-proposals/{proposal_id}/decisions',
    '/api/analyst/v1/customers/{customer_id}/inventory',
    '/api/analyst/v1/customers/{customer_id}/inventory-revisions',
    '/api/analyst/v1/customers/{customer_id}/onboarding/suggestions/{suggestion_id}',
    '/api/analyst/v1/customers/{customer_id}/onboarding/suggestions/{suggestion_id}/decisions',
    '/api/analyst/v1/customers/{customer_id}/onboarding/suggestions/{suggestion_id}/preview',
    '/api/analyst/v1/customers/{customer_id}/onboarding/threads',
    '/api/analyst/v1/customers/{customer_id}/onboarding/threads/{thread_id}/messages',
    '/api/analyst/v1/customers/{customer_id}/onboarding/threads/{thread_id}/messages/{message_id}/uploads',
    '/api/analyst/v1/customers/{customer_id}/onboarding/threads/{thread_id}/uploads/{upload_id}/suggestions',
    '/api/analyst/v1/customers/{customer_id}/pir',
    '/api/analyst/v1/customers/{customer_id}/pir-revisions',
    '/api/analyst/v1/customers/{customer_id}/profile',
    '/api/analyst/v1/customers/{customer_id}/profile-imports',
    '/api/analyst/v1/customers/{customer_id}/profile-imports:preview',
    '/api/analyst/v1/customers/{customer_id}/profile-revisions',
    '/api/analyst/v1/customers/{customer_id}/revisions/{entity_type}/{revision_id}',
    '/api/analyst/v1/customers/{customer_id}/revisions/{entity_type}:approve',
    '/api/analyst/v1/customers/{customer_id}/revisions/{entity_type}:diff',
    '/api/analyst/v1/customers/{customer_id}/revisions/{entity_type}:reject',
    '/api/analyst/v1/intelligence',
    '/api/analyst/v1/intelligence/needs-context',
    '/api/analyst/v1/intelligence/{report_id}',
    '/api/analyst/v1/intelligence/{report_id}/matches/{customer_id}',
    '/api/analyst/v1/matches/{match_id}/override',
    '/api/analyst/v1/matches/{match_id}/reassess',
    '/api/analyst/v1/matches/{match_id}/revisions',
    '/api/analyst/v1/me',
    '/api/analyst/v1/memory/history',
    '/api/analyst/v1/memory/records',
    '/api/analyst/v1/products',
    '/api/analyst/v1/products/{product_id}',
    '/api/analyst/v1/products/{product_id}/deliveries',
    '/api/analyst/v1/products/{product_id}/export',
    '/api/analyst/v1/products/{product_id}/exports',
    '/api/analyst/v1/reviews/queue',
    '/api/analyst/v1/search',
    '/health',
    '/ready',
)

BASE_SCHEMA_NAMES: tuple[str, ...] = (
    'AdmiraltyProposalIn',
    'AdmiraltyProposalOut',
    'AdmiraltyRatingOut',
    'AdvanceArtifact',
    'AdvanceOut',
    'AdvanceRequest',
    'AgentDefinitionIn',
    'AgentDefinitionOut',
    'AgentEnabledIn',
    'AgentEnabledOut',
    'AgentRunOut',
    'AgentSessionOut',
    'AnalysisResponse',
    'AnalysisStepOut',
    'AnalystKeyIn',
    'AnalystKeyOut',
    'AnalystKeyWriteOut',
    'ApprovalOut',
    'ApproveRequest',
    'ArtifactRef',
    'ArtifactView',
    'AssessmentReviewOut',
    'AssessmentReviewRequest',
    'BudgetLimits',
    'BudgetSpec',
    'BudgetSpent',
    'CancelRunRequest',
    'ChatMessageIn',
    'ClaimDetail',
    'ClaimOut',
    'ClaimRequest',
    'CloudModelAuditOut',
    'CloudModelProviderConfigOut',
    'CopilotAgentListOut',
    'CopilotAgentOut',
    'CopilotContextRef',
    'CopilotMessageIn',
    'CopilotMessageListOut',
    'CopilotMessageOut',
    'CopilotRelevanceExplainOut',
    'CopilotRelevanceFactorOut',
    'CopilotSessionCreateIn',
    'CopilotSessionListOut',
    'CopilotSessionOut',
    'CopilotSessionPatchIn',
    'CopilotSuggestionDecisionIn',
    'CopilotSuggestionOut',
    'CopilotToolCallOut',
    'CopilotTurnOut',
    'CustomerHistoryEntry',
    'CustomerSummary',
    'DecisionOut',
    'DecisionRequest',
    'DefinitionDecisionRequest',
    'DeliveryOut',
    'DeliveryRequest',
    'DiffEntry',
    'DiffRequest',
    'DiffResponse',
    'DispositionCounts',
    'EditHypothesisRequest',
    'EgressAuditOut',
    'EgressPolicyOut',
    'EgressQueryArguments',
    'EgressQueryWire',
    'EntityRefIn',
    'ErrorEnvelope',
    'EvidenceOut',
    'EvidencePointer',
    'EvidenceRequest',
    'ExportOut',
    'ExportRequest',
    'FactorOut',
    'FeedItemOut',
    'FeedReportLinkEventOut',
    'FeedReportLinkOut',
    'FeedSyncOut',
    'FeedbackOut',
    'FewShotExample',
    'FieldCatalogEntryOut',
    'FieldSuggestionOut',
    'GateResultView',
    'GenerationOut',
    'GenerationRunOut',
    'H1DecisionOut',
    'H1DecisionRequest',
    'H2DecisionOut',
    'H2DecisionRequest',
    'H3DecisionOut',
    'H3DecisionRequest',
    'HTTPValidationError',
    'HistoryEntry',
    'HuntAdmiralty',
    'HuntAqlDraft',
    'HuntDecisionRequest',
    'HuntEvidenceQuote',
    'HuntFieldMapping',
    'HuntFieldOut',
    'HuntGenerateRequest',
    'HuntHypothesisCard',
    'HuntHypothesisView',
    'HuntLinkedAsset',
    'HuntLogStructureOut',
    'HuntLogUploadIn',
    'HuntOutcome',
    'HuntOutcomeIntake',
    'HuntPreviewEntry',
    'HuntReviewOut',
    'HuntSuggestionOut',
    'HuntSuggestionPreviewOut',
    'HypothesisBrief',
    'HypothesisDraftIn',
    'HypothesisDraftOut',
    'HypothesisOut',
    'HypothesisProposalOut',
    'HypothesisProposalRequest',
    'HypothesisRevisionOut',
    'ImportIssue',
    'ImportPreview',
    'IntelligenceItem',
    'InventoryAsset',
    'InventoryContent',
    'InventoryContentRequest',
    'InventoryField',
    'InventoryResponse',
    'InventoryRevisionDetailOut',
    'LinkIn',
    'LinkOut',
    'MatchDetail',
    'MatchRevisionOut',
    'McpSourceConfigIn',
    'McpSourceConfigOut',
    'McpSourceStatusIn',
    'MeResponse',
    'MemoryProposalIn',
    'MemoryRecordOut',
    'MemorySourceRefOut',
    'MessageOut',
    'ObservationOut',
    'ObservationRequest',
    'OnboardingDecisionOut',
    'OutcomeHit',
    'OutcomeHitInput',
    'OutcomeRecordOut',
    'OutcomeWindow',
    'OverrideRequest',
    'PirContent',
    'PirContentRequest',
    'PirRequirement',
    'PirResponse',
    'PreparedCard',
    'PreviewEntry',
    'ProductDraftRequest',
    'ProductOut',
    'ProductRevisionOut',
    'ProfileContentRequest',
    'ProfileImportPreviewRequest',
    'ProfileImportRequest',
    'ProfileResponse',
    'QueryPreviewIn',
    'QueryPreviewOut',
    'RatingDecisionRequest',
    'RatingOut',
    'RatingRequest',
    'ReadyStatus',
    'ReassessRequest',
    'RedactionConfirmIn',
    'RelevanceAssessment',
    'ReportContextRef',
    'ReviewDecisionRequest',
    'ReviewQueueItem',
    'RevisionDetailOut',
    'RevisionOut',
    'RevisionProposalRequest',
    'RunContextDraft',
    'RunContextTrigger',
    'RunCreateRequest',
    'RunEventView',
    'RunRequest',
    'RunTimelineView',
    'RunView',
    'Scope',
    'SearchHit',
    'SearchOut',
    'SearchRequest',
    'SearchSourceRefOut',
    'SkillIn',
    'SkillOut',
    'SkillRef',
    'SourceRefIn',
    'SourceRefOut',
    'StartAnalysisRequest',
    'SubmitHypothesisRequest',
    'SuggestedField',
    'SuggestionPreviewOut',
    'SuggestionRequest',
    'ThreadCreateIn',
    'ThreadOut',
    'ToolCallRecord',
    'TriggerRef',
    'UploadIn',
    'UploadedFileOut',
    'ValidationError',
    'ValidationOutcomeRequest',
    'ValidationReport',
    'WorkerIn',
    'WorkerOut',
)


def _canonical(node: Any) -> str:
    return json.dumps(node, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(node: Any) -> str:
    return hashlib.sha256(_canonical(node).encode("utf-8")).hexdigest()


def _analyst_contract() -> dict[str, Any]:
    assert ANALYST_SNAPSHOT.exists(), (
        "contracts/analyst/openapi.json is missing; run "
        "`uv run --directory backend python export_openapi.py`"
    )
    return cast(dict[str, Any], json.loads(ANALYST_SNAPSHOT.read_text(encoding="utf-8")))


def _operator_contract() -> dict[str, Any]:
    assert OPERATOR_SNAPSHOT.exists(), (
        "contracts/operator/openapi.json is missing; run "
        "`uv run --directory backend python export_operator_openapi.py`"
    )
    return cast(dict[str, Any], json.loads(OPERATOR_SNAPSHOT.read_text(encoding="utf-8")))


def _property_names(node: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            names.update(properties)
        for value in node.values():
            names |= _property_names(value)
    elif isinstance(node, list):
        for value in node:
            names |= _property_names(value)
    return names


def test_openapi_snapshots_match_their_models() -> None:
    current = create_app(build_settings()).openapi()
    assert current == _analyst_contract()
    operator = create_operator_app(build_settings(enable_operator_api=True)).openapi()
    assert operator == _operator_contract()


def test_openapi_delta_has_zero_removed_paths_and_five_new_operations() -> None:
    current = _analyst_contract()
    paths = current["paths"]
    assert len(BASE_PATH_NAMES) == BASE_PATH_COUNT
    removed = sorted(set(BASE_PATH_NAMES) - set(paths))
    assert removed == [], f"REMOVED_PATHS={len(removed)}: {removed}"

    expected_paths = {**NEW_PATHS, **V1_NEW_PATHS, **V3_NEW_PATHS, **M15_NEW_PATHS}
    expected_operations = sorted(
        [*NEW_OPERATIONS, *V1_OPERATIONS, *V3_OPERATIONS, *M15_OPERATIONS]
    )
    added = sorted(set(paths) - set(BASE_PATH_NAMES))
    assert added == sorted(expected_paths), f"unexpected added paths: {added}"
    assert {path: sorted(paths[path]) for path in added} == {
        path: sorted(methods) for path, methods in expected_paths.items()
    }
    assert len(NEW_PATHS) == 4
    assert len(NEW_OPERATIONS) == 5
    assert len(V1_NEW_PATHS) == 1
    assert len(V1_OPERATIONS) == 1
    assert len(V3_NEW_PATHS) == 1
    assert len(V3_OPERATIONS) == 1
    assert len(M15_NEW_PATHS) == 9
    assert len(M15_OPERATIONS) == 11
    assert sorted(
        (path, method) for path in added for method in paths[path]
    ) == expected_operations

    # Every pre-existing path item is byte-identical to the 1d10236 baseline.
    existing = {name: paths[name] for name in BASE_PATH_NAMES}
    assert _sha(existing) == BASE_PATHS_SHA256

    intel = paths["/api/analyst/v1/customers/{customer_id}/intel-notifications"]
    intel_ok = intel["post"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert intel_ok == {"$ref": "#/components/schemas/IntelNotificationOut"}
    assert intel["post"]["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/IntelNotificationRequest"
    }
    intel_list = intel["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert intel_list == {
        "items": {"$ref": "#/components/schemas/IntelNotificationOut"},
        "title": (
            "Response List Notifications Api Analyst V1 Customers  Customer Id  "
            "Intel Notifications Get"
        ),
        "type": "array",
    }
    intel_detail = paths[
        "/api/analyst/v1/customers/{customer_id}/intel-notifications/{notification_id}"
    ]
    assert set(intel_detail) == {"get"}
    assert intel_detail["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ] == {"$ref": "#/components/schemas/IntelNotificationOut"}

    deliverables = paths["/api/analyst/v1/deliverables"]
    assert set(deliverables) == {"get"}
    deliverable_list = deliverables["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    assert deliverable_list["items"] == {"$ref": "#/components/schemas/DeliverableOut"}
    assert deliverable_list["type"] == "array"

    triage = paths["/api/analyst/v1/feedback/{feedback_id}/triage"]
    assert set(triage) == {"post"}
    assert triage["post"]["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/FeedbackOut"
    }
    assert triage["post"]["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/FeedbackTriageRequest"
    }


def test_base_schemas_unchanged_except_the_two_documented_extensions() -> None:
    schemas = _analyst_contract()["components"]["schemas"]
    assert len(BASE_SCHEMA_NAMES) == BASE_SCHEMA_COUNT
    removed = sorted(set(BASE_SCHEMA_NAMES) - set(schemas))
    assert removed == [], f"REMOVED_SCHEMAS={len(removed)}: {removed}"

    added = sorted(set(schemas) - set(BASE_SCHEMA_NAMES))
    assert added == sorted(
        (*ADDED_SCHEMAS, *V1_ADDED_SCHEMAS, *V3_ADDED_SCHEMAS, *M15_ADDED_SCHEMAS)
    )
    for name in (*V1_ADDED_SCHEMAS, *V3_ADDED_SCHEMAS, *M15_ADDED_SCHEMAS):
        assert schemas[name].get("additionalProperties") is False, name

    skipped = set(EXTENDED_SCHEMAS) | set(V3_EXTENDED_SCHEMAS)
    unchanged = {
        name: schemas[name]
        for name in BASE_SCHEMA_NAMES
        if name not in skipped
    }
    assert len(unchanged) == BASE_SCHEMA_COUNT - len(skipped)
    restored = {
        **unchanged,
        "EgressQueryArguments": _baseline_egress_query_arguments(
            schemas["EgressQueryArguments"]
        ),
    }
    assert _sha(restored) == BASE_SCHEMAS_SHA256

    for name, expected in FROZEN_DTO_SHA256.items():
        assert name in BASE_SCHEMA_NAMES, name
        assert name not in EXTENDED_SCHEMAS, name
        assert _sha(schemas[name]) == expected, f"{name} differs from the baseline"

    # ProductDraftForm never existed in the analyst (or operator) contract; the
    # frozen DTO set above covers every baseline schema, so nothing is skipped.
    assert not any(name.endswith("Form") for name in BASE_SCHEMA_NAMES)
    assert not any(name.endswith("Form") for name in schemas)
    operator_schemas = _operator_contract()["components"]["schemas"]
    assert not any(name.endswith("Form") for name in operator_schemas)

    for name in ADDED_SCHEMAS:
        assert schemas[name].get("additionalProperties") is False, name
    assert _sha({name: schemas[name] for name in ADDED_SCHEMAS}) == ADDED_SCHEMAS_SHA256

    for name in EXTENDED_SCHEMAS:
        assert _sha(schemas[name]) != EXTENDED_BASE_SHA256[name], name
    for name, baseline in V3_EXTENDED_BASE_SHA256.items():
        assert _sha(schemas[name]) != baseline, name


def _baseline_egress_query_arguments(schema: dict[str, Any]) -> dict[str, Any]:
    normalized = copy.deepcopy(schema)
    normalized["properties"].pop("q", None)
    normalized["properties"]["query"] = {
        "maxLength": 512,
        "minLength": 1,
        "title": "Query",
        "type": "string",
    }
    normalized["required"] = ["query"]
    normalized["description"] = (
        "The only outbound argument shape: exactly one ``query`` key."
    )
    return normalized


def test_egress_query_arguments_adds_only_the_optional_q_key() -> None:
    args = _analyst_contract()["components"]["schemas"]["EgressQueryArguments"]
    assert set(args["properties"]) == {"query", "q"}
    assert args.get("required", []) == []
    nullable_str = {
        "anyOf": [
            {"maxLength": 512, "minLength": 1, "type": "string"},
            {"type": "null"},
        ],
    }
    assert args["properties"]["q"] == {**nullable_str, "title": "Q"}
    assert args["properties"]["query"] == {**nullable_str, "title": "Query"}
    assert (
        _sha(_baseline_egress_query_arguments(args))
        == V3_EXTENDED_BASE_SHA256["EgressQueryArguments"]
    )


def test_new_m13_dtos_match_their_contracts() -> None:
    schemas = _analyst_contract()["components"]["schemas"]

    intel_request = schemas["IntelNotificationRequest"]
    assert set(intel_request["properties"]) == {
        "match_revision_id",
        "title",
        "body",
    }
    assert set(intel_request["required"]) == {"match_revision_id", "title", "body"}

    intel_out = schemas["IntelNotificationOut"]
    assert set(intel_out["properties"]) == {
        "id",
        "customer_id",
        "match_revision_id",
        "product_type",
        "current_revision",
    }
    assert intel_out["properties"]["product_type"]["const"] == "INTEL_NOTIFICATION"
    assert intel_out["properties"]["current_revision"] == {
        "$ref": "#/components/schemas/ProductRevisionOut"
    }

    deliverable = schemas["DeliverableOut"]
    assert set(deliverable["properties"]) == {
        "id",
        "customer_id",
        "product_type",
        "hypothesis_id",
        "match_revision_id",
        "harness_run_id",
        "current_revision",
    }
    assert deliverable["properties"]["product_type"]["enum"] == [
        "ANALYSIS_BRIEF",
        "HUNT_REPORT",
        "INTEL_NOTIFICATION",
    ]
    for nullable in ("hypothesis_id", "match_revision_id", "harness_run_id"):
        variants = deliverable["properties"][nullable]["anyOf"]
        assert {"type": "null"} in variants, nullable

    deliverable_revision = schemas["DeliverableRevisionOut"]
    assert deliverable_revision["properties"]["source_refs"]["items"] == {
        "anyOf": [
            {"$ref": "#/components/schemas/SourceRefOut"},
            {"$ref": "#/components/schemas/HarnessArtifactRefOut"},
        ]
    }

    artifact_ref = schemas["HarnessArtifactRefOut"]
    assert set(artifact_ref["properties"]) == {"artifactId", "digest"}
    assert set(artifact_ref["required"]) == {"artifactId", "digest"}

    triage_request = schemas["FeedbackTriageRequest"]
    assert set(triage_request["properties"]) == {"verdict", "note"}
    assert triage_request["required"] == ["verdict"]
    assert triage_request["properties"]["verdict"]["enum"] == [
        "USEFUL",
        "NOT_USEFUL",
        "NEEDS_FOLLOWUP",
    ]
    assert triage_request["properties"]["note"]["anyOf"] == [
        {"maxLength": 2000, "type": "string"},
        {"type": "null"},
    ]


def test_export_out_source_refs_is_the_source_or_artifact_union() -> None:
    export_out = _analyst_contract()["components"]["schemas"]["ExportOut"]
    source_refs = export_out["properties"]["source_refs"]
    assert source_refs["items"] == {
        "anyOf": [
            {"$ref": "#/components/schemas/SourceRefOut"},
            {"$ref": "#/components/schemas/HarnessArtifactRefOut"},
        ],
    }

    # Restoring the baseline item schema must reproduce the baseline ExportOut
    # hash exactly: source_refs.items is the only difference.
    normalized = copy.deepcopy(export_out)
    normalized["properties"]["source_refs"]["items"] = {
        "$ref": "#/components/schemas/SourceRefOut"
    }
    assert _sha(normalized) == EXTENDED_BASE_SHA256["ExportOut"]


def test_feedback_out_status_enum_and_nullable_triage_fields() -> None:
    feedback_out = _analyst_contract()["components"]["schemas"]["FeedbackOut"]
    properties = feedback_out["properties"]
    status = properties["status"]
    assert status["enum"] == ["DRAFT", "TRIAGED"]
    assert "const" not in status
    assert feedback_out["required"] == [
        "id",
        "delivery_id",
        "status",
        "due_at",
        "occurred_at",
    ]
    assert properties["verdict"]["anyOf"] == [
        {"enum": ["USEFUL", "NOT_USEFUL", "NEEDS_FOLLOWUP"], "type": "string"},
        {"type": "null"},
    ]
    assert properties["triaged_at"]["anyOf"] == [
        {"format": "date-time", "type": "string"},
        {"type": "null"},
    ]
    assert properties["triaged_by"]["anyOf"] == [
        {"format": "uuid", "type": "string"},
        {"type": "null"},
    ]
    assert set(properties) == {
        "id",
        "delivery_id",
        "status",
        "due_at",
        "occurred_at",
        "verdict",
        "triaged_at",
        "triaged_by",
    }

    # Removing the three additive fields and restoring the DRAFT literal must
    # reproduce the baseline FeedbackOut hash exactly.
    normalized = copy.deepcopy(feedback_out)
    for key in ("verdict", "triaged_at", "triaged_by"):
        normalized["properties"].pop(key)
    normalized["properties"]["status"] = {
        "const": "DRAFT",
        "title": "Status",
        "type": "string",
    }
    assert _sha(normalized) == EXTENDED_BASE_SHA256["FeedbackOut"]


def test_analyst_contract_has_no_operator_surface_and_operator_snapshot_is_unchanged() -> None:
    contract = _analyst_contract()
    assert not any(path.startswith("/api/operator") for path in contract["paths"])
    leaked = _property_names(contract) & OPERATOR_ONLY_PROPERTIES
    assert leaked == set(), f"operator-only properties leaked into analyst: {leaked}"

    schemas = contract["components"]["schemas"]
    for name in ADDED_SCHEMAS:
        assert not (_property_names(schemas[name]) & OPERATOR_ONLY_PROPERTIES), name

    operator = _operator_contract()
    assert _sha(operator) == OPERATOR_SHA256
    assert sorted(operator["paths"]) == OPERATOR_PATHS
    assert not any(path.startswith("/api/analyst") for path in operator["paths"])
    assert sorted(operator["components"]["schemas"]) == [
        "AdapterCallView",
        "BudgetView",
        "DrainResult",
        "ErrorEnvelope",
        "IngestionJobView",
        "IngestionRequest",
    ]


def test_generated_typescript_is_byte_stable_and_carries_the_m13_surface() -> None:
    assert GENERATED_TS.exists(), f"{GENERATED_TS} is missing"
    generated = GENERATED_TS.read_text(encoding="utf-8")
    for needle in (
        '"/api/analyst/v1/customers/{customer_id}/intel-notifications": {',
        '"/api/analyst/v1/customers/{customer_id}/intel-notifications/{notification_id}": {',
        '"/api/analyst/v1/deliverables": {',
        '"/api/analyst/v1/feedback/{feedback_id}/triage": {',
        '"/api/analyst/v1/customers/{customer_id}/feed-sources/{source_id}/fetch-live": {',
        "LiveFetchIn: {",
        "LiveFetchOut: {",
        "DeliverableOut: {",
        "DeliverableRevisionOut: {",
        "HarnessArtifactRefOut: {",
        "IntelNotificationOut: {",
        "IntelNotificationRequest: {",
        "FeedbackTriageRequest: {",
        'status: "DRAFT" | "TRIAGED";',
        "verdict?:",
        "triaged_at?: string | null;",
        "triaged_by?: string | null;",
        'source_refs: (components["schemas"]["SourceRefOut"] | '
        'components["schemas"]["HarnessArtifactRefOut"])[];',
    ):
        assert needle in generated, f"generated.ts is missing {needle!r}"

    node = shutil.which("node")
    if node and OPENAPI_TYPESCRIPT_CLI.exists():
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "generated.ts"
            result = subprocess.run(
                [node, str(OPENAPI_TYPESCRIPT_CLI), str(ANALYST_SNAPSHOT), "-o", str(out)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            assert result.returncode == 0, result.stderr[-2000:]
            assert out.read_bytes() == GENERATED_TS.read_bytes(), (
                "generated.ts is not byte-identical to openapi-typescript output; "
                "run `pnpm --dir apps/analyst-web run generate:api`"
            )
    else:
        # The backend CI job has no node_modules; the frontend CI job runs
        # `pnpm generate:api` and fails on any diff. Here the pinned digest
        # still freezes the committed file.
        digest = hashlib.sha256(GENERATED_TS.read_bytes()).hexdigest()
        assert digest == PINNED_GENERATED_TS_SHA256, (
            "generated.ts drifted without a regeneration check; "
            "run `pnpm --dir apps/analyst-web run generate:api`"
        )
