# ruff: noqa: RUF001 - Russian message patterns intentionally use Cyrillic.
"""Deterministic intent router: fixed patterns only, zero model calls.

Message text is data. It is normalised and matched against fixed patterns;
the chosen tool names come from the constant table below and never from the
text. Tool arguments come from the validated context ref, not from content.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.modules.copilot.contracts import CopilotContextRef

Intent = Literal[
    "EXPLAIN_RELEVANCE",
    "RECOMMEND_FIELDS",
    "SIMPLIFY_AQL",
    "GENERATE_HYPOTHESIS",
    "OBJECT_STATUS",
    "DRAFT_FIELD_MAPPING",
    "DRAFT_NOTE",
    "UNKNOWN",
    "NEEDS_CONTEXT",
]
MatchedIntent = Literal[
    "EXPLAIN_RELEVANCE",
    "RECOMMEND_FIELDS",
    "SIMPLIFY_AQL",
    "GENERATE_HYPOTHESIS",
    "OBJECT_STATUS",
    "DRAFT_FIELD_MAPPING",
    "DRAFT_NOTE",
]

_TECHNIQUE_RE = re.compile(r"(?<![a-z0-9])t[0-9]{4}(?:\.[0-9]{3})?(?![0-9]|\.[0-9])")
_TECHNIQUE_FULL = re.compile(r"^T[0-9]{4}(?:\.[0-9]{3})?$")

# Priority order is the H-01 §4 order: SIMPLIFY_AQL -> GENERATE_HYPOTHESIS ->
# EXPLAIN_RELEVANCE -> RECOMMEND_FIELDS -> DRAFT_FIELD_MAPPING -> OBJECT_STATUS
# -> DRAFT_NOTE -> UNKNOWN.
_RULES: tuple[tuple[MatchedIntent, tuple[str, ...], tuple[re.Pattern[str], ...]], ...] = (
    (
        "SIMPLIFY_AQL",
        ("simplify_aql",),
        (
            re.compile(r"упрости(?:ть)?\b.*\baql"),
            re.compile(r"simplify\b.*\baql"),
            re.compile(r"перепиши\b.*\baql"),
            re.compile(r"перепиши\s+запрос"),
        ),
    ),
    (
        "GENERATE_HYPOTHESIS",
        ("generate_hypothesis",),
        (
            re.compile(r"сгенерируй\b.*\bгипотез"),
            re.compile(r"создай\b.*\bгипотез"),
            re.compile(r"generate\s+hypothes"),
            re.compile(r"построй\b.*\bгипотез"),
        ),
    ),
    (
        "EXPLAIN_RELEVANCE",
        ("explain_relevance",),
        (
            re.compile(r"почему\b.*relevance"),
            re.compile(r"relevance\s*[:=]?\s*(?:match|no[ _-]?match|unknown)"),
            re.compile(r"объясни\b.*релевантност"),
            re.compile(r"why\b.*relevance"),
        ),
    ),
    (
        "RECOMMEND_FIELDS",
        ("recommend_fields",),
        (
            re.compile(r"какие\s+поля"),
            re.compile(r"что\s+подойдет\s+под"),
            re.compile(r"какие\s+лог-?источники"),
            re.compile(r"recommend\s+fields"),
            re.compile(r"подбери\s+поля"),
        ),
    ),
    (
        "DRAFT_FIELD_MAPPING",
        ("draft_field_mapping",),
        (
            re.compile(r"предложи\s+поля"),
            re.compile(r"сопоставь\s+поля"),
            re.compile(r"field\s+mapping"),
            re.compile(r"маппинг\s+полей"),
        ),
    ),
    (
        "OBJECT_STATUS",
        ("object_status",),
        (
            re.compile(r"что\s+открыто"),
            re.compile(r"\bстатус"),
            re.compile(r"что\s+ждет"),
            re.compile(r"что\s+по\s+"),
            re.compile(r"что\s+можно\s+применить"),
            re.compile(r"покажи\s+артефакты"),
        ),
    ),
    (
        "DRAFT_NOTE",
        ("draft_note",),
        (
            re.compile(r"заметк"),
            re.compile(r"добавь\s+комментар"),
            re.compile(r"\bnote\s*:"),
        ),
    ),
)


@dataclass(frozen=True)
class IntentMatch:
    intent: Intent
    tools: tuple[str, ...]
    requested: MatchedIntent | None = None
    technique_id: str | None = None
    missing_context: str | None = None


def normalize(content: str) -> str:
    return " ".join(content.lower().replace("ё", "е").split())


def extract_technique(normalized: str) -> str | None:
    match = _TECHNIQUE_RE.search(normalized)
    if match is None:
        return None
    value = match.group(0).upper()
    return value if _TECHNIQUE_FULL.fullmatch(value) else None


def _missing_context(
    intent: MatchedIntent,
    context: CopilotContextRef,
    technique_id: str | None,
) -> str | None:
    kind = context.kind
    if intent == "SIMPLIFY_AQL":
        if kind == "HARNESS_RUN":
            return None
        return "нужен run (HARNESS_RUN) с черновиком AQL"
    if intent == "GENERATE_HYPOTHESIS":
        if kind == "REPORT":
            return None
        return "нужен отчёт (REPORT) с пином ревизии — откройте отчёт и нажмите «Спросить Copilot»"
    if intent == "EXPLAIN_RELEVANCE":
        if kind in ("REPORT", "HARNESS_RUN"):
            return None
        return "нужен отчёт (REPORT) или run (HARNESS_RUN) с пином отчёта"
    if intent == "RECOMMEND_FIELDS":
        if technique_id is not None or kind in ("REPORT", "HARNESS_RUN"):
            return None
        return "нужна техника (например, T1059.001) или откройте отчёт/run"
    if intent == "DRAFT_FIELD_MAPPING":
        if kind in ("FIELD_ONBOARDING", "HARNESS_RUN"):
            return None
        return "нужен объект онбординга полей (FIELD_ONBOARDING) или run (HARNESS_RUN)"
    if intent == "OBJECT_STATUS":
        if kind != "CLIENT":
            return None
        return "нужен объект: выберите отчёт, гипотезу, run или онбординг"
    return None


def classify(content: str, context: CopilotContextRef) -> IntentMatch:
    """Classify a message into one of 7 intents, NEEDS_CONTEXT or UNKNOWN."""
    normalized = normalize(content)
    technique_id = extract_technique(normalized)
    for intent, tools, patterns in _RULES:
        if not any(pattern.search(normalized) for pattern in patterns):
            continue
        missing = _missing_context(intent, context, technique_id)
        if missing is not None:
            return IntentMatch(
                intent="NEEDS_CONTEXT",
                tools=(),
                requested=intent,
                technique_id=technique_id,
                missing_context=missing,
            )
        return IntentMatch(intent=intent, tools=tools, technique_id=technique_id)
    return IntentMatch(intent="UNKNOWN", tools=())


__all__ = [
    "Intent",
    "IntentMatch",
    "MatchedIntent",
    "classify",
    "extract_technique",
    "normalize",
]
