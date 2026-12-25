# ruff: noqa: RUF001 - user-facing Russian text is intentional.
"""Copilot service: sessions, messages, deterministic turns and explain.

All copilot table reads and writes go through the 0047 definer functions.
Other objects are read through the existing services and projections; a tool
never executes AQL, publishes, delivers or decides a human gate. The only
model-adjacent path is the existing harness run creation call, which keeps its
own four-field allowlist and is not extended here.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.errors import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.policy import require_customer_access, require_role
from app.modules.audit.service import record as record_audit
from app.modules.copilot import agents as copilot_agents
from app.modules.copilot import contracts as c
from app.modules.copilot import intents as copilot_intents
from app.modules.copilot import policy, redaction, templates
from app.modules.copilot.errors import (
    CopilotAgentNotAvailable,
    CopilotContextNotFound,
    CopilotInvalidContext,
    CopilotMessageTooLong,
    CopilotRoleDenied,
    CopilotSecretRejected,
    CopilotSessionArchived,
    CopilotSessionNotFound,
    CopilotStaleContext,
    CopilotUnsafeContent,
)
from app.modules.customers import (
    approval_service,
    field_onboarding,
    inventory_service,
)
from app.modules.customers.importing import canonical_digest
from app.modules.customers.log_parsers import parse_log
from app.modules.harness import run_service
from app.modules.harness.contracts import (
    HuntPlan,
    HuntReportDraft,
    MemoryCandidateBatch,
    QueryDraftBatch,
    RunCreateRequest,
    RunView,
    TriggerRef,
)
from app.modules.harness.stages.planner import inventory_field_schema
from app.modules.harness.stages.query import query_digest
from app.modules.hunting import aql_static_check, review_service
from app.modules.hunting import log_onboarding as hunt_log_onboarding
from app.modules.hunting.relevance_gate import gate_evaluate
from app.modules.identity.scope import apply_identity_scope
from app.modules.relevance import service as relevance_service
from app.modules.relevance.engine import RULE_VERSION

MAX_LIST_LIMIT = 100
DEFAULT_LIST_LIMIT = 50
MAX_MESSAGE_ROWS = 500
_TECHNIQUE_RE = re.compile(r"T[0-9]{4}(?:\.[0-9]{3})?")
_BAD_TECHNIQUE_RE = re.compile(r"T[0-9]{4}(?:\.[0-9]{3})?")
_MAX_NOTE = 2000
MAX_QUERY_CONTENT = 4000
_ASSISTANT_SCREEN_FALLBACK = "Ответ скрыт: содержит секрет или недопустимый контент."


@dataclass(frozen=True)
class PostMessageOut:
    turn: c.CopilotTurnOut
    created: bool


@dataclass(frozen=True)
class _PendingSuggestion:
    target_kind: str
    target_ref: dict[str, Any]
    body: dict[str, Any]
    target_run_id: uuid.UUID | None = None
    target_hypothesis_id: uuid.UUID | None = None
    target_artifact_id: uuid.UUID | None = None
    target_report_id: uuid.UUID | None = None
    target_report_revision_id: uuid.UUID | None = None
    target_report_digest: str | None = None
    target_inventory_revision_id: uuid.UUID | None = None
    target_onboarding_thread_id: uuid.UUID | None = None


@dataclass(frozen=True)
class _ToolOutcome:
    text: str
    result_summary: dict[str, Any]
    suggestions: tuple[_PendingSuggestion, ...] = ()
    error_code: str | None = None
    surface_run_id: uuid.UUID | None = None


@dataclass(frozen=True)
class _PendingDecision:
    tool: str
    tool_class: str
    verdict: str
    reason: str
    args_digest: str
    result_digest: str | None
    duration_ms: int
    session_id: uuid.UUID
    agent_key: str


@dataclass
class _TurnState:
    budget: policy.CopilotMessageBudget = field(
        default_factory=lambda: policy.CopilotMessageBudget()
    )
    calls: list[c.CopilotToolCallOut] = field(default_factory=list)
    decisions: list[_PendingDecision] = field(default_factory=list)
    suggestions: list[_PendingSuggestion] = field(default_factory=list)
    segments: list[str] = field(default_factory=list)


def _json_value(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value


def _json_object(value: Any) -> dict[str, Any]:
    parsed = _json_value(value, {})
    if isinstance(parsed, Mapping):
        return {str(key): item for key, item in parsed.items()}
    return {}


def _json_list(value: Any) -> list[Any]:
    parsed = _json_value(value, [])
    return list(parsed) if isinstance(parsed, list) else []


def _error_digest(code: str) -> str:
    return hashlib.sha256(f"error:{code}".encode()).hexdigest()


def _short_code(exc: BaseException) -> str:
    reason = getattr(exc, "reason_code", None)
    if isinstance(reason, str) and reason:
        return reason[:64]
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code:
        return code[:64]
    return type(exc).__name__[:64]


def _is_session_archived_db_error(exc: DBAPIError) -> bool:
    state = getattr(getattr(exc, "orig", None), "sqlstate", None)
    return state == "23514" and "copilot:session_archived" in str(exc)


def _lock_session(session: Session, session_id: uuid.UUID) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"copilot:session:{session_id}"},
    )


_SUGGESTION_SCREEN_SKIP_KEYS: frozenset[str] = frozenset(
    {
        "artifactId",
        "cardDigest",
        "digest",
        "hypothesisId",
        "hypothesisRevisionId",
        "inventoryDigest",
        "inventoryRevisionId",
        "onboardingThreadId",
        "parentArtifactDigest",
        "parentArtifactId",
        "previewDigest",
        "queryHash",
        "reportDigest",
        "reportId",
        "reportRevisionId",
        "runId",
        "schemaVersion",
        "sourceArtifactDigest",
        "sourceArtifactId",
        "staticCheck",
        "staticCheckDigest",
        "statementDigest",
        "targetId",
        "targetKind",
        "uploadId",
        "candidateIndex",
        "candidateKind",
        "retentionDays",
        "queue",
    }
)


def _screen_query_text(text: str) -> str:
    """Screen AQL text with the contract limit of 4000 characters."""
    if len(text) > MAX_QUERY_CONTENT:
        raise CopilotMessageTooLong()
    if redaction.contains_secret(text):
        raise CopilotSecretRejected()
    masked = redaction.redact_text(text)
    redaction.assert_safe_content(masked)
    return masked


def _screen_suggestion_value(value: Any, key: str | None = None) -> Any:
    if key is not None and key in _SUGGESTION_SCREEN_SKIP_KEYS:
        return value
    if isinstance(value, str):
        if key == "query":
            return _screen_query_text(value)
        return redaction.screen_content(value, kind="suggestion")
    if isinstance(value, Mapping):
        return {
            item_key: _screen_suggestion_value(item, str(item_key))
            for item_key, item in value.items()
        }
    if isinstance(value, list):
        return [_screen_suggestion_value(item) for item in value]
    return value


def _refresh_suggestion_digests(
    target_kind: str,
    body: dict[str, Any],
    target_ref: Mapping[str, Any],
) -> None:
    if target_kind == "MEMORY_CANDIDATE":
        statement = body.get("statement")
        if isinstance(statement, str):
            body["statementDigest"] = canonical_digest({"statement": statement})
    elif target_kind == "QUERY_DRAFT":
        raw_draft = body.get("draft")
        if isinstance(raw_draft, Mapping):
            draft = dict(raw_draft)
            query = draft.get("query")
            if isinstance(query, str):
                draft["queryHash"] = query_digest(query)
                inventory_id = target_ref.get("inventoryRevisionId")
                if isinstance(inventory_id, str):
                    draft["staticCheckDigest"] = canonical_digest(
                        {
                            "query": query,
                            "status": "PASS",
                            "inventoryRevisionId": inventory_id,
                        }
                    )
            body["draft"] = draft
    elif target_kind == "FIELD_MAPPING":
        fields = body.get("fields")
        if isinstance(fields, list):
            body["previewDigest"] = canonical_digest(
                {
                    "uploadId": str(body.get("uploadId")),
                    "logSourceType": str(body.get("logSourceType")),
                    "inventoryRevisionId": str(body.get("inventoryRevisionId")),
                    "fields": fields,
                }
            )


def _screen_pending_suggestion(
    pending: _PendingSuggestion,
) -> _PendingSuggestion | None:
    try:
        target_ref = dict(pending.target_ref)
        if pending.target_kind == "FIELD_MAPPING" and isinstance(
            target_ref.get("logSourceType"), str
        ):
            target_ref["logSourceType"] = redaction.screen_content(
                cast(str, target_ref["logSourceType"]), kind="suggestion"
            )
        screened_body = _screen_suggestion_value(pending.body)
        if not isinstance(screened_body, Mapping):
            return None
        body = {str(key): item for key, item in screened_body.items()}
        _refresh_suggestion_digests(pending.target_kind, body, target_ref)
    except (CopilotSecretRejected, CopilotUnsafeContent, CopilotMessageTooLong):
        return None
    return _PendingSuggestion(
        target_kind=pending.target_kind,
        target_ref=target_ref,
        body=body,
        target_run_id=pending.target_run_id,
        target_hypothesis_id=pending.target_hypothesis_id,
        target_artifact_id=pending.target_artifact_id,
        target_report_id=pending.target_report_id,
        target_report_revision_id=pending.target_report_revision_id,
        target_report_digest=pending.target_report_digest,
        target_inventory_revision_id=pending.target_inventory_revision_id,
        target_onboarding_thread_id=pending.target_onboarding_thread_id,
    )


def _simplify_checked_text(
    *,
    static_check: str,
    inventory_revision_id: object,
    errors: Sequence[str] = (),
) -> str:
    if static_check == "PASS":
        return (
            "Черновик AQL перепроверен static-check (PASS) против inventory rev "
            f"{inventory_revision_id}; предложение ниже — новая PROPOSED-ревизия "
            "без изменений, исполнения нет."
        )
    details = "; ".join(errors)[:2000] if errors else "ошибки не детализированы"
    return (
        f"AQL не прошёл static-check (FAIL) против inventory rev "
        f"{inventory_revision_id}: {details}. Черновик-предложение не создано, "
        "исполнения нет."
    )


def _scope(session: Session, identity: Identity, customer_id: uuid.UUID) -> None:
    apply_identity_scope(session, identity)
    try:
        require_customer_access(identity, customer_id)
    except NotFoundError as exc:
        raise CopilotSessionNotFound() from exc
    try:
        require_role(identity, *policy.COPILOT_CHAT_ROLES)
    except ForbiddenError as exc:
        raise CopilotRoleDenied() from exc


def _context_columns(context: c.CopilotContextRef) -> dict[str, Any]:
    return {
        "kind": context.kind,
        "report_id": context.reportId,
        "report_revision_id": context.reportRevisionId,
        "report_digest": context.reportDigest,
        "hypothesis_id": context.huntHypothesisId,
        "harness_run_id": context.harnessRunId,
        "thread_id": context.onboardingThreadId,
        "context_digest": context.digest,
    }


def _context_from_session_row(row: Mapping[str, Any]) -> c.CopilotContextRef:
    kind = str(row["context_kind"])
    if kind == "CLIENT":
        return c.CopilotContextRef(kind="CLIENT")
    return c.build_context_ref(
        kind=cast(c.ContextKind, kind),
        reportId=cast(uuid.UUID | None, row.get("report_id")),
        reportRevisionId=cast(uuid.UUID | None, row.get("report_revision_id")),
        reportDigest=cast(str | None, row.get("report_digest")),
        huntHypothesisId=cast(uuid.UUID | None, row.get("hunt_hypothesis_id")),
        harnessRunId=cast(uuid.UUID | None, row.get("harness_run_id")),
        onboardingThreadId=cast(uuid.UUID | None, row.get("onboarding_thread_id")),
    )


def _session_rows_sql() -> str:
    return (
        "SELECT id, customer_id, user_id, title, context_kind, report_id, "
        "report_revision_id, report_digest, hunt_hypothesis_id, harness_run_id, "
        "onboarding_thread_id, context_digest, status, created_at, updated_at, "
        "last_message_at, archived_at "
        "FROM copilot.authorized_sessions(:user_id, CAST(:customer_ids AS uuid[])) "
        "WHERE customer_id = :customer_id"
    )


def _session_row(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
) -> dict[str, Any]:
    row = (
        session.execute(
            text(_session_rows_sql() + " AND id = :session_id"),
            {
                "user_id": identity.user_id,
                "customer_ids": [customer_id],
                "customer_id": customer_id,
                "session_id": session_id,
            },
        )
        .mappings()
        .first()
    )
    if row is None:
        raise CopilotSessionNotFound()
    return dict(row)


def _session_count_map(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, tuple[int, int]]:
    if not session_ids:
        return {}
    rows = (
        session.execute(
            text(
                "SELECT s.id, "
                "(SELECT count(*) FROM copilot.authorized_messages("
                ":user_id, CAST(:customer_ids AS uuid[]), s.id)) AS message_count, "
                "(SELECT count(*) FROM copilot.authorized_suggestions("
                ":user_id, CAST(:customer_ids AS uuid[]), s.id)) AS suggestion_count "
                "FROM unnest(CAST(:session_ids AS uuid[])) AS s(id)"
            ),
            {
                "user_id": identity.user_id,
                "customer_ids": [customer_id],
                "session_ids": list(session_ids),
            },
        )
        .mappings()
        .all()
    )
    return {
        cast(uuid.UUID, row["id"]): (
            int(row["message_count"]),
            int(row["suggestion_count"]),
        )
        for row in rows
    }


def _session_out(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
    *,
    counts: tuple[int, int] | None = None,
) -> c.CopilotSessionOut:
    session_id = cast(uuid.UUID, row["id"])
    if counts is None:
        counts = _session_count_map(
            session, identity, customer_id, [session_id]
        ).get(session_id, (0, 0))
    message_count, suggestion_count = counts
    last_message_at = cast(Any, row["last_message_at"])
    return c.CopilotSessionOut(
        id=session_id,
        customerId=cast(uuid.UUID, row["customer_id"]),
        userId=cast(uuid.UUID, row["user_id"]),
        title=str(row["title"]),
        context=_context_from_session_row(row),
        status=cast(Any, row["status"]),
        createdAt=cast(Any, row["created_at"]),
        updatedAt=cast(Any, row["updated_at"]),
        lastMessageAt=last_message_at,
        archivedAt=cast(Any, row["archived_at"]),
        messageCount=message_count,
        suggestionCount=suggestion_count,
        expiresAt=last_message_at + _retention_delta(),
    )


def _retention_delta() -> Any:
    from app.modules.copilot.retention import MESSAGE_RETENTION

    return MESSAGE_RETENTION


def _validate_context(
    session: Session,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
    *,
    for_patch: bool = False,
) -> None:
    if context.kind == "CLIENT":
        return
    if context.kind == "REPORT":
        match_row = session.execute(
            text(
                "SELECT 1 FROM relevance.matches "
                "WHERE customer_id = :customer_id AND report_id = :report_id"
            ),
            {"customer_id": customer_id, "report_id": context.reportId},
        ).scalar_one_or_none()
        if match_row is None:
            raise CopilotContextNotFound()
        belongs = session.execute(
            text(
                "SELECT intelligence.report_revision_belongs_to_report("
                "CAST(:revision_id AS uuid), CAST(:report_id AS uuid))"
            ),
            {
                "revision_id": context.reportRevisionId,
                "report_id": context.reportId,
            },
        ).scalar_one()
        if not bool(belongs):
            raise CopilotInvalidContext("report revision belongs to another report")
        latest = (
            session.execute(
                text(
                    "SELECT report_revision_id, content_digest "
                    "FROM intelligence.authorized_latest_report("
                    "CAST(:report_id AS uuid), CAST(:customer_ids AS uuid[]))"
                ),
                {
                    "report_id": context.reportId,
                    "customer_ids": [customer_id],
                },
            )
            .mappings()
            .first()
        )
        digest_ok = False
        if latest is not None and (
            latest["report_revision_id"] == context.reportRevisionId
            and str(latest["content_digest"]) == context.reportDigest
        ):
            digest_ok = True
        if not digest_ok:
            meta = (
                session.execute(
                    text(
                        "SELECT id, content_digest FROM intelligence.report_revision_meta("
                        "CAST(:revision_id AS uuid)) WHERE id = CAST(:revision_id AS uuid)"
                    ),
                    {"revision_id": context.reportRevisionId},
                )
                .mappings()
                .first()
            )
            if (
                meta is not None
                and str(meta["content_digest"]) == context.reportDigest
            ):
                digest_ok = True
        if not digest_ok:
            if for_patch:
                raise CopilotStaleContext()
            raise CopilotContextNotFound()
        if (
            for_patch
            and latest is not None
            and latest["report_revision_id"] != context.reportRevisionId
        ):
            raise CopilotStaleContext()
        return
    if context.kind == "HUNT_HYPOTHESIS":
        found = session.execute(
            text(
                "SELECT 1 FROM hunting.authorized_hunt_hypothesis("
                "CAST(:hypothesis_id AS uuid), CAST(:customer_ids AS uuid[]))"
            ),
            {
                "hypothesis_id": context.huntHypothesisId,
                "customer_ids": [customer_id],
            },
        ).scalar_one_or_none()
        if found is None:
            raise CopilotContextNotFound()
        return
    if context.kind == "HARNESS_RUN":
        run_row = run_service.fetch_run_row(
            session, customer_id, cast(uuid.UUID, context.harnessRunId)
        )
        if run_row is None:
            raise CopilotContextNotFound()
        return
    if context.kind == "FIELD_ONBOARDING":
        found = session.execute(
            text(
                "SELECT 1 FROM onboarding.authorized_threads("
                "CAST(:customer_ids AS uuid[])) "
                "WHERE id = CAST(:thread_id AS uuid) AND customer_id = :customer_id"
            ),
            {
                "customer_ids": [customer_id],
                "thread_id": context.onboardingThreadId,
                "customer_id": customer_id,
            },
        ).scalar_one_or_none()
        if found is None:
            raise CopilotContextNotFound()
        return
    raise CopilotInvalidContext()


def _create_session_audit(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    context: c.CopilotContextRef,
) -> None:
    record_audit(
        session,
        actor_id=identity.user_id,
        action="COPILOT_SESSION_CREATED",
        object_type="copilot_session",
        object_id=session_id,
        customer_id=customer_id,
        payload={
            "contextKind": context.kind,
            "contextDigest": context.digest,
            "agentKey": copilot_agents.BUILTIN_AGENT_KEY,
        },
    )


def create_session(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    body: c.CopilotSessionCreateIn,
) -> c.CopilotSessionOut:
    _scope(session, identity, customer_id)
    context = body.context
    _validate_context(session, customer_id, context)
    columns = _context_columns(context)
    row = (
        session.execute(
            text(
                "SELECT * FROM copilot.create_session("
                ":customer_id, :user_id, :title, :kind, CAST(:report_id AS uuid), "
                "CAST(:report_revision_id AS uuid), CAST(:report_digest AS text), "
                "CAST(:hypothesis_id AS uuid), CAST(:harness_run_id AS uuid), "
                "CAST(:thread_id AS uuid), CAST(:context_digest AS text))"
            ),
            {
                "customer_id": customer_id,
                "user_id": identity.user_id,
                "title": body.title,
                **columns,
            },
        )
        .mappings()
        .one()
    )
    row_dict = dict(row)
    session_id = cast(uuid.UUID, row_dict["id"])
    _create_session_audit(session, identity, customer_id, session_id, context)
    return _session_out(session, identity, customer_id, row_dict, counts=(0, 0))


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_sessions(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    status: str = "ALL",
    q: str | None = None,
    limit: int = DEFAULT_LIST_LIMIT,
    offset: int = 0,
) -> c.CopilotSessionListOut:
    _scope(session, identity, customer_id)
    safe_limit = max(1, min(MAX_LIST_LIMIT, limit))
    safe_offset = max(0, offset)
    clauses = ["s.customer_id = :customer_id"]
    params: dict[str, Any] = {
        "user_id": identity.user_id,
        "customer_ids": [customer_id],
        "customer_id": customer_id,
        "limit": safe_limit,
        "offset": safe_offset,
    }
    if status in {"OPEN", "ARCHIVED"}:
        clauses.append("s.status = :status")
        params["status"] = status
    search = (q or "").strip()
    if search:
        clauses.append("s.title ILIKE :q ESCAPE '\\'")
        params["q"] = f"%{_escape_like(search)}%"
    rows = (
        session.execute(
            text(
                "SELECT * FROM ("
                + _session_rows_sql()
                + ") s WHERE "
                + " AND ".join(clauses)
                + " ORDER BY s.last_message_at DESC, s.id DESC LIMIT :limit OFFSET :offset"
            ),
            params,
        )
        .mappings()
        .all()
    )
    row_dicts = [dict(row) for row in rows]
    counts = _session_count_map(
        session,
        identity,
        customer_id,
        [cast(uuid.UUID, row["id"]) for row in row_dicts],
    )
    return c.CopilotSessionListOut(
        items=[
            _session_out(
                session,
                identity,
                customer_id,
                row,
                counts=counts.get(cast(uuid.UUID, row["id"]), (0, 0)),
            )
            for row in row_dicts
        ]
    )


def get_session(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
) -> c.CopilotSessionOut:
    _scope(session, identity, customer_id)
    row = _session_row(session, identity, customer_id, session_id)
    return _session_out(session, identity, customer_id, row)


def patch_session(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    body: c.CopilotSessionPatchIn,
) -> c.CopilotSessionOut:
    _scope(session, identity, customer_id)
    _lock_session(session, session_id)
    current = _session_row(session, identity, customer_id, session_id)
    previous_status = str(current["status"])
    context = body.context
    if previous_status != "OPEN" and (context is not None or body.title is not None):
        raise CopilotSessionArchived()
    if context is not None:
        _validate_context(session, customer_id, context, for_patch=True)
    if body.title is not None:
        columns = {
            "kind": None,
            "report_id": None,
            "report_revision_id": None,
            "report_digest": None,
            "hypothesis_id": None,
            "harness_run_id": None,
            "thread_id": None,
            "context_digest": None,
        }
        title: str | None = body.title
        archive = False
    elif body.status == "ARCHIVED":
        columns = {
            "kind": None,
            "report_id": None,
            "report_revision_id": None,
            "report_digest": None,
            "hypothesis_id": None,
            "harness_run_id": None,
            "thread_id": None,
            "context_digest": None,
        }
        title = None
        archive = True
    elif context is not None:
        columns = _context_columns(context)
        title = None
        archive = False
    else:
        raise CopilotInvalidContext()
    try:
        row = (
            session.execute(
                text(
                    "SELECT * FROM copilot.update_session("
                    ":customer_id, :session_id, :title, :kind, CAST(:report_id AS uuid), "
                    "CAST(:report_revision_id AS uuid), CAST(:report_digest AS text), "
                    "CAST(:hypothesis_id AS uuid), CAST(:harness_run_id AS uuid), "
                    "CAST(:thread_id AS uuid), CAST(:context_digest AS text), :archive)"
                ),
                {
                    "customer_id": customer_id,
                    "session_id": session_id,
                    "title": title,
                    "archive": archive,
                    **columns,
                },
            )
            .mappings()
            .first()
        )
    except DBAPIError as exc:
        if _is_session_archived_db_error(exc):
            raise CopilotSessionArchived() from exc
        state = getattr(getattr(exc, "orig", None), "sqlstate", None)
        if state == "23514":
            raise ValidationError("invalid session update") from exc
        raise
    if row is None:
        raise CopilotSessionNotFound()
    row_dict = dict(row)
    if context is not None:
        record_audit(
            session,
            actor_id=identity.user_id,
            action="COPILOT_CONTEXT_CHANGED",
            object_type="copilot_session",
            object_id=session_id,
            customer_id=customer_id,
            payload={
                "contextKind": context.kind,
                "contextDigest": context.digest,
            },
        )
    if archive and previous_status == "OPEN" and str(row_dict["status"]) == "ARCHIVED":
        record_audit(
            session,
            actor_id=identity.user_id,
            action="COPILOT_SESSION_ARCHIVED",
            object_type="copilot_session",
            object_id=session_id,
            customer_id=customer_id,
            payload={"sessionId": str(session_id)},
        )
    return _session_out(session, identity, customer_id, row_dict)


def _message_rows(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    *,
    after_seq: int = 0,
) -> list[dict[str, Any]]:
    rows = (
        session.execute(
            text(
                "SELECT * FROM copilot.authorized_messages("
                ":user_id, CAST(:customer_ids AS uuid[]), :session_id) "
                "WHERE seq > :after_seq ORDER BY seq LIMIT :limit"
            ),
            {
                "user_id": identity.user_id,
                "customer_ids": [customer_id],
                "session_id": session_id,
                "after_seq": after_seq,
                "limit": MAX_MESSAGE_ROWS,
            },
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def _suggestion_rows(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
) -> list[dict[str, Any]]:
    rows = (
        session.execute(
            text(
                "SELECT * FROM copilot.authorized_suggestions("
                ":user_id, CAST(:customer_ids AS uuid[]), :session_id)"
            ),
            {
                "user_id": identity.user_id,
                "customer_ids": [customer_id],
                "session_id": session_id,
            },
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def _suggestion_out(
    row: Mapping[str, Any], identity: Identity, *, is_owner: bool
) -> c.CopilotSuggestionOut:
    target_kind = str(row["target_kind"])
    status = str(row["status"])
    return c.CopilotSuggestionOut(
        id=cast(uuid.UUID, row["id"]),
        sessionId=cast(uuid.UUID, row["session_id"]),
        messageId=cast(uuid.UUID, row["message_id"]),
        targetKind=cast(Any, target_kind),
        targetRef=_json_object(row["target_ref"]),
        body=_json_object(row["body"]),
        contentDigest=str(row["content_digest"]),
        status=cast(Any, status),
        agentKey=str(row["agent_key"]),
        createdAt=cast(Any, row["created_at"]),
        appliedBy=cast(uuid.UUID | None, row["applied_by"]),
        appliedAt=cast(Any, row["applied_at"]),
        discardedBy=cast(uuid.UUID | None, row["discarded_by"]),
        discardedAt=cast(Any, row["discarded_at"]),
        resultRef=(
            _json_object(row["result_ref"])
            if row.get("result_ref") is not None
            else None
        ),
        availableActions=cast(
            list[Any],
            policy.CopilotPolicy.available_actions(
                list(identity.roles),
                target_kind,
                status,
                is_owner=is_owner,
            ),
        ),
    )


def suggestion_out(
    row: Mapping[str, Any], identity: Identity, *, is_owner: bool
) -> c.CopilotSuggestionOut:
    """Public wrapper used by the H-05 Apply/Discard service."""
    return _suggestion_out(row, identity, is_owner=is_owner)


def _message_out(
    row: Mapping[str, Any],
    identity: Identity,
    *,
    is_owner: bool,
    suggestions_by_message: Mapping[uuid.UUID, list[dict[str, Any]]],
) -> c.CopilotMessageOut:
    message_id = cast(uuid.UUID, row["id"])
    context_ref = _json_object(row["context_ref"])
    calls = [
        c.CopilotToolCallOut.model_validate(item)
        for item in _json_list(row["tool_calls"])
    ]
    suggestions = [
        _suggestion_out(item, identity, is_owner=is_owner)
        for item in suggestions_by_message.get(message_id, [])
    ]
    return c.CopilotMessageOut(
        id=message_id,
        sessionId=cast(uuid.UUID, row["session_id"]),
        seq=int(row["seq"]),
        role=cast(Any, str(row["role"])),
        authorKind=cast(Any, str(row["author_kind"])),
        authorUserId=cast(uuid.UUID | None, row["author_user_id"]),
        agentKey=cast(str | None, row["agent_key"]),
        agentDefinitionId=cast(uuid.UUID | None, row["agent_definition_id"]),
        agentDefinitionVersion=cast(int | None, row["agent_definition_version"]),
        content=str(row["content"]),
        contextRef=c.CopilotContextRef.model_validate(context_ref),
        toolCalls=calls,
        suggestions=suggestions,
        createdAt=cast(Any, row["created_at"]),
    )


def _messages_out(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    rows: Sequence[Mapping[str, Any]],
) -> list[c.CopilotMessageOut]:
    owner_id = _session_owner_id(session, identity, customer_id, session_id)
    is_owner = owner_id == identity.user_id
    suggestion_rows = _suggestion_rows(session, identity, customer_id, session_id)
    by_message: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for suggestion in suggestion_rows:
        by_message.setdefault(cast(uuid.UUID, suggestion["message_id"]), []).append(
            suggestion
        )
    return [
        _message_out(
            row,
            identity,
            is_owner=is_owner,
            suggestions_by_message=by_message,
        )
        for row in rows
    ]


def _session_owner_id(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
) -> uuid.UUID:
    row = _session_row(session, identity, customer_id, session_id)
    return cast(uuid.UUID, row["user_id"])


def list_messages(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    after_seq: int = 0,
) -> c.CopilotMessageListOut:
    _scope(session, identity, customer_id)
    _session_row(session, identity, customer_id, session_id)
    rows = _message_rows(
        session,
        identity,
        customer_id,
        session_id,
        after_seq=max(0, after_seq),
    )
    return c.CopilotMessageListOut(
        items=_messages_out(session, identity, customer_id, session_id, rows)
    )


def _existing_turn(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    client_message_id: uuid.UUID,
) -> PostMessageOut | None:
    params = {
        "user_id": identity.user_id,
        "customer_ids": [customer_id],
        "session_id": session_id,
        "client_message_id": client_message_id,
    }
    user_row_raw = (
        session.execute(
            text(
                "SELECT * FROM copilot.authorized_messages("
                ":user_id, CAST(:customer_ids AS uuid[]), :session_id) "
                "WHERE role = 'user' "
                "AND client_message_id = CAST(:client_message_id AS uuid) "
                "ORDER BY seq LIMIT 1"
            ),
            params,
        )
        .mappings()
        .first()
    )
    if user_row_raw is None:
        return None
    user_row = dict(user_row_raw)
    user_seq = int(user_row["seq"])
    assistant_row_raw = (
        session.execute(
            text(
                "SELECT * FROM copilot.authorized_messages("
                ":user_id, CAST(:customer_ids AS uuid[]), :session_id) "
                "WHERE role = 'assistant' AND seq = :assistant_seq LIMIT 1"
            ),
            {**params, "assistant_seq": user_seq + 1},
        )
        .mappings()
        .first()
    )
    if assistant_row_raw is None:
        raise ConflictError("Copilot turn is incomplete")
    assistant_row = dict(assistant_row_raw)
    messages = _messages_out(
        session,
        identity,
        customer_id,
        session_id,
        [user_row, assistant_row],
    )
    user_out = next(item for item in messages if item.id == user_row["id"])
    assistant_out = next(item for item in messages if item.id == assistant_row["id"])
    return PostMessageOut(
        turn=c.CopilotTurnOut(
            userMessage=user_out,
            assistantMessage=assistant_out,
            suggestions=list(assistant_out.suggestions),
            toolCalls=list(assistant_out.toolCalls),
        ),
        created=False,
    )


def _lock_message_client_id(
    session: Session,
    session_id: uuid.UUID,
    client_message_id: uuid.UUID,
) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"copilot:message:{session_id}:{client_message_id}"},
    )


def _agent_for(
    session: Session, identity: Identity, customer_id: uuid.UUID, agent_key: str
) -> c.CopilotAgentOut:
    items = copilot_agents.list_copilot_agents(session, identity, customer_id)
    agent = copilot_agents.find_copilot_agent(items, agent_key)
    if agent is None:
        raise CopilotAgentNotAvailable()
    return agent


def _role_for(identity: Identity, tool: str, agent: c.CopilotAgentOut) -> str:
    allowed = policy.COPILOT_TOOL_ROLES.get(tool, frozenset())
    chat_roles = set(policy.COPILOT_CHAT_ROLES)
    for role in policy.COPILOT_CHAT_ROLES:
        if role in allowed and role in identity.roles:
            return role
    for role in identity.roles:
        if role in chat_roles:
            return role
    return "ANALYST"


def _arg_digest(
    context: c.CopilotContextRef,
    agent: c.CopilotAgentOut,
    intent: str,
    technique_id: str | None,
    *,
    digest_extra: str | None = None,
) -> str:
    payload: dict[str, Any] = {
        "context": context.model_dump(mode="json", exclude_none=True),
        "agentKey": agent.agentKey,
        "intent": intent,
        "techniqueId": technique_id,
    }
    if digest_extra is not None:
        payload["extraDigest"] = hashlib.sha256(digest_extra.encode("utf-8")).hexdigest()
    return canonical_digest(payload)


def _normalize_assistant_text(text: str) -> str:
    if len(text) <= c.MAX_ASSISTANT_CONTENT:
        return text
    suffix = "\n… (ответ усечён)"
    return text[: c.MAX_ASSISTANT_CONTENT - len(suffix)] + suffix


def _report_latest(
    session: Session, customer_id: uuid.UUID, report_id: uuid.UUID
) -> dict[str, Any] | None:
    row = (
        session.execute(
            text(
                "SELECT report_id, report_revision_id, revision_no, title, summary, "
                "affected_platforms, applicability, sectors, geography, content_digest "
                "FROM intelligence.authorized_latest_report("
                "CAST(:report_id AS uuid), CAST(:customer_ids AS uuid[]))"
            ),
            {"report_id": report_id, "customer_ids": [customer_id]},
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _match_revision_row(
    session: Session,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
) -> dict[str, Any] | None:
    row = (
        session.execute(
            text(
                "SELECT id, match_id, customer_id, report_id, report_revision_id, "
                "profile_revision_id, inventory_revision_id, revision_no, "
                "rule_version, outcome, rationale, factors, content_digest, actor, "
                "created_at FROM relevance.match_revisions "
                "WHERE customer_id = :customer_id AND report_id = :report_id "
                "AND report_revision_id = :report_revision_id "
                "ORDER BY revision_no DESC LIMIT 1"
            ),
            {
                "customer_id": customer_id,
                "report_id": report_id,
                "report_revision_id": report_revision_id,
            },
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _is_authored_revision(
    session: Session,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
) -> bool:
    match_exists = session.execute(
        text(
            "SELECT 1 FROM relevance.matches "
            "WHERE customer_id = :customer_id AND report_id = :report_id"
        ),
        {"customer_id": customer_id, "report_id": report_id},
    ).scalar_one_or_none()
    if match_exists is None:
        return False
    belongs = session.execute(
        text(
            "SELECT intelligence.report_revision_belongs_to_report("
            "CAST(:revision_id AS uuid), CAST(:report_id AS uuid))"
        ),
        {"revision_id": report_revision_id, "report_id": report_id},
    ).scalar_one()
    if not bool(belongs):
        return False
    if _match_revision_row(session, customer_id, report_id, report_revision_id) is not None:
        return True
    latest = _report_latest(session, customer_id, report_id)
    if latest is not None and latest["report_revision_id"] == report_revision_id:
        return True
    meta = (
        session.execute(
            text(
                "SELECT id FROM intelligence.report_revision_meta("
                "CAST(:revision_id AS uuid)) WHERE id = CAST(:revision_id AS uuid)"
            ),
            {"revision_id": report_revision_id},
        )
        .mappings()
        .first()
    )
    return meta is not None


def _factor_out(item: Mapping[str, Any]) -> c.CopilotRelevanceFactorOut:
    state = str(item.get("state", "UNKNOWN"))
    if state not in {"MATCH", "NO_MATCH", "UNKNOWN", "NOT_APPLICABLE"}:
        state = "UNKNOWN"
    factor = str(item.get("factor") or "unknown")[:64]
    evidence_field = item.get("evidence_field", item.get("evidenceField"))
    evidence_value = item.get("evidence_value", item.get("evidenceValue"))
    explanation = str(item.get("explanation") or "—")[:1000]
    return c.CopilotRelevanceFactorOut(
        factor=factor,
        state=cast(Any, state),
        evidenceField=(str(evidence_field)[:200] if evidence_field else None),
        evidenceValue=(str(evidence_value)[:300] if evidence_value else None),
        explanation=explanation or "—",
    )


def _computed_explanation(
    session: Session,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
) -> tuple[str, str, list[c.CopilotRelevanceFactorOut], str]:
    match_row = _match_revision_row(
        session, customer_id, report_id, report_revision_id
    )
    if match_row is not None:
        raw_factors = _json_list(match_row.get("factors"))
        factors = [
            _factor_out(item)
            for item in raw_factors
            if isinstance(item, Mapping)
        ]
        return (
            str(match_row["outcome"]),
            str(match_row["rule_version"])[:64],
            factors,
            str(match_row["rationale"])[:2000],
        )
    latest = _report_latest(session, customer_id, report_id)
    if latest is None or latest["report_revision_id"] != report_revision_id:
        raise CopilotContextNotFound()
    profile = approval_service.approved_revision(session, customer_id, "profile")
    inventory = approval_service.approved_revision(session, customer_id, "inventory")
    profile_content: Mapping[str, Any] = (
        profile.content if profile is not None else {}
    )
    applicability = str(latest["applicability"])
    if applicability not in {"partial", "exhaustive"}:
        applicability = "partial"
    relevant_input = relevance_service.relevance_input_for_profile(
        profile_content,
        platforms=tuple(str(item) for item in (latest["affected_platforms"] or ())),
        applicability=cast(Any, applicability),
        sectors=tuple(str(item) for item in (latest["sectors"] or ())),
        geography=tuple(str(item) for item in (latest["geography"] or ())),
        context_complete=profile is not None,
        inventory_approved=inventory is not None,
        rule_version=RULE_VERSION,
    )
    gate_out, result = gate_evaluate(customer_id, relevant_input)
    factors = [
        c.CopilotRelevanceFactorOut(
            factor=item.factor[:64],
            state=item.state,
            evidenceField=item.evidence_field[:200] if item.evidence_field else None,
            evidenceValue=item.evidence_value[:300] if item.evidence_value else None,
            explanation=(item.explanation or "—")[:1000],
        )
        for item in gate_out.factors
    ]
    rationale = (
        result.rationale
        if result is not None
        else "Approved profile, PIR and inventory revisions are required; "
        "missing context stays UNKNOWN rather than NO_MATCH."
    )
    return gate_out.outcome, gate_out.ruleVersion[:64], factors, rationale[:2000]


def _build_explanation(
    session: Session,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
    *,
    source: str = "PROFILE_EVALUATION",
    harness_run_id: uuid.UUID | None = None,
    artifacts: Sequence[Mapping[str, Any]] = (),
) -> c.CopilotRelevanceExplainOut:
    outcome, rule_version, factors, rationale = _computed_explanation(
        session, customer_id, report_id, report_revision_id
    )
    if source == "RUN_G0":
        run_context = next(
            (
                item
                for item in artifacts
                if str(item.get("artifact_type")) == "RUN_CONTEXT"
            ),
            None,
        )
        if run_context is not None:
            body = _json_object(run_context.get("body"))
            relevance = _json_object(body.get("relevance"))
            pinned_outcome = relevance.get("outcome")
            if pinned_outcome in {"MATCH", "NO_MATCH", "UNKNOWN"}:
                outcome = str(pinned_outcome)
            pinned_rule = relevance.get("ruleVersion")
            if isinstance(pinned_rule, str) and pinned_rule:
                rule_version = pinned_rule[:64]
            pinned_factors = _json_list(relevance.get("factors"))
            if pinned_factors:
                by_name = {item.factor: item for item in factors}
                rebuilt: list[c.CopilotRelevanceFactorOut] = []
                for raw in pinned_factors:
                    name, state = _split_pinned_factor(raw)
                    base = by_name.get(name)
                    rebuilt.append(
                        c.CopilotRelevanceFactorOut(
                            factor=name[:64],
                            state=cast(Any, state),
                            evidenceField=base.evidenceField if base else None,
                            evidenceValue=base.evidenceValue if base else None,
                            explanation=(
                                base.explanation
                                if base is not None
                                else "Pinned in RUN_CONTEXT S0 (G0)."
                            ),
                        )
                    )
                factors = rebuilt
            if not rationale:
                rationale = "Relevance pinned in RUN_CONTEXT S0."
    return c.CopilotRelevanceExplainOut(
        reportRevisionId=report_revision_id,
        ruleVersion=rule_version,
        outcome=cast(Any, outcome),
        source=cast(Any, source),
        factors=factors,
        rationale=rationale or "Relevance rationale is unavailable.",
        harnessRunId=harness_run_id,
    )


def _split_pinned_factor(raw: Any) -> tuple[str, str]:
    text_value = str(raw)
    if ":" in text_value:
        name, state = text_value.rsplit(":", 1)
    else:
        name, state = text_value, "UNKNOWN"
    if state not in {"MATCH", "NO_MATCH", "UNKNOWN", "NOT_APPLICABLE"}:
        state = "UNKNOWN"
    return (name or "unknown", state)


def explain_relevance(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    report_id: uuid.UUID,
    report_revision_id: uuid.UUID,
) -> c.CopilotRelevanceExplainOut:
    _scope(session, identity, customer_id)
    if not _is_authored_revision(
        session, customer_id, report_id, report_revision_id
    ):
        raise CopilotContextNotFound()
    return _build_explanation(
        session, customer_id, report_id, report_revision_id
    )


def _find_technique_in_text(value: str) -> str | None:
    match = _TECHNIQUE_RE.search(value.upper())
    if match is None:
        return None
    candidate = match.group(0)
    if _BAD_TECHNIQUE_RE.fullmatch(candidate) is None:
        return None
    return candidate


def _walk_strings(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, Mapping):
        for item in value.values():
            found.extend(_walk_strings(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_walk_strings(item))
    return found


def _technique_from_context(
    session: Session,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
    artifacts: Sequence[Mapping[str, Any]],
) -> str | None:
    if context.kind == "REPORT" and context.reportId is not None:
        latest = _report_latest(session, customer_id, context.reportId)
        if latest is not None:
            for value in (latest.get("title"), latest.get("summary")):
                if isinstance(value, str):
                    technique = _find_technique_in_text(value)
                    if technique is not None:
                        return technique
    if context.kind == "HARNESS_RUN":
        for artifact in artifacts:
            for value in _walk_strings(artifact.get("body")):
                technique = _find_technique_in_text(value)
                if technique is not None:
                    return technique
    return None


def _field_type(name: str) -> str:
    lowered = name.lower()
    if lowered in {"eventid", "eventcode", "port", "count", "size", "bytes"}:
        return "int"
    if lowered in {"timestamp", "time", "starttime", "endtime"} or lowered.endswith(
        "_time"
    ):
        return "timestamp"
    if lowered == "ip" or lowered.endswith("_ip"):
        return "ip"
    return "keyword"


def _tool_explain_relevance(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
) -> _ToolOutcome:
    artifacts: list[dict[str, Any]] = []
    if context.kind == "REPORT":
        report_id = cast(uuid.UUID, context.reportId)
        report_revision_id = cast(uuid.UUID, context.reportRevisionId)
        if not _is_authored_revision(
            session, customer_id, report_id, report_revision_id
        ):
            raise CopilotContextNotFound()
        explanation = _build_explanation(
            session, customer_id, report_id, report_revision_id
        )
    elif context.kind == "HARNESS_RUN":
        run_id = cast(uuid.UUID, context.harnessRunId)
        run_row = run_service.fetch_run_row(session, customer_id, run_id)
        if run_row is None:
            raise CopilotContextNotFound()
        trigger = _json_object(run_row.get("trigger_ref"))
        raw_report_id = trigger.get("reportId")
        raw_revision_id = trigger.get("reportRevisionId")
        if not isinstance(raw_report_id, str) or not isinstance(
            raw_revision_id, str
        ):
            return _ToolOutcome(
                text="Не хватает контекста: у run нет пина отчёта.",
                result_summary={"error": "report_pin_missing"},
                error_code="report_pin_missing",
            )
        report_uuid = uuid.UUID(raw_report_id)
        revision_uuid = uuid.UUID(raw_revision_id)
        artifacts = run_service.fetch_artifacts(session, customer_id, run_id)
        explanation = _build_explanation(
            session,
            customer_id,
            report_uuid,
            revision_uuid,
            source="RUN_G0",
            harness_run_id=run_id,
            artifacts=artifacts,
        )
    else:
        return _ToolOutcome(
            text="Не хватает контекста: нужен отчёт (REPORT) или run (HARNESS_RUN).",
            result_summary={"error": "needs_context"},
            error_code="needs_context",
        )
    factor_dicts = [item.model_dump(mode="json") for item in explanation.factors]
    text_out = templates.explain_relevance_response(
        outcome=explanation.outcome,
        rule_version=explanation.ruleVersion,
        factors=factor_dicts,
        source=explanation.source,
    )
    return _ToolOutcome(
        text=text_out,
        result_summary={
            "reportRevisionId": str(explanation.reportRevisionId),
            "outcome": explanation.outcome,
            "ruleVersion": explanation.ruleVersion,
            "source": explanation.source,
            "factorCount": len(explanation.factors),
        },
    )


def _tool_object_status(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
) -> _ToolOutcome:
    kind = context.kind
    if kind == "HUNT_HYPOTHESIS":
        hypothesis_id = cast(uuid.UUID, context.huntHypothesisId)
        store = review_service.SqlHuntReviewStore(session)
        view = review_service.get_hunt_hypothesis(
            identity,
            customer_id=customer_id,
            hypothesis_id=hypothesis_id,
            store=store,
        )
        lines = [
            f"Гипотеза `{view.id}`: статус {view.status}, ревизия `{view.revisionId}`.",
            f"Техника {view.techniqueId}, log source {view.logSourceType}.",
            f"Утверждение: {view.statement[:300]}",
        ]
        return _ToolOutcome(
            text=templates.object_status_response("HUNT_HYPOTHESIS", lines),
            result_summary={
                "hypothesisId": str(view.id),
                "status": view.status,
                "revisionId": str(view.revisionId),
            },
        )
    if kind == "HARNESS_RUN":
        run_id = cast(uuid.UUID, context.harnessRunId)
        timeline = run_service.timeline_for_run(
            session, identity, customer_id=customer_id, run_id=run_id
        )
        run = timeline.run
        lines = [
            f"Run `{run.id}`: статус {run.status}, стадия {run.currentStage}, "
            f"ревизия `{run.revisionId}`.",
        ]
        if timeline.gateResults:
            last_gate = timeline.gateResults[-1]
            lines.append(f"Последний гейт {last_gate.gate}: {last_gate.outcome}.")
        if run.status == "WAITING_HUMAN":
            lines.append(f"Ждёт человека: {run.currentStage} (REVIEWER).")
        proposed = [item for item in timeline.artifacts if item.status == "PROPOSED"]
        if proposed:
            labels = ", ".join(
                f"{item.artifactType} `{item.id}`" for item in proposed[:10]
            )
            lines.append(f"PROPOSED-артефакты: {labels}.")
        surfaceable = any(
            item.status == "PROPOSED"
            and (item.artifactType, item.stage)
            in {
                ("HUNT_PLAN", "S3"),
                ("HUNT_REPORT_DRAFT", "S7"),
                ("MEMORY_CANDIDATE", "S7"),
            }
            for item in timeline.artifacts
        )
        return _ToolOutcome(
            text=templates.object_status_response("HARNESS_RUN", lines),
            result_summary={
                "runId": str(run.id),
                "status": run.status,
                "stage": run.currentStage,
                "artifactCount": len(timeline.artifacts),
            },
            surface_run_id=run.id if surfaceable else None,
        )
    if kind == "REPORT":
        report_id = cast(uuid.UUID, context.reportId)
        latest = _report_latest(session, customer_id, report_id)
        if latest is None:
            raise CopilotContextNotFound()
        lines = [
            f"Отчёт «{latest['title']}»: rev {latest['revision_no']}, "
            f"ревизия `{latest['report_revision_id']}`, digest `{latest['content_digest']}`.",
        ]
        if context.reportRevisionId is not None:
            match_revision = _match_revision_row(
                session,
                customer_id,
                report_id,
                context.reportRevisionId,
            )
            if match_revision is not None:
                lines.append(
                    f"Relevance = {match_revision['outcome']} "
                    f"(правило {match_revision['rule_version']})."
                )
        return _ToolOutcome(
            text=templates.object_status_response("REPORT", lines),
            result_summary={
                "reportId": str(report_id),
                "revisionId": str(latest["report_revision_id"]),
                "revisionNo": int(latest["revision_no"]),
            },
        )
    if kind == "FIELD_ONBOARDING":
        thread_id = cast(uuid.UUID, context.onboardingThreadId)
        thread = (
            session.execute(
                text(
                    "SELECT id, title FROM onboarding.authorized_threads("
                    "CAST(:customer_ids AS uuid[])) WHERE id = CAST(:thread_id AS uuid)"
                ),
                {"customer_ids": [customer_id], "thread_id": thread_id},
            )
            .mappings()
            .first()
        )
        if thread is None:
            raise CopilotContextNotFound()
        uploads = (
            session.execute(
                text(
                    "SELECT id FROM onboarding.authorized_upload_meta("
                    "CAST(:customer_ids AS uuid[]), CAST(:thread_id AS uuid), "
                    "CAST(NULL AS uuid))"
                ),
                {"customer_ids": [customer_id], "thread_id": thread_id},
            )
            .mappings()
            .all()
        )
        suggestions = (
            session.execute(
                text(
                    "SELECT id, status FROM onboarding.authorized_suggestions("
                    "CAST(:customer_ids AS uuid[]), CAST(:thread_id AS uuid))"
                ),
                {"customer_ids": [customer_id], "thread_id": thread_id},
            )
            .mappings()
            .all()
        )
        lines = [f"Онбординг «{thread['title']}»: загружено логов — {len(uploads)}."]
        for suggestion in suggestions:
            lines.append(
                f"Предложение `{suggestion['id']}`: статус {suggestion['status']}."
            )
        if not suggestions:
            lines.append("Предложений пока нет.")
        return _ToolOutcome(
            text=templates.object_status_response("FIELD_ONBOARDING", lines),
            result_summary={
                "threadId": str(thread_id),
                "uploadCount": len(uploads),
                "suggestionCount": len(suggestions),
            },
        )
    return _ToolOutcome(
        text="Не хватает контекста: выберите отчёт, гипотезу, run или онбординг.",
        result_summary={"error": "needs_context"},
        error_code="needs_context",
    )


def _tool_recommend_fields(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
    technique_id: str | None,
) -> _ToolOutcome:
    artifacts: list[dict[str, Any]] = []
    if context.kind == "HARNESS_RUN" and context.harnessRunId is not None:
        artifacts = run_service.fetch_artifacts(
            session, customer_id, context.harnessRunId
        )
    technique = technique_id or _technique_from_context(
        session, customer_id, context, artifacts
    )
    if technique is None:
        return _ToolOutcome(
            text=templates.needs_context_response(
                "нужна техника (например, T1059.001) или откройте отчёт/run"
            ),
            result_summary={"error": "needs_context"},
            error_code="needs_context",
        )
    inventory = approval_service.approved_revision(session, customer_id, "inventory")
    rows: list[dict[str, Any]] = []
    inventory_id: object = "—"
    if inventory is not None:
        inventory_id = inventory.id
        for entry in inventory_service.list_field_catalog(session, inventory.id):
            rows.append(
                {
                    "name": entry.name,
                    "type": _field_type(entry.name),
                    "logSourceType": entry.source,
                    "status": entry.status_code,
                    "pii": hunt_log_onboarding._is_hunt_pii(entry.name),
                }
            )
    text_out = templates.recommend_fields_response(
        technique_id=technique,
        inventory_revision_id=inventory_id,
        fields=rows,
    )
    return _ToolOutcome(
        text=text_out,
        result_summary={
            "techniqueId": technique,
            "inventoryRevisionId": str(inventory.id) if inventory is not None else None,
            "fieldCount": len(rows),
        },
    )


def _artifact_sort_key(row: Mapping[str, Any]) -> tuple[str, str]:
    return (str(row.get("created_at") or ""), str(row.get("id") or ""))


def _hunt_hypothesis_suggestion(
    session: Session,
    customer_id: uuid.UUID,
    run: RunView,
    context: c.CopilotContextRef,
    artifacts: Sequence[Mapping[str, Any]],
) -> _PendingSuggestion | None:
    card_artifacts = [
        item
        for item in artifacts
        if str(item.get("artifact_type")) == "HUNT_HYPOTHESIS_CARD_VIEW"
        and str(item.get("status")) == "PROPOSED"
    ]
    if not card_artifacts:
        return None
    chosen = max(card_artifacts, key=_artifact_sort_key)
    body = _json_object(chosen.get("body"))
    card = _json_object(body.get("card"))
    hypothesis_id_raw = card.get("id")
    if not isinstance(hypothesis_id_raw, str):
        return None
    try:
        hypothesis_id = uuid.UUID(hypothesis_id_raw)
    except ValueError:
        return None
    admiralty = _json_object(card.get("admiralty"))
    reliability = admiralty.get("sourceReliability")
    credibility_raw = admiralty.get("informationCredibility")
    if reliability not in {"A", "B", "C", "D", "E", "F"}:
        return None
    try:
        credibility = int(str(credibility_raw))
    except (TypeError, ValueError):
        return None
    if credibility < 1 or credibility > 6:
        return None
    aql_draft: c.CopilotAqlDraftPreview | None = None
    raw_aql = card.get("aqlDraft")
    if isinstance(raw_aql, Mapping):
        query = raw_aql.get("query")
        static_check = raw_aql.get("staticCheck")
        if (
            isinstance(query, str)
            and 1 <= len(query) <= 4000
            and static_check in {"PASS", "FAIL"}
        ):
            aql_draft = c.CopilotAqlDraftPreview(
                query=query,
                staticCheck=cast(Any, static_check),
            )
    preview = c.CopilotHuntHypothesisPreview(
        techniqueId=str(card.get("techniqueId")),
        logSourceType=str(card.get("logSourceType"))[:200],
        statement=str(card.get("statement"))[:2000],
        admiralty=c.CopilotAdmiraltyPreview(
            reliability=cast(Any, reliability), credibility=credibility
        ),
        aqlDraft=aql_draft,
    )
    revision_id: uuid.UUID | None = None
    revision_row = (
        session.execute(
            text(
                "SELECT revision_id FROM hunting.authorized_hunt_hypothesis("
                "CAST(:hypothesis_id AS uuid), CAST(:customer_ids AS uuid[]))"
            ),
            {"hypothesis_id": hypothesis_id, "customer_ids": [customer_id]},
        )
        .mappings()
        .first()
    )
    if revision_row is not None:
        revision_id = cast(uuid.UUID, revision_row["revision_id"])
    hypothesis_ref_id: uuid.UUID | None = (
        hypothesis_id if revision_row is not None else None
    )
    card_digest = card.get("contentDigest")
    if not isinstance(card_digest, str) or len(card_digest) != 64:
        card_digest = None
    target_ref = c.CopilotHuntHypothesisTargetRef(
        reportId=cast(uuid.UUID, context.reportId),
        reportRevisionId=cast(uuid.UUID, context.reportRevisionId),
        reportDigest=cast(str, context.reportDigest),
        runId=run.id,
        hypothesisId=hypothesis_ref_id,
        hypothesisRevisionId=revision_id,
        queue="H1",
    )
    suggestion_body = c.CopilotHuntHypothesisBody(
        schemaVersion=1,
        runId=run.id,
        queue="H1",
        hypothesisId=hypothesis_ref_id,
        hypothesisRevisionId=revision_id,
        cardDigest=card_digest if card_digest is not None else None,
        preview=preview,
    )
    return _PendingSuggestion(
        target_kind="HUNT_HYPOTHESIS",
        target_ref=target_ref.model_dump(mode="json"),
        body=suggestion_body.model_dump(mode="json"),
        target_run_id=run.id,
        target_hypothesis_id=hypothesis_ref_id,
    )


def _tool_generate_hypothesis(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
) -> _ToolOutcome:
    if context.kind != "REPORT" or context.reportId is None:
        return _ToolOutcome(
            text=templates.needs_context_response(
                "нужен отчёт (REPORT) с пином ревизии — откройте отчёт и нажмите «Спросить Copilot»"
            ),
            result_summary={"error": "needs_context"},
            error_code="needs_context",
        )
    trigger_ref = TriggerRef(
        reportId=context.reportId,
        reportRevisionId=context.reportRevisionId,
        reportDigest=context.reportDigest,
    )
    created = run_service.create_run(
        session,
        identity,
        customer_id=customer_id,
        request=RunCreateRequest(
            triggerKind="REPORT_REVISION", triggerRef=trigger_ref
        ),
    )
    run = created.run
    suggestions: tuple[_PendingSuggestion, ...] = ()
    if run.status == "WAITING_HUMAN" and run.currentStage == "H1":
        artifacts = run_service.fetch_artifacts(session, customer_id, run.id)
        try:
            pending = _hunt_hypothesis_suggestion(
                session, customer_id, run, context, artifacts
            )
        except (PydanticValidationError, ValueError):
            pending = None
        if pending is not None:
            suggestions = (pending,)
    if run.status == "WAITING_HUMAN" and run.currentStage == "H1":
        text_out = templates.generate_hypothesis_response(
            run_id=run.id,
            status=run.status,
            stage=run.currentStage,
            idempotency_key=run.idempotencyKey,
            hypothesis_label="H-1",
        )
    else:
        verb = "Запущен" if created.created else "Уже существует"
        text_out = (
            f"{verb} run `{run.id}` (`REPORT_REVISION`, "
            f"idempotency key `{run.idempotencyKey}`). "
            f"Статус: {run.status} · {run.currentStage}. "
            "Карточка HUNT_HYPOTHESIS появится, когда run дойдёт до H1."
        )
    return _ToolOutcome(
        text=text_out,
        result_summary={
            "runId": str(run.id),
            "status": run.status,
            "stage": run.currentStage,
            "created": created.created,
        },
        suggestions=suggestions,
    )


def _tool_simplify_aql(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
) -> _ToolOutcome:
    if context.kind != "HARNESS_RUN" or context.harnessRunId is None:
        return _ToolOutcome(
            text=templates.needs_context_response(
                "нужен run (HARNESS_RUN) с черновиком AQL"
            ),
            result_summary={"error": "needs_context"},
            error_code="needs_context",
        )
    run_id = context.harnessRunId
    if run_service.fetch_run_row(session, customer_id, run_id) is None:
        raise CopilotContextNotFound()
    artifacts = run_service.fetch_artifacts(session, customer_id, run_id)
    query_artifacts = [
        item
        for item in artifacts
        if str(item.get("artifact_type")) == "QUERY_DRAFT"
        and str(item.get("stage")) == "S4"
        and str(item.get("status")) == "PROPOSED"
    ]
    if not query_artifacts:
        return _ToolOutcome(
            text="В run нет PROPOSED QueryDraft (S4), нечего перепроверять.",
            result_summary={"error": "draft_missing"},
            error_code="draft_missing",
        )
    source = max(query_artifacts, key=_artifact_sort_key)
    try:
        batch = QueryDraftBatch.model_validate(_json_object(source.get("body")))
    except PydanticValidationError:
        return _ToolOutcome(
            text="Черновик AQL в run повреждён и не может быть проверен.",
            result_summary={"error": "draft_invalid"},
            error_code="draft_invalid",
        )
    if not batch.drafts:
        return _ToolOutcome(
            text="В run нет черновика AQL.",
            result_summary={"error": "draft_missing"},
            error_code="draft_missing",
        )
    draft = batch.drafts[0]
    inventory = approval_service.approved_revision(session, customer_id, "inventory")
    if inventory is None or inventory.id != draft.inventoryRevisionId:
        return _ToolOutcome(
            text="Пиненная approved-инвентаризация run недоступна; AQL не проверен.",
            result_summary={"error": "inventory_not_approved"},
            error_code="inventory_not_approved",
        )
    field_schema = inventory_field_schema(
        inventory.content,
        customer_id=customer_id,
        inventory_revision_id=inventory.id,
        inventory_digest=inventory.content_digest,
    )
    if field_schema is None:
        return _ToolOutcome(
            text="В approved-инвентаре нет полей для проверки AQL.",
            result_summary={"error": "inventory_schema_empty"},
            error_code="inventory_schema_empty",
        )
    try:
        query = _screen_query_text(draft.query.strip())
    except (CopilotSecretRejected, CopilotUnsafeContent, CopilotMessageTooLong):
        return _ToolOutcome(
            text=(
                "Черновик AQL содержит секрет или недопустимый контент; "
                "предложение не создано, исполнения нет."
            ),
            result_summary={
                "staticCheck": "REJECTED",
                "inventoryRevisionId": str(inventory.id),
            },
            error_code="content_rejected",
        )
    check = aql_static_check.static_check_aql(query, field_schema.closed)
    if check.status != "PASS":
        return _ToolOutcome(
            text=_simplify_checked_text(
                static_check="FAIL",
                inventory_revision_id=inventory.id,
                errors=check.errors,
            ),
            result_summary={
                "staticCheck": "FAIL",
                "inventoryRevisionId": str(inventory.id),
                "errorCount": len(check.errors),
            },
        )
    hypothesis_refs = [
        item
        for item in artifacts
        if str(item.get("artifact_type"))
        in {"HUNT_HYPOTHESIS_CARD_VIEW", "HYPOTHESIS_PROPOSAL"}
    ]
    if not hypothesis_refs:
        return _ToolOutcome(
            text="В run нет артефакта-гипотезы для QUERY_DRAFT.",
            result_summary={"error": "hypothesis_ref_missing"},
            error_code="hypothesis_ref_missing",
        )
    hypothesis_artifact = max(hypothesis_refs, key=_artifact_sort_key)
    hypothesis_ref = c.CopilotArtifactRef(
        artifactId=cast(uuid.UUID, hypothesis_artifact["id"]),
        digest=str(hypothesis_artifact["digest"]),
    )
    query_hash = query_digest(query)
    mapping = tuple(
        c.CopilotQueryDraftMapping(field=row.qradarField[:200], source="DETERMINISTIC")
        for row in draft.mapping
        if row.source == "DETERMINISTIC"
    )[:200]
    static_check_digest = canonical_digest(
        {
            "query": query,
            "status": "PASS",
            "inventoryRevisionId": str(inventory.id),
        }
    )
    draft_id = (draft.storyId or "draft-1")[:64]
    target_ref = c.CopilotQueryDraftTargetRef(
        runId=run_id,
        sourceArtifactId=cast(uuid.UUID, source["id"]),
        sourceArtifactDigest=str(source["digest"]),
        inventoryRevisionId=inventory.id,
        inventoryDigest=inventory.content_digest,
    )
    suggestion_body = c.CopilotQueryDraftBody(
        schemaVersion=1,
        runId=run_id,
        parentArtifactId=cast(uuid.UUID, source["id"]),
        planRef=c.CopilotArtifactRef(
            artifactId=batch.planRef.artifactId,
            digest=batch.planRef.digest,
        ),
        draft=c.CopilotQueryDraftPayload(
            draftId=draft_id,
            hypothesisRef=hypothesis_ref,
            query=query,
            queryHash=query_hash,
            mapping=mapping,
            staticCheck="PASS",
            staticCheckDigest=static_check_digest,
        ),
        reworkRound=batch.reworkRound,
    )
    return _ToolOutcome(
        text=_simplify_checked_text(
            static_check="PASS",
            inventory_revision_id=inventory.id,
        ),
        result_summary={
            "staticCheck": "PASS",
            "queryHash": query_hash,
            "inventoryRevisionId": str(inventory.id),
        },
        suggestions=(
            _PendingSuggestion(
                target_kind="QUERY_DRAFT",
                target_ref=target_ref.model_dump(mode="json"),
                body=suggestion_body.model_dump(mode="json"),
                target_run_id=run_id,
                target_artifact_id=cast(uuid.UUID, source["id"]),
            ),
        ),
    )


def _surface_candidates(
    artifacts: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    allowed = {
        ("HUNT_PLAN", "S3"),
        ("HUNT_REPORT_DRAFT", "S7"),
        ("MEMORY_CANDIDATE", "S7"),
    }
    return [
        item
        for item in artifacts
        if str(item.get("status")) == "PROPOSED"
        and (str(item.get("artifact_type")), str(item.get("stage"))) in allowed
    ]


def _report_pins_for_artifact(
    artifact: Mapping[str, Any], run_row: Mapping[str, Any]
) -> tuple[uuid.UUID | None, uuid.UUID | None, str | None]:
    trigger = _json_object(run_row.get("trigger_ref"))
    report_id = artifact.get("report_id") or trigger.get("reportId")
    report_revision_id = artifact.get("report_revision_id") or trigger.get(
        "reportRevisionId"
    )
    report_digest = artifact.get("report_digest") or trigger.get("reportDigest")
    parsed_report: uuid.UUID | None = None
    parsed_revision: uuid.UUID | None = None
    if isinstance(report_id, uuid.UUID):
        parsed_report = report_id
    elif isinstance(report_id, str):
        try:
            parsed_report = uuid.UUID(report_id)
        except ValueError:
            parsed_report = None
    if isinstance(report_revision_id, uuid.UUID):
        parsed_revision = report_revision_id
    elif isinstance(report_revision_id, str):
        try:
            parsed_revision = uuid.UUID(report_revision_id)
        except ValueError:
            parsed_revision = None
    return (
        parsed_report,
        parsed_revision,
        str(report_digest) if report_digest is not None else None,
    )


def _tool_surface_run_artifact(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
) -> _ToolOutcome:
    if context.kind != "HARNESS_RUN" or context.harnessRunId is None:
        return _ToolOutcome(
            text=templates.needs_context_response(
                "нужен run (HARNESS_RUN) с PROPOSED-артефактом"
            ),
            result_summary={"error": "needs_context"},
            error_code="needs_context",
        )
    run_id = context.harnessRunId
    run_row = run_service.fetch_run_row(session, customer_id, run_id)
    if run_row is None:
        raise CopilotContextNotFound()
    artifacts = run_service.fetch_artifacts(session, customer_id, run_id)
    candidates = _surface_candidates(artifacts)
    pending: list[_PendingSuggestion] = []
    for artifact in sorted(candidates, key=_artifact_sort_key):
        artifact_id = cast(uuid.UUID, artifact["id"])
        artifact_digest = str(artifact["digest"])
        artifact_type = str(artifact["artifact_type"])
        try:
            if artifact_type == "HUNT_PLAN":
                plan = HuntPlan.model_validate(_json_object(artifact.get("body")))
                hypothesis_ref = c.CopilotArtifactRef(
                    artifactId=plan.hypothesisRef.artifactId,
                    digest=plan.hypothesisRef.digest,
                )
                plan_target = c.CopilotHuntPlanTargetRef(
                    runId=run_id,
                    artifactId=artifact_id,
                    artifactDigest=artifact_digest,
                    hypothesisRef=hypothesis_ref,
                )
                requirements = tuple(
                    c.CopilotHuntPlanRequirement(
                        code=item.dataComponent[:64],
                        statement=f"{item.dataComponent}: {item.source}"[:2000],
                        status=("available" if item.available else "missing")[:200],
                    )
                    for item in plan.requirements
                )
                gaps = tuple(gap[:300] for gap in plan.telemetryGaps)
                plan_body = c.CopilotHuntPlanBody(
                    schemaVersion=1,
                    runId=run_id,
                    parentArtifactId=hypothesis_ref.artifactId,
                    parentArtifactDigest=hypothesis_ref.digest,
                    plan=c.CopilotHuntPlanPayload(
                        feasibility=plan.feasibility,
                        window=c.CopilotHuntPlanWindow(
                            start=plan.window.start,
                            end=plan.window.end,
                            retentionBound=plan.window.retentionBound,
                        ),
                        requirements=requirements,
                        telemetryGaps=gaps,
                    ),
                )
                pending.append(
                    _PendingSuggestion(
                        target_kind="HUNT_PLAN",
                        target_ref=plan_target.model_dump(mode="json"),
                        body=plan_body.model_dump(mode="json"),
                        target_run_id=run_id,
                        target_artifact_id=artifact_id,
                    )
                )
            elif artifact_type == "HUNT_REPORT_DRAFT":
                draft = HuntReportDraft.model_validate(_json_object(artifact.get("body")))
                report_id, report_revision_id, report_digest = _report_pins_for_artifact(
                    artifact, run_row
                )
                if report_id is None or report_revision_id is None or report_digest is None:
                    continue
                report_target = c.CopilotReportDraftTargetRef(
                    runId=run_id,
                    artifactId=artifact_id,
                    artifactDigest=artifact_digest,
                    reportId=report_id,
                    reportRevisionId=report_revision_id,
                    queue="H3",
                )
                counts = draft.coverage.dispositionCounts
                report_body = c.CopilotReportDraftBody(
                    schemaVersion=1,
                    runId=run_id,
                    title=draft.title[:300],
                    verdict=draft.verdict,
                    coverage=c.CopilotReportCoverage(
                        windowStart=draft.coverage.windowStart,
                        windowEnd=draft.coverage.windowEnd,
                        coverageConfirmed=draft.coverage.coverageConfirmed,
                        plannedWindowCovered=draft.coverage.plannedWindowCovered,
                        allStoriesExecuted=draft.coverage.allStoriesExecuted,
                        dispositionCounts=c.CopilotDispositionCounts(
                            TP=counts.TP,
                            FP=counts.FP,
                            BENIGN=counts.BENIGN,
                            UNDETERMINED=counts.UNDETERMINED,
                        ),
                        hits=draft.coverage.hits,
                        queriesRun=tuple(draft.coverage.queriesRun),
                        reasonCodes=tuple(draft.coverage.reasonCodes),
                    ),
                    sectionCount=len(draft.sections),
                    disclaimer="DRAFT · 0 доставок",
                )
                pending.append(
                    _PendingSuggestion(
                        target_kind="REPORT_DRAFT",
                        target_ref=report_target.model_dump(mode="json"),
                        body=report_body.model_dump(mode="json"),
                        target_run_id=run_id,
                        target_artifact_id=artifact_id,
                        target_report_id=report_id,
                        target_report_revision_id=report_revision_id,
                        target_report_digest=report_digest,
                    )
                )
            elif artifact_type == "MEMORY_CANDIDATE":
                batch = MemoryCandidateBatch.model_validate(
                    _json_object(artifact.get("body"))
                )
                report_id, report_revision_id, report_digest = _report_pins_for_artifact(
                    artifact, run_row
                )
                if report_id is None or report_revision_id is None or report_digest is None:
                    continue
                for index, candidate in enumerate(batch.candidates):
                    candidate_kind = candidate.entityType
                    statement = candidate.statement[:2000]
                    memory_target = c.CopilotMemoryCandidateTargetRef(
                        runId=run_id,
                        artifactId=artifact_id,
                        artifactDigest=artifact_digest,
                        reportId=report_id,
                        reportRevisionId=report_revision_id,
                        candidateIndex=index,
                        queue="H3",
                    )
                    memory_body = c.CopilotMemoryCandidateBody(
                        schemaVersion=1,
                        runId=run_id,
                        candidateIndex=index,
                        candidateKind=candidate_kind,
                        statement=statement,
                        statementDigest=canonical_digest({"statement": statement}),
                        retentionDays=1826,
                    )
                    pending.append(
                        _PendingSuggestion(
                            target_kind="MEMORY_CANDIDATE",
                            target_ref=memory_target.model_dump(mode="json"),
                            body=memory_body.model_dump(mode="json"),
                            target_run_id=run_id,
                            target_artifact_id=artifact_id,
                            target_report_id=report_id,
                            target_report_revision_id=report_revision_id,
                            target_report_digest=report_digest,
                        )
                    )
        except (PydanticValidationError, ValueError):
            continue
    if pending:
        text_out = (
            f"Поднято существующих PROPOSED-артефактов run `{run_id}`: "
            f"{len(pending)} — карточки-предложения ниже."
        )
    else:
        text_out = f"В run `{run_id}` нет PROPOSED-артефактов для карточки-предложения."
    return _ToolOutcome(
        text=text_out,
        result_summary={
            "runId": str(run_id),
            "candidateCount": len(candidates),
            "suggestionCount": len(pending),
        },
        suggestions=tuple(pending),
    )


def _tool_draft_field_mapping(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
) -> _ToolOutcome:
    if context.kind != "FIELD_ONBOARDING" or context.onboardingThreadId is None:
        return _ToolOutcome(
            text=templates.needs_context_response(
                "нужен объект онбординга полей (FIELD_ONBOARDING) с подтверждённым upload"
            ),
            result_summary={"error": "needs_context"},
            error_code="needs_context",
        )
    thread_id = context.onboardingThreadId
    upload = (
        session.execute(
            text(
                "SELECT id, digest FROM onboarding.authorized_upload_meta("
                "CAST(:customer_ids AS uuid[]), CAST(:thread_id AS uuid), "
                "CAST(NULL AS uuid)) ORDER BY created_at DESC, id DESC LIMIT 1"
            ),
            {"customer_ids": [customer_id], "thread_id": thread_id},
        )
        .mappings()
        .first()
    )
    if upload is None:
        return _ToolOutcome(
            text="В онбординге ещё нет загруженного файла.",
            result_summary={"error": "upload_not_found"},
            error_code="upload_not_found",
        )
    upload_id = cast(uuid.UUID, upload["id"])
    log_source_type = "onboarding_upload"
    fields: list[dict[str, Any]] = []
    try:
        structure = hunt_log_onboarding.get_hunt_structure(
            session, identity, customer_id=customer_id, upload_id=upload_id
        )
    except NotFoundError:
        structure = None
    if structure is not None:
        if not structure.redactionConfirmed:
            return _ToolOutcome(
                text="Редакция загруженного лога ещё не подтверждена REVIEWER.",
                result_summary={"error": "redaction_not_confirmed"},
                error_code="redaction_not_confirmed",
            )
        log_source_type = structure.logSourceType
        fields = [
            {
                "name": item.name[:200],
                "type": item.type[:64],
                "pii": bool(item.pii),
                "example": "***",
            }
            for item in structure.fields[:500]
        ]
    else:
        upload_row = field_onboarding._upload_row(
            session, identity.customer_ids, upload_id
        )
        if upload_row is None:
            return _ToolOutcome(
                text="Загруженный файл онбординга не найден.",
                result_summary={"error": "upload_not_found"},
                error_code="upload_not_found",
            )
        try:
            raw = upload_row.payload.decode("utf-8")
        except UnicodeDecodeError:
            return _ToolOutcome(
                text="Загруженный файл не является UTF-8 текстом.",
                result_summary={"error": "encoding"},
                error_code="encoding",
            )
        source_category, product = field_onboarding._source_from_filename(
            upload_row.filename
        )
        try:
            redacted = field_onboarding.redact_text(
                raw, mask_ips=True, mask_usernames=True
            )
            parsed = parse_log(redacted)
            if parsed.format == "unknown":
                raise ValueError("unsupported_format")
            proposal = field_onboarding.build_suggestion(
                parsed,
                source_category=source_category,
                product=product,
                mask_ips=True,
                mask_usernames=True,
            )
        except Exception:
            return _ToolOutcome(
                text="Не удалось разобрать структуру загруженного лога.",
                result_summary={"error": "parse_failed"},
                error_code="parse_failed",
            )
        log_source_type = (
            proposal.product or proposal.sourceCategory or "onboarding_upload"
        )[:200]
        fields = [
            {
                "name": item.name[:200],
                "type": item.type[:64],
                "pii": bool(item.pii),
                "example": "***",
            }
            for item in proposal.fields[:500]
        ]
    inventory = approval_service.approved_revision(session, customer_id, "inventory")
    if inventory is None:
        return _ToolOutcome(
            text="У клиента нет approved-инвентаря для маппинга полей.",
            result_summary={"error": "inventory_not_approved"},
            error_code="inventory_not_approved",
        )
    items = tuple(
        c.CopilotFieldMappingItem(
            name=str(item["name"]),
            type=str(item["type"]),
            pii=bool(item["pii"]),
            example="***",
        )
        for item in fields
    )
    preview_digest = canonical_digest(
        {
            "uploadId": str(upload_id),
            "logSourceType": log_source_type,
            "inventoryRevisionId": str(inventory.id),
            "fields": [item.model_dump(mode="json") for item in items],
        }
    )
    target_ref = c.CopilotFieldMappingTargetRef(
        uploadId=upload_id,
        logSourceType=log_source_type,
        inventoryRevisionId=inventory.id,
        inventoryDigest=inventory.content_digest,
        onboardingThreadId=thread_id,
    )
    suggestion_body = c.CopilotFieldMappingBody(
        schemaVersion=1,
        uploadId=upload_id,
        inventoryRevisionId=inventory.id,
        logSourceType=log_source_type,
        fields=items,
        previewDigest=preview_digest,
    )
    pii_count = sum(1 for item in items if item.pii)
    text_out = templates.draft_field_mapping_response(
        upload_id=upload_id,
        log_source_type=log_source_type,
        field_count=len(items),
        pii_count=pii_count,
    )
    return _ToolOutcome(
        text=text_out,
        result_summary={
            "uploadId": str(upload_id),
            "inventoryRevisionId": str(inventory.id),
            "fieldCount": len(items),
            "piiCount": pii_count,
        },
        suggestions=(
            _PendingSuggestion(
                target_kind="FIELD_MAPPING",
                target_ref=target_ref.model_dump(mode="json"),
                body=suggestion_body.model_dump(mode="json"),
                target_inventory_revision_id=inventory.id,
                target_onboarding_thread_id=thread_id,
            ),
        ),
    )


def _note_target(
    context: c.CopilotContextRef,
    session_id: uuid.UUID,
) -> tuple[uuid.UUID, str | None]:
    if context.kind == "CLIENT":
        return session_id, None
    if context.kind == "REPORT":
        return cast(uuid.UUID, context.reportId), context.reportDigest
    if context.kind == "HUNT_HYPOTHESIS":
        return cast(uuid.UUID, context.huntHypothesisId), None
    if context.kind == "HARNESS_RUN":
        return cast(uuid.UUID, context.harnessRunId), None
    return cast(uuid.UUID, context.onboardingThreadId), None


def _tool_draft_note(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    context: c.CopilotContextRef,
    masked_content: str,
) -> _ToolOutcome:
    target_id, target_digest = _note_target(context, session_id)
    text_note = masked_content.strip()[:2000]
    if not text_note:
        text_note = masked_content[:2000] or "заметка"
    target_ref = c.CopilotNoteTargetRef(
        targetKind=context.kind,
        targetId=target_id,
        targetDigest=target_digest,
    )
    suggestion_body = c.CopilotNoteBody(
        schemaVersion=1,
        targetKind=context.kind,
        targetId=target_id,
        text=text_note,
    )
    return _ToolOutcome(
        text=templates.draft_note_response(
            target_kind=context.kind, target_id=target_id
        ),
        result_summary={
            "targetKind": context.kind,
            "targetId": str(target_id),
            "textDigest": hashlib.sha256(text_note.encode("utf-8")).hexdigest(),
        },
        suggestions=(
            _PendingSuggestion(
                target_kind="NOTE",
                target_ref=target_ref.model_dump(mode="json"),
                body=suggestion_body.model_dump(mode="json"),
            ),
        ),
    )


def _run_tool(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    agent: c.CopilotAgentOut,
    context: c.CopilotContextRef,
    intent: str,
    tool: str,
    *,
    technique_id: str | None,
    masked_content: str,
) -> _ToolOutcome:
    if tool == "explain_relevance":
        return _tool_explain_relevance(session, identity, customer_id, context)
    if tool == "object_status":
        return _tool_object_status(session, identity, customer_id, context)
    if tool == "recommend_fields":
        return _tool_recommend_fields(
            session, identity, customer_id, context, technique_id
        )
    if tool == "generate_hypothesis":
        return _tool_generate_hypothesis(session, identity, customer_id, context)
    if tool == "simplify_aql":
        return _tool_simplify_aql(session, identity, customer_id, context)
    if tool == "surface_run_artifact":
        return _tool_surface_run_artifact(session, identity, customer_id, context)
    if tool == "draft_field_mapping":
        return _tool_draft_field_mapping(session, identity, customer_id, context)
    if tool == "draft_note":
        return _tool_draft_note(
            session,
            identity,
            customer_id,
            session_id,
            context,
            masked_content,
        )
    return _ToolOutcome(
        text=f"Инструмент `{tool}` недоступен.",
        result_summary={"error": "unknown_tool"},
        error_code="unknown_tool",
    )


def _append_message(
    session: Session,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    role: str,
    author_kind: str,
    author_user_id: uuid.UUID | None,
    agent_key: str | None,
    agent_definition_id: uuid.UUID | None,
    agent_definition_version: int | None,
    content: str,
    context_ref: Mapping[str, Any],
    tool_calls: Sequence[Mapping[str, Any]],
    client_message_id: uuid.UUID | None,
) -> dict[str, Any]:
    row = (
        session.execute(
            text(
                "SELECT * FROM copilot.append_message("
                ":customer_id, :session_id, :role, :author_kind, "
                "CAST(:author_user_id AS uuid), CAST(:agent_key AS text), "
                "CAST(:agent_definition_id AS uuid), "
                "CAST(:agent_definition_version AS integer), :content, "
                "CAST(:context_ref AS jsonb), CAST(:tool_calls AS jsonb), "
                "CAST(:client_message_id AS uuid))"
            ),
            {
                "customer_id": customer_id,
                "session_id": session_id,
                "role": role,
                "author_kind": author_kind,
                "author_user_id": author_user_id,
                "agent_key": agent_key,
                "agent_definition_id": agent_definition_id,
                "agent_definition_version": agent_definition_version,
                "content": content,
                "context_ref": json.dumps(dict(context_ref)),
                "tool_calls": json.dumps([dict(item) for item in tool_calls]),
                "client_message_id": client_message_id,
            },
        )
        .mappings()
        .one()
    )
    return dict(row)


def _create_suggestion(
    session: Session,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    agent_key: str,
    pending: _PendingSuggestion,
) -> dict[str, Any]:
    target_ref = c.validate_target_ref(pending.target_kind, pending.target_ref)
    body = c.validate_body(pending.target_kind, pending.body)
    target_ref_json = target_ref.model_dump(mode="json")
    body_json = body.model_dump(mode="json")
    digest = c.suggestion_content_digest(
        pending.target_kind, target_ref_json, body_json
    )
    row = (
        session.execute(
            text(
                "SELECT * FROM copilot.create_suggestion("
                ":customer_id, :session_id, :message_id, :target_kind, "
                "CAST(:target_run_id AS uuid), CAST(:target_hypothesis_id AS uuid), "
                "CAST(:target_artifact_id AS uuid), CAST(:target_report_id AS uuid), "
                "CAST(:target_report_revision_id AS uuid), "
                "CAST(:target_report_digest AS text), "
                "CAST(:target_inventory_revision_id AS uuid), "
                "CAST(:target_onboarding_thread_id AS uuid), "
                "CAST(:target_ref AS jsonb), CAST(:body AS jsonb), "
                ":content_digest, :agent_key)"
            ),
            {
                "customer_id": customer_id,
                "session_id": session_id,
                "message_id": message_id,
                "target_kind": pending.target_kind,
                "target_run_id": pending.target_run_id,
                "target_hypothesis_id": pending.target_hypothesis_id,
                "target_artifact_id": pending.target_artifact_id,
                "target_report_id": pending.target_report_id,
                "target_report_revision_id": pending.target_report_revision_id,
                "target_report_digest": pending.target_report_digest,
                "target_inventory_revision_id": pending.target_inventory_revision_id,
                "target_onboarding_thread_id": pending.target_onboarding_thread_id,
                "target_ref": json.dumps(target_ref_json),
                "body": json.dumps(body_json),
                "content_digest": digest,
                "agent_key": agent_key,
            },
        )
        .mappings()
        .one()
    )
    return dict(row)


def _audit_message(
    session: Session,
    identity: Identity,
    customer_id: uuid.UUID,
    *,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    seq: int,
    role: str,
    intent: str,
    outcome: str,
) -> None:
    record_audit(
        session,
        actor_id=identity.user_id,
        action="COPILOT_MESSAGE_APPENDED",
        object_type="copilot_message",
        object_id=message_id,
        customer_id=customer_id,
        payload={
            "sessionId": str(session_id),
            "messageId": str(message_id),
            "seq": seq,
            "role": role,
            "intent": intent,
            "outcome": outcome,
        },
    )


def _preflight_hint(
    session: Session,
    customer_id: uuid.UUID,
    context: c.CopilotContextRef,
    tools: Sequence[str],
    technique_id: str | None,
) -> str | None:
    for tool in tools:
        if tool == "explain_relevance" and context.kind == "HARNESS_RUN":
            if context.harnessRunId is None:
                return "нужен run (HARNESS_RUN) с пином отчёта"
            run_row = run_service.fetch_run_row(
                session, customer_id, context.harnessRunId
            )
            trigger = _json_object((run_row or {}).get("trigger_ref"))
            if not isinstance(trigger.get("reportId"), str) or not isinstance(
                trigger.get("reportRevisionId"), str
            ):
                return "у run нет пина отчёта — откройте отчёт и нажмите «Спросить Copilot»"
        if tool == "recommend_fields" and technique_id is None:
            artifacts: list[dict[str, Any]] = []
            if context.kind == "HARNESS_RUN" and context.harnessRunId is not None:
                artifacts = run_service.fetch_artifacts(
                    session, customer_id, context.harnessRunId
                )
            if _technique_from_context(session, customer_id, context, artifacts) is None:
                return "нужна техника (например, T1059.001) или откройте отчёт/run"
        if tool == "simplify_aql":
            if context.kind != "HARNESS_RUN" or context.harnessRunId is None:
                return "нужен run (HARNESS_RUN) с черновиком AQL"
            artifacts = run_service.fetch_artifacts(
                session, customer_id, context.harnessRunId
            )
            if not any(
                str(item.get("artifact_type")) == "QUERY_DRAFT"
                and str(item.get("stage")) == "S4"
                for item in artifacts
            ):
                return "нужен run (HARNESS_RUN) с черновиком AQL"
        if tool == "draft_field_mapping":
            if context.kind != "FIELD_ONBOARDING":
                return (
                    "нужен объект онбординга полей (FIELD_ONBOARDING) "
                    "с подтверждённым upload"
                )
            if context.onboardingThreadId is None:
                return "нужен объект онбординга полей с подтверждённым upload"
            upload = session.execute(
                text(
                    "SELECT 1 FROM onboarding.authorized_upload_meta("
                    "CAST(:customer_ids AS uuid[]), CAST(:thread_id AS uuid), "
                    "CAST(NULL AS uuid)) LIMIT 1"
                ),
                {
                    "customer_ids": [customer_id],
                    "thread_id": context.onboardingThreadId,
                },
            ).scalar_one_or_none()
            if upload is None:
                return "в онбординге ещё нет загруженного файла"
    return None


def post_message(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    session_id: uuid.UUID,
    body: c.CopilotMessageIn,
) -> PostMessageOut:
    _scope(session, identity, customer_id)
    session_row = _session_row(session, identity, customer_id, session_id)
    if str(session_row["status"]) != "OPEN":
        raise CopilotSessionArchived()
    if body.clientMessageId is not None:
        _lock_message_client_id(session, session_id, body.clientMessageId)
        session_row = _session_row(session, identity, customer_id, session_id)
        if str(session_row["status"]) != "OPEN":
            raise CopilotSessionArchived()
        existing = _existing_turn(
            session,
            identity,
            customer_id,
            session_id,
            body.clientMessageId,
        )
        if existing is not None:
            return existing
    if len(body.content) > c.MAX_USER_CONTENT:
        raise CopilotMessageTooLong()
    agent = _agent_for(session, identity, customer_id, body.agentKey)
    context = _context_from_session_row(session_row)
    if body.context is not None:
        _validate_context(session, customer_id, body.context)
        context = body.context
        columns = _context_columns(context)
        try:
            updated = (
                session.execute(
                    text(
                        "SELECT * FROM copilot.update_session("
                        ":customer_id, :session_id, NULL, :kind, CAST(:report_id AS uuid), "
                        "CAST(:report_revision_id AS uuid), CAST(:report_digest AS text), "
                        "CAST(:hypothesis_id AS uuid), CAST(:harness_run_id AS uuid), "
                        "CAST(:thread_id AS uuid), CAST(:context_digest AS text), false)"
                    ),
                    {
                        "customer_id": customer_id,
                        "session_id": session_id,
                        **columns,
                    },
                )
                .mappings()
                .first()
            )
        except DBAPIError as exc:
            if _is_session_archived_db_error(exc):
                raise CopilotSessionArchived() from exc
            raise
        if updated is None:
            raise CopilotSessionNotFound()
        record_audit(
            session,
            actor_id=identity.user_id,
            action="COPILOT_CONTEXT_CHANGED",
            object_type="copilot_session",
            object_id=session_id,
            customer_id=customer_id,
            payload={
                "contextKind": context.kind,
                "contextDigest": context.digest,
            },
        )
    masked = redaction.screen_content(body.content, kind="user")
    context_json = context.model_dump(mode="json", exclude_none=True)
    try:
        user_row = _append_message(
            session,
            customer_id=customer_id,
            session_id=session_id,
            role="user",
            author_kind="human",
            author_user_id=identity.user_id,
            agent_key=None,
            agent_definition_id=None,
            agent_definition_version=None,
            content=masked,
            context_ref=context_json,
            tool_calls=(),
            client_message_id=body.clientMessageId,
        )
    except DBAPIError as exc:
        if _is_session_archived_db_error(exc):
            raise CopilotSessionArchived() from exc
        raise
    match = copilot_intents.classify(masked, context)
    state = _TurnState()
    preflight_hint = (
        _preflight_hint(
            session,
            customer_id,
            context,
            match.tools,
            match.technique_id,
        )
        if match.intent not in {"NEEDS_CONTEXT", "UNKNOWN"}
        else None
    )
    if match.intent == "NEEDS_CONTEXT":
        answer = templates.needs_context_response(
            match.missing_context or "нужен объект контекста"
        )
    elif match.intent == "UNKNOWN":
        answer = templates.unknown_response()
    elif preflight_hint is not None:
        answer = templates.needs_context_response(preflight_hint)
    else:
        queue = list(match.tools)
        processed: set[str] = set()
        while queue:
            tool = queue.pop(0)
            if tool in processed:
                continue
            processed.add(tool)
            tool_class = policy.TOOL_CLASSES.get(tool, "PROPOSE")
            actor_role = _role_for(identity, tool, agent)
            arg_digest = _arg_digest(
                context,
                agent,
                match.intent,
                match.technique_id,
                digest_extra=(masked if tool == "draft_note" else None),
            )
            request = policy.CopilotToolRequest(
                tool=tool,
                toolClass=cast(Any, tool_class),
                actorRole=actor_role,
                actorId=identity.user_id,
                customerId=customer_id,
                argDigest=arg_digest,
                intent=match.intent,
                sessionId=session_id,
                agentRole=agent.agentKey,
            )
            decision = policy.CopilotPolicy.authorize(
                session=None,
                identity=identity,
                request=request,
                budget=state.budget,
            )
            if decision.verdict != "ALLOW":
                state.budget = state.budget.spent(0)
                state.calls.append(
                    c.CopilotToolCallOut(
                        tool=tool,
                        toolClass=cast(Any, tool_class),
                        verdict=decision.verdict,
                        argsDigest=arg_digest,
                        resultDigest=None,
                        durationMs=min(60_000, max(0, decision.durationMs)),
                        errorCode=decision.reason,
                    )
                )
                state.decisions.append(
                    _PendingDecision(
                        tool=tool,
                        tool_class=tool_class,
                        verdict=decision.verdict,
                        reason=decision.reason,
                        args_digest=arg_digest,
                        result_digest=None,
                        duration_ms=min(60_000, max(0, decision.durationMs)),
                        session_id=session_id,
                        agent_key=agent.agentKey,
                    )
                )
                state.segments.append(
                    templates.tool_denied_response(
                        tool=tool,
                        verdict=decision.verdict,
                        reason=decision.reason,
                    )
                )
                continue
            try:
                stopwatch_started = time.perf_counter_ns()
                outcome = _run_tool(
                    session,
                    identity,
                    customer_id,
                    session_id,
                    agent,
                    context,
                    match.intent,
                    tool,
                    technique_id=match.technique_id,
                    masked_content=masked,
                )
                duration_ms = min(
                    60_000,
                    max(0, (time.perf_counter_ns() - stopwatch_started) // 1_000_000),
                )
            except AppError as exc:
                code = _short_code(exc)
                duration_ms = 0
                outcome = _ToolOutcome(
                    text=f"Не удалось выполнить инструмент `{tool}`: {code}.",
                    result_summary={"error": code},
                    error_code=code,
                )
            state.budget = state.budget.spent(duration_ms)
            if outcome.error_code is not None:
                result_digest = _error_digest(outcome.error_code)
            else:
                result_digest = canonical_digest(outcome.result_summary)
            state.calls.append(
                c.CopilotToolCallOut(
                    tool=tool,
                    toolClass=cast(Any, tool_class),
                    verdict="ALLOW",
                    argsDigest=arg_digest,
                    resultDigest=result_digest,
                    durationMs=duration_ms,
                    errorCode=outcome.error_code,
                )
            )
            state.decisions.append(
                _PendingDecision(
                    tool=tool,
                    tool_class=tool_class,
                    verdict="ALLOW",
                    reason="allowed",
                    args_digest=arg_digest,
                    result_digest=result_digest,
                    duration_ms=duration_ms,
                    session_id=session_id,
                    agent_key=agent.agentKey,
                )
            )
            if outcome.text:
                state.segments.append(outcome.text)
            if outcome.suggestions and len(state.suggestions) < policy.MAX_SUGGESTIONS:
                remaining = policy.MAX_SUGGESTIONS - len(state.suggestions)
                state.suggestions.extend(outcome.suggestions[:remaining])
            if (
                outcome.surface_run_id is not None
                and "surface_run_artifact" not in processed
                and "surface_run_artifact" not in queue
            ):
                queue.append("surface_run_artifact")
        answer = "\n\n".join(state.segments) or templates.unknown_response()
    if state.suggestions:
        screened_suggestions: list[_PendingSuggestion] = []
        rejected_kinds: list[str] = []
        for pending in state.suggestions:
            screened = _screen_pending_suggestion(pending)
            if screened is None:
                rejected_kinds.append(pending.target_kind)
            else:
                screened_suggestions.append(screened)
        state.suggestions = screened_suggestions
        if rejected_kinds:
            notes = [
                f"Предложение `{kind}` не создано: содержит секрет или "
                "недопустимый контент."
                for kind in rejected_kinds
            ]
            answer = (
                (answer + "\n\n" + "\n".join(notes)).strip()
                if answer
                else "\n".join(notes)
            )
    if agent.kind == "DEFINITION":
        answer = templates.with_agent_attribution(
            answer, display_name=agent.displayName, role=agent.role
        )
    answer = _normalize_assistant_text(answer)
    try:
        answer = redaction.screen_content(answer, kind="assistant")
    except AppError:
        answer = _ASSISTANT_SCREEN_FALLBACK
    try:
        redaction.assert_safe_content(answer)
    except AppError:
        answer = _ASSISTANT_SCREEN_FALLBACK
    try:
        assistant_row = _append_message(
            session,
            customer_id=customer_id,
            session_id=session_id,
            role="assistant",
            author_kind="agent",
            author_user_id=None,
            agent_key=agent.agentKey,
            agent_definition_id=agent.definitionId,
            agent_definition_version=agent.definitionVersion,
            content=answer,
            context_ref=context_json,
            tool_calls=[item.model_dump(mode="json") for item in state.calls],
            client_message_id=None,
        )
    except DBAPIError as exc:
        if _is_session_archived_db_error(exc):
            raise CopilotSessionArchived() from exc
        raise
    assistant_id = cast(uuid.UUID, assistant_row["id"])
    created_suggestions: list[dict[str, Any]] = []
    for pending in state.suggestions:
        created = _create_suggestion(
            session,
            customer_id=customer_id,
            session_id=session_id,
            message_id=assistant_id,
            agent_key=agent.agentKey,
            pending=pending,
        )
        created_suggestions.append(created)
        record_audit(
            session,
            actor_id=identity.user_id,
            action="COPILOT_SUGGESTION_CREATED",
            object_type="copilot_suggestion",
            object_id=cast(uuid.UUID, created["id"]),
            customer_id=customer_id,
            payload={
                "suggestionId": str(created["id"]),
                "targetKind": str(created["target_kind"]),
                "contentDigest": str(created["content_digest"]),
                "agentKey": agent.agentKey,
            },
        )
    for decision_item in state.decisions:
        payload = {
            "tool": decision_item.tool,
            "toolClass": decision_item.tool_class,
            "verdict": decision_item.verdict,
            "reason": decision_item.reason,
            "argsDigest": decision_item.args_digest,
            "resultDigest": decision_item.result_digest,
            "durationMs": decision_item.duration_ms,
            "sessionId": str(decision_item.session_id),
            "agentKey": decision_item.agent_key,
        }
        record_audit(
            session,
            actor_id=identity.user_id,
            action="COPILOT_TOOL_DECISION",
            object_type="copilot_message",
            object_id=assistant_id,
            customer_id=customer_id,
            payload=payload,
        )
        if decision_item.reason == "forbidden_class":
            record_audit(
                session,
                actor_id=identity.user_id,
                action="COPILOT_TOOL_DENIED",
                object_type="copilot_message",
                object_id=assistant_id,
                customer_id=customer_id,
                payload=payload,
            )
    audit_intent = "NEEDS_CONTEXT" if preflight_hint is not None else match.intent
    if audit_intent == "NEEDS_CONTEXT":
        outcome_label = "NEEDS_CONTEXT"
    elif audit_intent == "UNKNOWN":
        outcome_label = "UNKNOWN"
    elif state.suggestions:
        outcome_label = "PROPOSED"
    elif any(item.verdict != "ALLOW" for item in state.calls):
        outcome_label = "DENIED"
    else:
        outcome_label = "COMPLETED"
    _audit_message(
        session,
        identity,
        customer_id,
        session_id=session_id,
        message_id=cast(uuid.UUID, user_row["id"]),
        seq=int(user_row["seq"]),
        role="user",
        intent=audit_intent,
        outcome=outcome_label,
    )
    _audit_message(
        session,
        identity,
        customer_id,
        session_id=session_id,
        message_id=assistant_id,
        seq=int(assistant_row["seq"]),
        role="assistant",
        intent=audit_intent,
        outcome=outcome_label,
    )
    owner_id = cast(uuid.UUID, session_row["user_id"])
    is_owner = owner_id == identity.user_id
    suggestions_by_message: dict[uuid.UUID, list[dict[str, Any]]] = {
        assistant_id: created_suggestions
    }
    user_out = _message_out(
        user_row,
        identity,
        is_owner=is_owner,
        suggestions_by_message={},
    )
    assistant_out = _message_out(
        assistant_row,
        identity,
        is_owner=is_owner,
        suggestions_by_message=suggestions_by_message,
    )
    return PostMessageOut(
        turn=c.CopilotTurnOut(
            userMessage=user_out,
            assistantMessage=assistant_out,
            suggestions=list(assistant_out.suggestions),
            toolCalls=list(assistant_out.toolCalls),
        ),
        created=True,
    )


def list_agents(
    session: Session, identity: Identity, *, customer_id: uuid.UUID
) -> c.CopilotAgentListOut:
    _scope(session, identity, customer_id)
    return c.CopilotAgentListOut(
        agents=copilot_agents.list_copilot_agents(session, identity, customer_id)
    )


__all__ = [
    "MAX_QUERY_CONTENT",
    "PostMessageOut",
    "create_session",
    "explain_relevance",
    "get_session",
    "list_agents",
    "list_messages",
    "list_sessions",
    "patch_session",
    "post_message",
    "suggestion_out",
]
