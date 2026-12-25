"""Hunt log onboarding: EVENT NAME groups, hard redaction, structure-only AI.

Thin wrapper over M7-B raw-log onboarding (`customers.field_onboarding`) with
one stricter contract:

* the hunt redaction profile masks IPs, usernames, domains and UUIDs before
  the upload is stored and before anything else reads it;
* the upload is exposed only as a structure (field names, types, masked
  examples, PII flags, EVENT NAME groups, digest) — raw values never leave the
  module;
* a human REVIEWER confirms the redaction (bound to the source digest) before
  the field-suggestion port is called;
* the port receives that structure as JSON, never raw log text;
* suggestion status is derived from the append-only audit decision, so an
  accepted suggestion reports ACCEPTED instead of a frozen PROPOSED;
* preview compares every field attribute: type, examples, aliases and pii.

Storage reuses the M7-B onboarding tables (no new DDL). Hunt uploads live in a
thread titled `hunt:<logSourceType>`, which is how the wrapper recognises them.
No live LLM/proxy/QRadar call is made here; the port is injected.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic import (
    ValidationError as PydanticValidationError,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import Identity
from app.core.db_errors import integrity_error
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.core.parsing import BoundedParseError
from app.core.policy import require_customer_access, require_role
from app.integrations.field_suggestion_port.port import (
    MAX_EXCERPT,
    FieldSuggestionError,
    FieldSuggestionPort,
)
from app.modules.audit.service import record as record_audit
from app.modules.customers import field_onboarding as m7b
from app.modules.customers.field_onboarding import (
    ACCEPTED_ACTION,
    HUNT_ONBOARDING_PROFILE,
    MAX_FIELDS,
    MAX_MESSAGE,
    MAX_NAME,
    MAX_RATIONALE,
    MAX_SOURCE_DIGEST,
    MAX_TITLE,
    PROPOSED_ACTION,
    REJECTED_ACTION,
    ChatMessageIn,
    FieldSuggestionSetIn,
    FieldType,
    OnboardingDecisionOut,
    RevisionProposalRequest,
    SuggestedField,
    ThreadCreateIn,
    UploadIn,
    UploadRow,
)
from app.modules.customers.importing import assert_safe_content
from app.modules.customers.log_parsers import LogParseError, ParsedLog, parse_log

HUNT_THREAD_PREFIX = "hunt:"
HUNT_UPLOAD_OBJECT = "hunt_log_upload"
UPLOAD_ACTION = "HUNT_LOG_UPLOADED"
REDACTION_CONFIRMED_ACTION = "HUNT_LOG_REDACTION_CONFIRMED"

HuntDecisionStatus = Literal["PROPOSED", "ACCEPTED", "REJECTED"]
PreviewOp = Literal["added", "changed", "unchanged"]
PreviewAttribute = Literal["type", "examples", "aliases", "pii"]

_FIELD_ATTRIBUTES: tuple[PreviewAttribute, ...] = ("type", "examples", "aliases", "pii")
_MASKED_EXAMPLE = "***"
_EVENT_NAME_KEYS = frozenset({"eventname", "qidname"})
_EVENT_LABEL = re.compile(r"event-([1-9][0-9]*)")
_LOG_SOURCE_TYPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _./()+-]{0,119}$")
_HUNT_PII_NAMES = frozenset(
    {
        "user",
        "username",
        "userid",
        "user_name",
        "srcuser",
        "dstuser",
        "src_user",
        "dst_user",
        "sourceuser",
        "destinationuser",
        "login",
        "account",
        "subject",
        "email",
        "owner",
        "hostname",
        "host",
        "domain",
        "fqdn",
        "devid",
        "deviceid",
        "srcmac",
        "dstmac",
        "mastersrcmac",
        "serial",
        "sessionid",
        "uuid",
    }
)


class RedactionNotConfirmed(ForbiddenError):
    """The port may only be called after a REVIEWER confirmed the redaction."""

    message = "The log redaction must be confirmed by a reviewer before a proposal"


class HuntLogUploadIn(UploadIn):
    """M7-B UploadIn plus the log source type the analyst selected."""

    model_config = ConfigDict(extra="forbid")

    logSourceType: str = Field(min_length=1, max_length=MAX_NAME)

    @field_validator("logSourceType")
    @classmethod
    def _bounded_log_source_type(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized or not _LOG_SOURCE_TYPE.fullmatch(normalized):
            raise ValueError("logSourceType contains unsupported characters")
        try:
            assert_safe_content({"logSourceType": normalized})
        except BoundedParseError as exc:
            raise ValueError("logSourceType is not allowed") from exc
        return normalized


class RedactionConfirmIn(BaseModel):
    """A reviewer's confirmation bound to the exact redacted source digest."""

    model_config = ConfigDict(extra="forbid")

    reviewerId: uuid.UUID
    expectedSourceDigest: str = Field(
        min_length=MAX_SOURCE_DIGEST,
        max_length=MAX_SOURCE_DIGEST,
        pattern=r"^[0-9a-f]{64}$",
    )
    rationale: str = Field(default="", max_length=MAX_RATIONALE)


