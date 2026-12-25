# ruff: noqa: RUF001 - user-facing templates are Russian.
"""Deterministic Russian response templates for every Copilot intent."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.modules.copilot.contracts import MAX_ASSISTANT_CONTENT

_TRUNCATION_SUFFIX = "\n… (ответ усечён)"


def _fit_limit(text: str) -> str:
    if len(text) <= MAX_ASSISTANT_CONTENT:
        return text
    keep = MAX_ASSISTANT_CONTENT - len(_TRUNCATION_SUFFIX)
    return text[:keep] + _TRUNCATION_SUFFIX


INTENT_TEMPLATES: dict[str, str] = {
    "EXPLAIN_RELEVANCE": (
        "Relevance = **{outcome}** (правило {rule_version}).\n"
        "Факторы:\n{factors}\nИсточник: {source}."
    ),
    "RECOMMEND_FIELDS": (
        "Поля под {technique_id} из approved-инвентаря "
        "{inventory_revision_id}:\n{rows}"
    ),
    "SIMPLIFY_AQL": (
        "Черновик AQL: static-check {static_check} против inventory rev "
        "{inventory_revision_id}."
    ),
    "GENERATE_HYPOTHESIS": (
        "Запущен/уже существует run `{run_id}` "
        "(`REPORT_REVISION`, idempotency key `{idempotency_key}`). "
        "Статус: {status} · {stage}. Гипотеза {hypothesis_label} предложена в очередь H1 — "
        "решение за REVIEWER."
    ),
    "OBJECT_STATUS": "Статус объекта «{kind}»:\n{lines}",
    "DRAFT_FIELD_MAPPING": (
        "Подготовлен черновик маппинга по upload `{upload_id}` (лог-источник {log_source_type}, "
        "полей: {field_count}, PII помечены: {pii_count}). Apply (CUSTOMER_STEWARD) создаст "
        "предложение онбординга; решение — REVIEWER."
    ),
    "DRAFT_NOTE": (
        "Заметка к объекту {target_kind} `{target_id}` — карточка ниже; Apply запишет её "
        "от вашего имени (human) в журнал объекта."
    ),
}

UNKNOWN_TEMPLATE = (
    "Не понял запрос. В MVP я умею: объяснить relevance; подобрать поля под TTP; "
    "упростить AQL-черновик; сгенерировать гипотезу по отчёту; показать статус объекта; "
    "подготовить заметку. Свободного диалога с LLM нет."
)

_ICONS = {
    "MATCH": "✅",
    "NO_MATCH": "❌",
    "UNKNOWN": "❓",
    "NOT_APPLICABLE": "➖",
}


def template_for(intent: str) -> str:
    return INTENT_TEMPLATES[intent]


def unknown_response() -> str:
    return _fit_limit(UNKNOWN_TEMPLATE)


def needs_context_response(hint: str) -> str:
    return _fit_limit(f"Не хватает контекста: {hint.rstrip('.')}.")


def explain_relevance_response(
    *,
    outcome: str,
    rule_version: str,
    factors: Sequence[Mapping[str, object]],
    source: str,
) -> str:
    lines: list[str] = []
    unknown_names: list[str] = []
    for factor in factors:
        name = str(factor.get("factor", "—"))
        state = str(factor.get("state", "UNKNOWN"))
        explanation = str(factor.get("explanation", ""))
        icon = _ICONS.get(state, "•")
        suffix = f" — {explanation}" if explanation else ""
        evidence_field = factor.get("evidenceField")
        evidence_value = factor.get("evidenceValue")
        evidence = ""
        if evidence_field or evidence_value:
            evidence = f" [{evidence_field or '—'}={evidence_value or '—'}]"
        lines.append(f"- {icon} {state} · {name}{evidence}{suffix}")
        if state == "UNKNOWN":
            unknown_names.append(name)
    if not lines:
        lines.append("- факторов нет")
    parts = [f"Relevance = **{outcome}** (правило {rule_version})."]
    if outcome == "NO_MATCH":
        parts.append(
            "NO_MATCH возможен только при exhaustive applicability и NO_MATCH платформы — "
            "проверьте применимость факторов."
        )
    if outcome == "UNKNOWN" or unknown_names:
        listed = ", ".join(unknown_names) if unknown_names else "нет данных"
        parts.append(f"UNKNOWN-факторы: {listed}.")
    parts.append("Факторы:\n" + "\n".join(lines))
    parts.append(f"Источник: {source}.")
    return _fit_limit("\n".join(parts))


def recommend_fields_response(
    *,
    technique_id: str,
    inventory_revision_id: object,
    fields: Sequence[Mapping[str, object]],
) -> str:
    if not fields:
        return _fit_limit(f"В approved-инвентаре клиента нет полей под {technique_id}.")
    rows: list[str] = []
    for field in fields:
        name = field.get("name", "—")
        field_type = field.get("type", "—")
        source = field.get("logSourceType", field.get("logSourceTypes", "—"))
        status = field.get("status", "—")
        pii = "да" if field.get("pii") else "нет"
        rows.append(f"- {name} · {field_type} · {source} · {status} · PII: {pii}")
    return _fit_limit(
        f"Поля под {technique_id} из approved-инвентаря {inventory_revision_id}:\n"
        + "\n".join(rows)
    )


def simplify_aql_response(
    *,
    static_check: str,
    inventory_revision_id: object,
    errors: Sequence[str] = (),
) -> str:
    if static_check == "PASS":
        return _fit_limit(
            f"Черновик AQL упрощён и прошёл static-check (PASS) против inventory rev "
            f"{inventory_revision_id}; карточка ниже — Apply создаст новую PROPOSED-ревизию "
            "в run, исполнения нет."
        )
    details = "; ".join(errors) if errors else "ошибки не детализированы"
    return _fit_limit(
        f"AQL не прошёл static-check (FAIL) против inventory rev {inventory_revision_id}: "
        f"{details}. Черновик-предложение не создано, исполнения нет."
    )


def generate_hypothesis_response(
    *,
    run_id: object,
    status: str,
    stage: str,
    idempotency_key: str,
    hypothesis_label: str = "H-1",
) -> str:
    return _fit_limit(
        INTENT_TEMPLATES["GENERATE_HYPOTHESIS"].format(
            run_id=run_id,
            status=status,
            stage=stage,
            idempotency_key=idempotency_key,
            hypothesis_label=hypothesis_label,
        )
    )


def object_status_response(kind: str, lines: Sequence[str]) -> str:
    body = "\n".join(f"- {line}" for line in lines) if lines else "- нет данных"
    return _fit_limit(INTENT_TEMPLATES["OBJECT_STATUS"].format(kind=kind, lines=body))


def draft_field_mapping_response(
    *,
    upload_id: object,
    log_source_type: str,
    field_count: int,
    pii_count: int,
) -> str:
    return _fit_limit(
        INTENT_TEMPLATES["DRAFT_FIELD_MAPPING"].format(
            upload_id=upload_id,
            log_source_type=log_source_type,
            field_count=field_count,
            pii_count=pii_count,
        )
    )


def draft_note_response(*, target_kind: str, target_id: object) -> str:
    return _fit_limit(
        INTENT_TEMPLATES["DRAFT_NOTE"].format(
            target_kind=target_kind, target_id=target_id
        )
    )


def tool_denied_response(*, tool: str, verdict: str, reason: str) -> str:
    if verdict == "STOP":
        return _fit_limit(
            f"Остановлено (STOP): инструмент `{tool}` не выполнен — {reason}."
        )
    return _fit_limit(
        f"Инструмент `{tool}` недоступен (DENY): {reason}. Действие не выполнено."
    )


def with_agent_attribution(text: str, *, display_name: str, role: str) -> str:
    return _fit_limit(f"{text}\n\n— {display_name} · {role}")


__all__ = [
    "INTENT_TEMPLATES",
    "UNKNOWN_TEMPLATE",
    "draft_field_mapping_response",
    "draft_note_response",
    "explain_relevance_response",
    "generate_hypothesis_response",
    "needs_context_response",
    "object_status_response",
    "recommend_fields_response",
    "simplify_aql_response",
    "template_for",
    "tool_denied_response",
    "unknown_response",
    "with_agent_attribution",
]
