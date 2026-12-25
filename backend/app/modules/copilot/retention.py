"""Copilot message retention: 180 days from the last message."""

from __future__ import annotations

from datetime import datetime, timedelta

MESSAGE_RETENTION_DAYS = 180
MESSAGE_RETENTION = timedelta(days=MESSAGE_RETENTION_DAYS)


def expires_at(last_message_at: datetime) -> datetime:
    """Return the retention deadline for a session's last message time."""
    return last_message_at + MESSAGE_RETENTION


__all__ = ["MESSAGE_RETENTION", "MESSAGE_RETENTION_DAYS", "expires_at"]
