"""Domain errors for Copilot, mapped to the analyst ErrorEnvelope codes."""

from __future__ import annotations

from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)


class CopilotRoleDenied(ForbiddenError):
    code = "COPILOT_ROLE_DENIED"
    message = "Insufficient role for this Copilot action"


class CopilotPolicyDenied(ForbiddenError):
    code = "COPILOT_POLICY_DENIED"
    message = "Copilot policy denied this action"


class CopilotSessionNotFound(NotFoundError):
    code = "COPILOT_SESSION_NOT_FOUND"
    message = "Copilot session not found"


class CopilotSuggestionNotFound(NotFoundError):
    code = "COPILOT_SUGGESTION_NOT_FOUND"
    message = "Copilot suggestion not found"


class CopilotContextNotFound(NotFoundError):
    code = "COPILOT_CONTEXT_NOT_FOUND"
    message = "Copilot context object not found"


class CopilotAgentNotAvailable(NotFoundError):
    code = "COPILOT_AGENT_NOT_AVAILABLE"
    message = "Copilot agent is not available"


class CopilotSuggestionConflict(ConflictError):
    code = "COPILOT_SUGGESTION_CONFLICT"
    message = "Copilot suggestion has changed or was already handled"


class CopilotApplyTargetNotReady(ConflictError):
    code = "COPILOT_APPLY_TARGET_NOT_READY"
    message = "Suggestion target is not ready for apply"


class CopilotApplyTargetConflict(ConflictError):
    code = "COPILOT_APPLY_TARGET_CONFLICT"
    message = "Suggestion target rejected the apply"


class CopilotSessionArchived(ConflictError):
    code = "COPILOT_SESSION_ARCHIVED"
    message = "Copilot session is archived"


class CopilotStaleContext(ConflictError):
    code = "COPILOT_STALE_CONTEXT"
    message = "Copilot context digest is stale"


class CopilotMessageTooLong(ValidationError):
    code = "COPILOT_MESSAGE_TOO_LONG"
    message = "Copilot message is too long"


class CopilotSecretRejected(ValidationError):
    code = "COPILOT_SECRET_REJECTED"
    message = "Message contains secret material and was not saved"


class CopilotUnsafeContent(ValidationError):
    code = "COPILOT_UNSAFE_CONTENT"
    message = "Message contains unsafe content and was not saved"


class CopilotInvalidContext(ValidationError):
    code = "COPILOT_INVALID_CONTEXT"
    message = "Copilot context is invalid"


class CopilotUnsupportedAttachment(ValidationError):
    code = "COPILOT_UNSUPPORTED_ATTACHMENT"
    message = "Attachments are not supported"


__all__ = [
    "CopilotAgentNotAvailable",
    "CopilotApplyTargetConflict",
    "CopilotApplyTargetNotReady",
    "CopilotContextNotFound",
    "CopilotInvalidContext",
    "CopilotMessageTooLong",
    "CopilotPolicyDenied",
    "CopilotRoleDenied",
    "CopilotSecretRejected",
    "CopilotSessionArchived",
    "CopilotSessionNotFound",
    "CopilotStaleContext",
    "CopilotSuggestionConflict",
    "CopilotSuggestionNotFound",
    "CopilotUnsafeContent",
    "CopilotUnsupportedAttachment",
]