class HuntFieldOut(BaseModel):
    """One hunt-visible field: only the name, type, masked example and PII mark."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1, max_length=MAX_NAME, pattern=m7b._FIELD_NAME.pattern)
    type: FieldType
    examples: list[str] = Field(default_factory=lambda: [_MASKED_EXAMPLE], max_length=3)
    pii: bool = False

    @field_validator("examples")
    @classmethod
    def _masked_examples_only(cls, values: list[str]) -> list[str]:
        if values != [_MASKED_EXAMPLE]:
            raise ValueError("hunt-visible examples must be masked")
        return values


class HuntLogStructureOut(BaseModel):
    """The only AI-visible / client-visible view of a hunt log upload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    uploadId: uuid.UUID
    threadId: uuid.UUID
    customerId: uuid.UUID
    logSourceType: str = Field(min_length=1, max_length=MAX_NAME)
    sourceCategory: str = Field(min_length=1, max_length=MAX_NAME)
    product: str = Field(min_length=1, max_length=MAX_NAME)
    detectedFormat: str = Field(min_length=1, max_length=32)
    eventNames: list[str] = Field(default_factory=list, max_length=MAX_FIELDS)
    fields: list[HuntFieldOut] = Field(min_length=1, max_length=MAX_FIELDS)
    sourceDigest: str = Field(
        min_length=MAX_SOURCE_DIGEST, max_length=MAX_SOURCE_DIGEST
    )
    redactionConfirmed: bool
    status: HuntDecisionStatus = "PROPOSED"


