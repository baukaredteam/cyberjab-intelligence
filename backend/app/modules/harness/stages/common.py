"""Shared helpers for the deterministic harness stages."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from app.modules.hunting.hunt_card_generator import HuntReportRevision

AuthorizeFn = Callable[[str, Mapping[str, Any]], None]


class StageBudgetStopped(Exception):
    """PolicyGate returned STOP (budget exhausted) inside a stage."""


def normalize_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().lower()).strip("_")


def report_log_source(report: HuntReportRevision) -> str:
    """The report's first affected platform, normalized and bounded."""
    for platform in report.affected_platforms:
        token = normalize_token(platform)
        if token:
            return token[:200]
    return "unknown"


__all__ = [
    "AuthorizeFn",
    "StageBudgetStopped",
    "normalize_token",
    "report_log_source",
]