class HuntSuggestionOut(BaseModel):
    """A field suggestion whose status follows the human decision."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    customerId: uuid.UUID
    uploadId: uuid.UUID
    logSourceType: str = Field(min_length=1, max_length=MAX_NAME)
    sourceCategory: str = Field(min_length=1, max_length=MAX_NAME)
    product: str = Field(min_length=1, max_length=MAX_NAME)
    fields: list[SuggestedField] = Field(min_length=1, max_length=MAX_FIELDS)
    status: HuntDecisionStatus
    sourceDigest: str = Field(
        min_length=MAX_SOURCE_DIGEST, max_length=MAX_SOURCE_DIGEST
    )
    reviewerId: uuid.UUID | None = None
    rationale: str | None = Field(default=None, max_length=MAX_RATIONALE)
    createdAt: datetime

    @model_validator(mode="after")
    def _masked_examples_only(self) -> HuntSuggestionOut:
        if any(field.examples != [_MASKED_EXAMPLE] for field in self.fields):
            raise ValueError("hunt-visible examples must be masked")
        return self


class HuntPreviewEntry(BaseModel):
    """One field diff: all four attributes are compared explicitly."""

    model_config = ConfigDict(extra="forbid")

    field: str
    op: PreviewOp
    before: dict[str, Any] | None
    after: dict[str, Any]
    changes: list[PreviewAttribute] = Field(default_factory=list)


class HuntSuggestionPreviewOut(BaseModel):
    """Preview a reviewer reads before accepting a hunt field suggestion."""

    model_config = ConfigDict(extra="forbid")

    suggestionId: uuid.UUID
    sourceDigest: str
    inventoryRevisionId: uuid.UUID | None = None
    inventoryRevisionNo: int | None = None
    entries: list[HuntPreviewEntry]


def _normalized_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


_HUNT_PII_NORMALIZED = frozenset(_normalized_name(name) for name in _HUNT_PII_NAMES)


def _is_hunt_pii(name: str) -> bool:
    return _normalized_name(name) in _HUNT_PII_NORMALIZED


def hunt_source_category(log_source_type: str) -> str:
    """Stable inventory scope slug for the analyst-selected log source type."""
    slug = re.sub(r"[^a-z0-9]+", "-", log_source_type.strip().lower()).strip("-")
    return slug[:MAX_NAME] or "unclassified"


def _event_label_sort_key(value: str) -> tuple[int, int, str]:
    match = _EVENT_LABEL.fullmatch(value)
    if match is not None:
        return (0, int(match.group(1)), value)
    return (1, 0, value)


def group_event_names(parsed: ParsedLog) -> list[str]:
    """Distinct EVENT NAME groups as opaque ``event-N`` labels, never raw values.

    Keys may be spaced or camel-cased. Values already replaced by redaction
    keep their label; raw values are sorted and mapped to fresh labels.
    """
    names: set[str] = set()
    for record in parsed.records:
        for key, value in record.items():
            if _normalized_name(key) not in _EVENT_NAME_KEYS or value is None:
                continue
            candidate = str(value).strip()
            if (
                candidate
                and len(candidate) <= MAX_NAME
                and not m7b._is_masked(candidate)
            ):
                names.add(candidate)
    ordered = sorted(names, key=_event_label_sort_key)
    return [f"event-{index}" for index in range(1, min(len(ordered), MAX_FIELDS) + 1)]


class HuntStructureDraft:
    """Pure result of parsing one already-redacted hunt log."""

    __slots__ = ("detected_format", "event_names", "fields", "product", "source_category")

    def __init__(
        self,
        *,
        source_category: str,
        product: str,
        detected_format: str,
        event_names: Sequence[str],
        fields: Sequence[HuntFieldOut],
    ) -> None:
        self.source_category = source_category
        self.product = product
        self.detected_format = detected_format
        self.event_names = tuple(event_names)
        self.fields = tuple(fields)

    def to_out(
        self,
        *,
        upload_id: uuid.UUID,
        thread_id: uuid.UUID,
        customer_id: uuid.UUID,
        log_source_type: str,
        source_digest: str,
        redaction_confirmed: bool,
        status: HuntDecisionStatus,
    ) -> HuntLogStructureOut:
        return HuntLogStructureOut(
            uploadId=upload_id,
            threadId=thread_id,
            customerId=customer_id,
            logSourceType=log_source_type,
            sourceCategory=self.source_category,
            product=self.product,
            detectedFormat=self.detected_format,
            eventNames=list(self.event_names),
            fields=list(self.fields),
            sourceDigest=source_digest,
            redactionConfirmed=redaction_confirmed,
            status=status,
        )


def build_hunt_structure(
    redacted_text: str, *, log_source_type: str, source_digest: str
) -> HuntStructureDraft:
    """Parse an already-redacted hunt log into a masked structure draft."""
    try:
        parsed = parse_log(redacted_text)
    except LogParseError as exc:
        raise m7b.OnboardingParseError(exc.code, str(exc)) from exc
    if parsed.format == "unknown":
        raise m7b.OnboardingParseError(
            "UNSUPPORTED_FORMAT", "the hunt log format was not recognised"
        )
    source_category = hunt_source_category(log_source_type)
    product = " ".join(log_source_type.split())[:MAX_NAME]
    try:
        proposal = m7b.build_suggestion(
            parsed,
            source_category=source_category,
            product=product,
            mask_ips=HUNT_ONBOARDING_PROFILE.mask_ips,
            mask_usernames=HUNT_ONBOARDING_PROFILE.mask_usernames,
        )
    except m7b.OnboardingParseError as exc:
        if exc.code == "FIELD_LIMIT":
            raise ValidationError(str(exc)) from exc
        raise
    except PydanticValidationError as exc:
        raise ValidationError("the field proposal exceeds the bounded schema") from exc
    except BoundedParseError as exc:
        raise m7b.OnboardingParseError("UNSAFE_TEXT", str(exc)) from exc
    fields = [
        HuntFieldOut(
            name=field.name,
            type=field.type,
            examples=[_MASKED_EXAMPLE],
            pii=field.pii or _is_hunt_pii(field.name),
        )
        for field in proposal.fields
    ]
    return HuntStructureDraft(
        source_category=source_category,
        product=product,
        detected_format=parsed.format,
        event_names=group_event_names(parsed),
        fields=fields,
    )


def structure_port_payload(structure: HuntLogStructureOut) -> str:
    """Structure-only JSON sent to the port; raw log text never enters it."""
    payload = {
        "sourceCategory": structure.sourceCategory,
        "product": structure.product,
        "logSourceType": structure.logSourceType,
        "eventNames": list(structure.eventNames),
        "fields": [field.model_dump(mode="json") for field in structure.fields],
    }
    serialized = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    if len(serialized) > MAX_EXCERPT:
        raise m7b.OnboardingParseError(
            "STRUCTURE_LIMIT",
            f"the hunt structure exceeds {MAX_EXCERPT} characters",
        )
    return serialized


def compare_hunt_fields(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> list[PreviewAttribute]:
    """Every field attribute that differs, in a stable order."""
    return [attr for attr in _FIELD_ATTRIBUTES if before.get(attr) != after.get(attr)]


def _decision_status(
    session: Session, customer_id: uuid.UUID, suggestion_id: uuid.UUID
) -> tuple[HuntDecisionStatus, uuid.UUID | None, str | None]:
    decision = m7b._latest_decision(session, customer_id, suggestion_id)
    if decision is None:
        return "PROPOSED", None, None
    action = str(decision["action"])
    status: HuntDecisionStatus = (
        "ACCEPTED"
        if action == ACCEPTED_ACTION
        else "REJECTED"
        if action == REJECTED_ACTION
        else "PROPOSED"
    )
    reviewer = cast(uuid.UUID | None, decision["actor_id"])
    rationale: str | None = None
    payload = decision["payload"]
    if isinstance(payload, Mapping):
        candidate = payload.get("rationale")
        if isinstance(candidate, str):
            rationale = candidate
    return status, reviewer, rationale


def _redaction_confirmed(
    session: Session, customer_id: uuid.UUID, upload_id: uuid.UUID
) -> bool:
    marker = session.execute(
        text(
            "SELECT 1 FROM governance.audit_events "
            "WHERE customer_id = :customer AND object_type = :object_type "
            "AND object_id = :object AND action = :action LIMIT 1"
        ),
        {
            "customer": customer_id,
            "object_type": HUNT_UPLOAD_OBJECT,
            "object": upload_id,
            "action": REDACTION_CONFIRMED_ACTION,
        },
    ).scalar_one_or_none()
    return marker is not None


def _hunt_thread_log_source_type(
    session: Session, identity: Identity, thread_id: uuid.UUID
) -> str:
    thread = m7b._thread_row(session, identity.customer_ids, thread_id)
    if thread is None:
        raise NotFoundError("Hunt log upload not found")
    title = str(thread["title"])
    if not title.startswith(HUNT_THREAD_PREFIX):
        raise NotFoundError("Hunt log upload not found")
    return title[len(HUNT_THREAD_PREFIX) :]


def _hunt_upload(
    session: Session, identity: Identity, customer_id: uuid.UUID, upload_id: uuid.UUID
) -> tuple[UploadRow, str]:
    upload = m7b._upload_row(session, identity.customer_ids, upload_id)
    if upload is None or upload.customer_id != customer_id:
        raise NotFoundError("Hunt log upload not found")
    return upload, _hunt_thread_log_source_type(session, identity, upload.thread_id)


def _suggestion_for_upload(
    session: Session, customer_id: uuid.UUID, upload: UploadRow
) -> Mapping[str, Any] | None:
    for row in m7b._suggestion_rows(session, [customer_id], upload.thread_id):
        if cast(uuid.UUID, row["upload_id"]) == upload.id:
            return row
    return None


def _structure_for_upload(
    session: Session, customer_id: uuid.UUID, upload: UploadRow, log_source_type: str
) -> HuntLogStructureOut:
    try:
        stored_text = upload.payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise m7b.OnboardingParseError(
            "ENCODING", "the stored log is not UTF-8"
        ) from exc
    draft = build_hunt_structure(
        stored_text, log_source_type=log_source_type, source_digest=upload.digest
    )
    status: HuntDecisionStatus = "PROPOSED"
    suggestion_row = _suggestion_for_upload(session, customer_id, upload)
    if suggestion_row is not None:
        status, _, _ = _decision_status(
            session, customer_id, cast(uuid.UUID, suggestion_row["id"])
        )
    return draft.to_out(
        upload_id=upload.id,
        thread_id=upload.thread_id,
        customer_id=customer_id,
        log_source_type=log_source_type,
        source_digest=upload.digest,
        redaction_confirmed=_redaction_confirmed(session, customer_id, upload.id),
        status=status,
    )


def _sanitize_port_proposal(
    proposal: FieldSuggestionSetIn, *, source_category: str, product: str
) -> FieldSuggestionSetIn:
    """Never trust the port with examples: every stored example is masked."""
    try:
        fields = [
            SuggestedField(
                name=field.name,
                type=field.type,
                examples=[_MASKED_EXAMPLE],
                aliases=sorted(set(field.aliases)),
                pii=field.pii or field.type == "ip" or _is_hunt_pii(field.name),
            )
            for field in proposal.fields
        ]
        return FieldSuggestionSetIn(
            sourceCategory=source_category, product=product, fields=fields
        )
    except PydanticValidationError as exc:
        raise ValidationError("the field proposal exceeds the bounded schema") from exc


def _hunt_suggestion_out(
    session: Session,
    customer_id: uuid.UUID,
    row: Mapping[str, Any],
    log_source_type: str,
) -> HuntSuggestionOut:
    payload = row["suggestion"]
    if not isinstance(payload, Mapping):
        raise RuntimeError("the stored field suggestion is not an object")
    proposal = FieldSuggestionSetIn.model_validate(payload)
    suggestion_id = cast(uuid.UUID, row["id"])
    status, reviewer, rationale = _decision_status(session, customer_id, suggestion_id)
    return HuntSuggestionOut(
        id=suggestion_id,
        customerId=cast(uuid.UUID, row["customer_id"]),
        uploadId=cast(uuid.UUID, row["upload_id"]),
        logSourceType=log_source_type,
        sourceCategory=proposal.sourceCategory,
        product=proposal.product,
        fields=proposal.fields,
        status=status,
        sourceDigest=str(row["source_digest"]),
        reviewerId=reviewer,
        rationale=rationale,
        createdAt=cast(datetime, row["created_at"]),
    )


def _hunt_suggestion_row(
    session: Session, identity: Identity, customer_id: uuid.UUID, suggestion_id: uuid.UUID
) -> tuple[Mapping[str, Any], str]:
    row = m7b._suggestion_row(session, identity.customer_ids, suggestion_id)
    if row is None:
        raise NotFoundError("Hunt field suggestion not found")
    if cast(uuid.UUID, row["customer_id"]) != customer_id:
        raise NotFoundError("Hunt field suggestion not found")
    title = _hunt_thread_log_source_type(
        session, identity, cast(uuid.UUID, row["thread_id"])
    )
    return row, title


def upload_hunt_log(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, body: HuntLogUploadIn
) -> HuntLogStructureOut:
    """Redact with the hunt profile, store, parse and return the masked structure."""
    require_customer_access(identity, customer_id)
    log_source_type = body.logSourceType
    thread = m7b.create_thread(
        session,
        identity,
        customer_id=customer_id,
        body=ThreadCreateIn(
            title=f"{HUNT_THREAD_PREFIX}{log_source_type}"[:MAX_TITLE]
        ),
    )
    message = m7b.append_message(
        session,
        identity,
        customer_id=customer_id,
        thread_id=thread.id,
        body=ChatMessageIn(
            threadId=thread.id,
            role="user",
            content=f"Hunt log upload for log source type: {log_source_type}"[
                :MAX_MESSAGE
            ],
        ),
    )
    stored = m7b.store_upload(
        session,
        identity,
        customer_id=customer_id,
        thread_id=thread.id,
        message_id=message.id,
        body=UploadIn(
            filename=body.filename,
            contentType=body.contentType,
            contentBase64=body.contentBase64,
        ),
        profile=HUNT_ONBOARDING_PROFILE,
    )
    upload = m7b._upload_row(session, identity.customer_ids, stored.id)
    if upload is None:
        raise RuntimeError("the hunt log upload was not readable after insert")
    structure = _structure_for_upload(
        session, customer_id, upload, log_source_type
    )
    record_audit(
        session,
        actor_id=identity.user_id,
        action=UPLOAD_ACTION,
        object_type=HUNT_UPLOAD_OBJECT,
        object_id=upload.id,
        customer_id=customer_id,
        payload={
            "sourceDigest": structure.sourceDigest,
            "logSourceType": structure.logSourceType,
            "detectedFormat": structure.detectedFormat,
            "eventNames": structure.eventNames,
            "fieldNames": [field.name for field in structure.fields],
            "maskIps": HUNT_ONBOARDING_PROFILE.mask_ips,
            "maskUsernames": HUNT_ONBOARDING_PROFILE.mask_usernames,
            "maskDomains": HUNT_ONBOARDING_PROFILE.mask_domains,
            "maskUuids": HUNT_ONBOARDING_PROFILE.mask_uuids,
        },
    )
    return structure


def get_hunt_structure(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, upload_id: uuid.UUID
) -> HuntLogStructureOut:
    require_customer_access(identity, customer_id)
    upload, log_source_type = _hunt_upload(session, identity, customer_id, upload_id)
    return _structure_for_upload(session, customer_id, upload, log_source_type)


def confirm_redaction(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    upload_id: uuid.UUID,
    request: RedactionConfirmIn,
) -> HuntLogStructureOut:
    """A REVIEWER confirms the redaction of the exact redacted upload digest."""
    require_customer_access(identity, customer_id)
    require_role(identity, "REVIEWER")
    if request.reviewerId != identity.user_id:
        raise ForbiddenError("Reviewer identity does not match the caller")
    upload, log_source_type = _hunt_upload(session, identity, customer_id, upload_id)
    if request.expectedSourceDigest != upload.digest:
        raise ConflictError("The redaction digest does not match the uploaded log")
    if _redaction_confirmed(session, customer_id, upload_id):
        raise ConflictError("The redaction of this upload is already confirmed")
    structure = _structure_for_upload(session, customer_id, upload, log_source_type)
    rationale = " ".join(request.rationale.split())[:MAX_RATIONALE]
    record_audit(
        session,
        actor_id=identity.user_id,
        action=REDACTION_CONFIRMED_ACTION,
        object_type=HUNT_UPLOAD_OBJECT,
        object_id=upload_id,
        customer_id=customer_id,
        payload={
            "sourceDigest": structure.sourceDigest,
            "logSourceType": structure.logSourceType,
            "eventNames": structure.eventNames,
            "fieldNames": [field.name for field in structure.fields],
            "reviewerId": str(identity.user_id),
            "rationale": rationale,
        },
    )
    return _structure_for_upload(session, customer_id, upload, log_source_type)


def propose_hunt_fields(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    upload_id: uuid.UUID,
    port: FieldSuggestionPort,
) -> HuntSuggestionOut:
    """Call the port with the structure only, after the human redaction gate."""
    require_customer_access(identity, customer_id)
    if "CUSTOMER_STEWARD" not in identity.roles:
        raise m7b.StewardRoleRequired(
            "accepting a field suggestion appends an inventory revision under "
            "the proposer's authority"
        )
    upload, log_source_type = _hunt_upload(session, identity, customer_id, upload_id)
    existing = _suggestion_for_upload(session, customer_id, upload)
    if existing is not None:
        return _hunt_suggestion_out(session, customer_id, existing, log_source_type)
    if not _redaction_confirmed(session, customer_id, upload_id):
        raise RedactionNotConfirmed()
    structure = _structure_for_upload(session, customer_id, upload, log_source_type)
    payload = structure_port_payload(structure)
    try:
        raw_proposal = port.propose(payload, structure.detectedFormat)
    except FieldSuggestionError as exc:
        raise ValidationError(
            "the field-suggestion port refused the structure"
        ) from exc
    proposal = _sanitize_port_proposal(
        raw_proposal,
        source_category=structure.sourceCategory,
        product=structure.product,
    )
    source_digest = m7b.suggestion_digest(
        upload_digest=upload.digest,
        detected_format=structure.detectedFormat,
        proposal=proposal,
        mask_ips=HUNT_ONBOARDING_PROFILE.mask_ips,
        mask_usernames=HUNT_ONBOARDING_PROFILE.mask_usernames,
    )
    suggestion_id = uuid.uuid4()
    try:
        session.execute(
            text(
                "INSERT INTO onboarding.field_suggestions ("
                "id, customer_id, thread_id, upload_id, source_category, product, "
                "detected_format, source_digest, suggestion, proposed_by, status, "
                "rationale, created_by) VALUES ("
                ":id, :customer, :thread, :upload, :source_category, :product, "
                ":format, :digest, CAST(:suggestion AS jsonb), 'model', "
                "'PROPOSED', :rationale, :created_by)"
            ),
            {
                "id": suggestion_id,
                "customer": customer_id,
                "thread": upload.thread_id,
                "upload": upload_id,
                "source_category": proposal.sourceCategory,
                "product": proposal.product,
                "format": structure.detectedFormat,
                "digest": source_digest,
                "suggestion": json.dumps(
                    m7b._canonical_suggestion(proposal), sort_keys=True
                ),
                "rationale": "hunt structure-only port after confirmed redaction",
                "created_by": identity.user_id,
            },
        )
    except IntegrityError as exc:
        raise integrity_error(
            exc,
            conflict="This hunt upload already has a field suggestion",
            missing="Hunt log upload not found",
        ) from exc
    record_audit(
        session,
        actor_id=identity.user_id,
        action=PROPOSED_ACTION,
        object_type="field_suggestion",
        object_id=suggestion_id,
        customer_id=customer_id,
        payload={
            "sourceDigest": source_digest,
            "format": structure.detectedFormat,
            "proposedBy": "model",
            "sourceCategory": proposal.sourceCategory,
            "product": proposal.product,
            "logSourceType": structure.logSourceType,
            "eventNames": structure.eventNames,
            "fieldNames": [field.name for field in proposal.fields],
            "maskIps": HUNT_ONBOARDING_PROFILE.mask_ips,
            "maskUsernames": HUNT_ONBOARDING_PROFILE.mask_usernames,
            "hunt": True,
        },
    )
    row = m7b._suggestion_row(session, identity.customer_ids, suggestion_id)
    if row is None:
        raise RuntimeError("the hunt field suggestion was not readable after insert")
    return _hunt_suggestion_out(session, customer_id, row, log_source_type)


def get_hunt_suggestion(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, suggestion_id: uuid.UUID
) -> HuntSuggestionOut:
    require_customer_access(identity, customer_id)
    row, log_source_type = _hunt_suggestion_row(
        session, identity, customer_id, suggestion_id
    )
    return _hunt_suggestion_out(session, customer_id, row, log_source_type)


def _previous_accepted_fields(
    session: Session,
    customer_id: uuid.UUID,
    current_row: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    current_id = cast(uuid.UUID, current_row["id"])
    current_key = (
        cast(datetime, current_row["created_at"]),
        str(current_id),
    )
    current_scope = str(current_row["source_category"])
    titles = {
        cast(uuid.UUID, thread["id"]): str(thread["title"])
        for thread in m7b._thread_rows(session, [customer_id])
    }
    best_key: tuple[datetime, str] | None = None
    best_fields: dict[str, dict[str, Any]] = {}
    for row in m7b._suggestion_rows(session, [customer_id], None):
        suggestion_id = cast(uuid.UUID, row["id"])
        if suggestion_id == current_id:
            continue
        title = titles.get(cast(uuid.UUID, row["thread_id"]), "")
        if not title.startswith(HUNT_THREAD_PREFIX):
            continue
        if str(row["source_category"]) != current_scope:
            continue
        decision = m7b._latest_decision(session, customer_id, suggestion_id)
        if decision is None or str(decision["action"]) != ACCEPTED_ACTION:
            continue
        key = (cast(datetime, row["created_at"]), str(suggestion_id))
        if key >= current_key:
            continue
        payload = row["suggestion"]
        if not isinstance(payload, Mapping):
            continue
        proposal = FieldSuggestionSetIn.model_validate(payload)
        fields = {
            field.name: {
                "type": field.type,
                "examples": list(field.examples),
                "aliases": list(field.aliases),
                "pii": field.pii,
            }
            for field in proposal.fields
        }
        if best_key is None or key > best_key:
            best_key = key
            best_fields = fields
    return best_fields


def preview_hunt_suggestion(
    session: Session, identity: Identity, *, customer_id: uuid.UUID, suggestion_id: uuid.UUID
) -> HuntSuggestionPreviewOut:
    """Compare every field attribute with the previous accepted hunt structure."""
    require_customer_access(identity, customer_id)
    row, log_source_type = _hunt_suggestion_row(
        session, identity, customer_id, suggestion_id
    )
    suggestion = _hunt_suggestion_out(session, customer_id, row, log_source_type)
    state = m7b._inventory_state(session, identity, customer_id)
    existing: set[tuple[str, str]] = set()
    if state is not None:
        content = state.revision.content
        for item in cast(Sequence[Mapping[str, Any]], content["fields"]):
            existing.add((str(item["name"]), str(item["scope"])))
    previous = _previous_accepted_fields(session, customer_id, row)
    entries: list[HuntPreviewEntry] = []
    for field in sorted(suggestion.fields, key=lambda item: item.name):
        after: dict[str, Any] = {
            "type": field.type,
            "examples": list(field.examples),
            "aliases": list(field.aliases),
            "pii": field.pii,
        }
        in_inventory = (field.name, suggestion.sourceCategory) in existing
        before = previous.get(field.name)
        changes: list[PreviewAttribute]
        op: PreviewOp
        if before is not None:
            changes = compare_hunt_fields(before, after)
            op = "changed" if changes else ("unchanged" if in_inventory else "added")
        elif in_inventory:
            before = None
            changes = list(_FIELD_ATTRIBUTES)
            op = "changed"
        else:
            before = None
            changes = []
            op = "added"
        entries.append(
            HuntPreviewEntry(
                field=field.name,
                op=op,
                before=before,
                after=after,
                changes=changes,
            )
        )
    return HuntSuggestionPreviewOut(
        suggestionId=suggestion.id,
        sourceDigest=suggestion.sourceDigest,
        inventoryRevisionId=state.revision.id if state is not None else None,
        inventoryRevisionNo=state.revision.revision_no if state is not None else None,
        entries=entries,
    )


def decide_hunt_suggestion(
    session: Session,
    identity: Identity,
    *,
    customer_id: uuid.UUID,
    suggestion_id: uuid.UUID,
    request: RevisionProposalRequest,
) -> OnboardingDecisionOut:
    """Delegate the human gate to M7-B; it appends the immutable revisions."""
    require_customer_access(identity, customer_id)
    _hunt_suggestion_row(session, identity, customer_id, suggestion_id)
    return m7b.decide_suggestion(
        session,
        identity,
        customer_id=customer_id,
        suggestion_id=suggestion_id,
        request=request,
    )


__all__ = [
    "HUNT_THREAD_PREFIX",
    "HUNT_UPLOAD_OBJECT",
    "REDACTION_CONFIRMED_ACTION",
    "UPLOAD_ACTION",
    "HuntFieldOut",
    "HuntLogStructureOut",
    "HuntLogUploadIn",
    "HuntPreviewEntry",
    "HuntStructureDraft",
    "HuntSuggestionOut",
    "HuntSuggestionPreviewOut",
    "RedactionConfirmIn",
    "RedactionNotConfirmed",
    "build_hunt_structure",
    "compare_hunt_fields",
    "confirm_redaction",
    "decide_hunt_suggestion",
    "get_hunt_structure",
    "get_hunt_suggestion",
    "group_event_names",
    "hunt_source_category",
    "preview_hunt_suggestion",
    "propose_hunt_fields",
    "structure_port_payload",
    "upload_hunt_log",
]
