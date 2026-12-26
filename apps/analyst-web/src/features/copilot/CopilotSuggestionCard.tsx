import type { ReactNode } from "react";

import { CopyValue } from "../../components/CopyValue";
import { StatusBadge } from "../../components/StatusBadge";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { copilotSuggestionStatus } from "../../components/status";
import type { CopilotSuggestion, CopilotSuggestionTargetKind } from "./api";
import {
  applyRoleHint,
  formatCopilotDate,
  shortId,
  SUGGESTION_TARGET_LABELS,
} from "./labels";

type JsonObject = Record<string, unknown>;

function asObject(value: unknown): JsonObject {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as JsonObject)
    : {};
}

function asArray(value: unknown): readonly unknown[] {
  return Array.isArray(value) ? value : [];
}

function asString(value: unknown, fallback = "—"): string {
  if (typeof value === "string" && value.length > 0) {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return fallback;
}

function Kv({ label, children }: { readonly label: string; readonly children: ReactNode }) {
  return (
    <div className="copilot-kv__cell">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function SuggestionBody({ suggestion }: { readonly suggestion: CopilotSuggestion }) {
  const { body, targetKind } = suggestion;
  switch (targetKind) {
    case "HUNT_HYPOTHESIS": {
      const preview = asObject(body.preview);
      const admiralty = asObject(preview.admiralty);
      const aql = asObject(preview.aqlDraft);
      const query = asString(aql.query, "");
      const staticCheck = asString(aql.staticCheck, "");
      return (
        <>
          <dl className="copilot-kv">
            <Kv label="Техника">
              <code>{asString(preview.techniqueId)}</code>
            </Kv>
            <Kv label="Лог-источник">{asString(preview.logSourceType)}</Kv>
            <Kv label="Заявление">{asString(preview.statement)}</Kv>
            <Kv label="Admiralty">
              {asString(admiralty.reliability)} · достоверность{" "}
              {asString(admiralty.credibility)}
            </Kv>
          </dl>
          {query && <pre className="code-block copilot-suggestion-aql">{query}</pre>}
          {staticCheck && (
            <span
              className={
                staticCheck === "PASS" ? "pill pill--match" : "pill pill--no_match"
              }
            >
              static-check: {staticCheck}
            </span>
          )}
        </>
      );
    }
    case "HUNT_PLAN": {
      const plan = asObject(body.plan);
      const window = asObject(plan.window);
      const requirements = asArray(plan.requirements).map(asObject);
      const gaps = asArray(plan.telemetryGaps).map((gap) => asString(gap));
      return (
        <>
          <dl className="copilot-kv">
            <Kv label="Feasibility">{asString(plan.feasibility)}</Kv>
            <Kv label="Окно">
              {asString(window.start)} — {asString(window.end)}
            </Kv>
            <Kv label="Retention bound">{asString(window.retentionBound)}</Kv>
          </dl>
          <div>
            <strong>Требования</strong>
            <ul className="copilot-suggestion-list">
              {requirements.length === 0 ? (
                <li className="muted">Требования не заданы.</li>
              ) : (
                requirements.map((item, index) => (
                  <li key={`${asString(item.code)}:${index}`}>
                    <code>{asString(item.code)}</code> — {asString(item.statement)}{" "}
                    <span className="muted">({asString(item.status)})</span>
                  </li>
                ))
              )}
            </ul>
          </div>
          <div>
            <strong>Пробелы телеметрии</strong>
            <ul className="copilot-suggestion-list">
              {gaps.length === 0 ? (
                <li className="muted">Пробелы не указаны.</li>
              ) : (
                gaps.map((gap, index) => <li key={`${gap}:${index}`}>{gap}</li>)
              )}
            </ul>
          </div>
        </>
      );
    }
    case "QUERY_DRAFT": {
      const draft = asObject(body.draft);
      const query = asString(draft.query, "");
      const staticCheck = asString(draft.staticCheck);
      const mapping = asArray(draft.mapping).map(asObject);
      return (
        <>
          {query && <pre className="code-block copilot-suggestion-aql">{query}</pre>}
          <span
            className={
              staticCheck === "PASS" ? "pill pill--match" : "pill pill--no_match"
            }
          >
            static-check: {staticCheck}
          </span>
          <div className="table-scroll">
            <table className="hunt-table copilot-suggestion-table">
              <thead>
                <tr>
                  <th scope="col">Поле</th>
                  <th scope="col">Источник маппинга</th>
                </tr>
              </thead>
              <tbody>
                {mapping.length === 0 ? (
                  <tr>
                    <td colSpan={2} className="muted">
                      Маппинг не сформирован.
                    </td>
                  </tr>
                ) : (
                  mapping.map((item, index) => (
                    <tr key={`${asString(item.field)}:${index}`}>
                      <td className="mono">{asString(item.field)}</td>
                      <td>{asString(item.source)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </>
      );
    }
    case "FIELD_MAPPING": {
      const fields = asArray(body.fields).map(asObject);
      return (
        <>
          <dl className="copilot-kv">
            <Kv label="Лог-источник">{asString(body.logSourceType)}</Kv>
          </dl>
          <div className="table-scroll">
            <table className="hunt-table copilot-suggestion-table">
              <thead>
                <tr>
                  <th scope="col">Поле</th>
                  <th scope="col">Тип</th>
                  <th scope="col">PII</th>
                  <th scope="col">Пример</th>
                </tr>
              </thead>
              <tbody>
                {fields.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="muted">
                      Поля не предложены.
                    </td>
                  </tr>
                ) : (
                  fields.map((field, index) => (
                    <tr key={`${asString(field.name)}:${index}`}>
                      <td className="mono">{asString(field.name)}</td>
                      <td className="mono">{asString(field.type)}</td>
                      <td>{field.pii === true ? "да" : "нет"}</td>
                      <td className="mono">{asString(field.example, "***")}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </>
      );
    }
    case "REPORT_DRAFT": {
      const disclaimer = asString(body.disclaimer, "DRAFT · 0 доставок");
      const coverage = asObject(body.coverage);
      return (
        <>
          <dl className="copilot-kv">
            <Kv label="Заголовок">{asString(body.title)}</Kv>
            <Kv label="Verdict">{asString(body.verdict)}</Kv>
            <Kv label="Секции">{asString(body.sectionCount)}</Kv>
            {coverage.hits !== undefined && <Kv label="Hits">{asString(coverage.hits)}</Kv>}
          </dl>
          <p className="copilot-suggestion__disclaimer">{disclaimer}</p>
        </>
      );
    }
    case "MEMORY_CANDIDATE":
      return (
        <dl className="copilot-kv">
          <Kv label="Kind">{asString(body.candidateKind)}</Kv>
          <Kv label="Statement">{asString(body.statement)}</Kv>
          <Kv label="Retention">
            {asString(body.retentionDays)} дней
          </Kv>
        </dl>
      );
    case "NOTE":
      return (
        <>
          <dl className="copilot-kv">
            <Kv label="Цель">
              {asString(body.targetKind)} · <code>{shortId(asString(body.targetId))}</code>
            </Kv>
          </dl>
          <p className="copilot-suggestion-text">{asString(body.text)}</p>
        </>
      );
    default:
      return null;
  }
}

function suggestionSummary(suggestion: CopilotSuggestion): {
  readonly title: string;
  readonly detail: string | null;
} {
  const { body, targetKind } = suggestion;
  switch (targetKind) {
    case "HUNT_HYPOTHESIS": {
      const preview = asObject(body.preview);
      const technique = asString(preview.techniqueId, "");
      const logSource = asString(preview.logSourceType, "");
      const detail = [technique, logSource].filter((part) => part.length > 0).join(" · ");
      return {
        title: asString(preview.statement, technique || "Гипотеза охоты"),
        detail: detail || null,
      };
    }
    case "HUNT_PLAN": {
      const plan = asObject(body.plan);
      const window = asObject(plan.window);
      return {
        title: `План охоты · ${asString(plan.feasibility)}`,
        detail: `Окно: ${asString(window.start)} — ${asString(window.end)}`,
      };
    }
    case "QUERY_DRAFT": {
      const draft = asObject(body.draft);
      return {
        title: `Черновик AQL · static-check ${asString(draft.staticCheck)}`,
        detail: "Запрос и маппинг полей — в деталях предложения.",
      };
    }
    case "FIELD_MAPPING": {
      const fields = asArray(body.fields);
      return {
        title: `Маппинг полей · ${asString(body.logSourceType)}`,
        detail: `Полей: ${fields.length}`,
      };
    }
    case "REPORT_DRAFT":
      return {
        title: asString(body.title, "Черновик отчёта"),
        detail: `Вердикт: ${asString(body.verdict)} · секций: ${asString(body.sectionCount)}`,
      };
    case "MEMORY_CANDIDATE":
      return {
        title: asString(body.statement, "Кандидат в память"),
        detail: `${asString(body.candidateKind)} · ${asString(body.retentionDays)} дней`,
      };
    case "NOTE":
      return {
        title: `Заметка к объекту ${asString(body.targetKind)}`,
        detail: null,
      };
    default:
      return { title: targetKind, detail: null };
  }
}

type ResultLink = { readonly href: string; readonly label: string };

function resultLink(kind: string, resultRef: JsonObject): ResultLink | null {
  if (kind === "H1_QUEUE") {
    return { href: "/hunt-reviews", label: "Очередь H1" };
  }
  if (kind === "H3_QUEUE") {
    return { href: "/hunt-reviews", label: "Очередь H3" };
  }
  if (kind === "HARNESS_ARTIFACT") {
    const runId = asString(resultRef.runId, "");
    return runId
      ? { href: `/run?run=${encodeURIComponent(runId)}`, label: "Артефакт run" }
      : null;
  }
  if (kind === "ONBOARDING_FIELD_SUGGESTION") {
    return { href: "/onboarding", label: "Онбординг полей" };
  }
  return null;
}

function ResultLine({ suggestion }: { readonly suggestion: CopilotSuggestion }) {
  if (suggestion.status === "APPLIED") {
    const resultRef = asObject(suggestion.resultRef);
    const kind = asString(resultRef.kind, "");
    const link = resultLink(kind, resultRef);
    return (
      <p className="copilot-suggestion-result" data-testid="copilot-suggestion-result">
        Применено · {formatCopilotDate(suggestion.appliedAt)} ·{" "}
        <span className="mono" title={suggestion.appliedBy ?? undefined}>
          {shortId(suggestion.appliedBy)}
        </span>{" "}
        →{" "}
        {kind === "AUDIT_NOTE" ? (
          <span>Записано в журнал от вашего имени (human)</span>
        ) : link ? (
          <a className="copilot-result-link" href={link.href}>
            {link.label} · {kind}
          </a>
        ) : (
          <span>{kind || "—"}</span>
        )}
      </p>
    );
  }
  if (suggestion.status === "DISCARDED") {
    return (
      <p className="copilot-suggestion-result" data-testid="copilot-suggestion-result">
        Отклонено · {formatCopilotDate(suggestion.discardedAt)}
      </p>
    );
  }
  if (suggestion.status === "SUPERSEDED") {
    return (
      <p className="copilot-suggestion-result" data-testid="copilot-suggestion-result">
        Заменено новым предложением
      </p>
    );
  }
  return null;
}

export type CopilotSuggestionCardProps = {
  readonly suggestion: CopilotSuggestion;
  readonly busy?: boolean | undefined;
  readonly onApply?: ((suggestion: CopilotSuggestion) => void) | undefined;
  readonly onDiscard?: ((suggestion: CopilotSuggestion) => void) | undefined;
};

export function CopilotSuggestionCard({
  suggestion,
  busy = false,
  onApply,
  onDiscard,
}: CopilotSuggestionCardProps) {
  const actions = suggestion.availableActions ?? [];
  const canApply = actions.includes("APPLY");
  const canDiscard = actions.includes("DISCARD");
  const targetLabel: string =
    SUGGESTION_TARGET_LABELS[suggestion.targetKind as CopilotSuggestionTargetKind] ??
    suggestion.targetKind;
  const summary = suggestionSummary(suggestion);
  return (
    <article
      className={`copilot-suggestion copilot-suggestion--${suggestion.targetKind.toLowerCase()}`}
      data-testid="copilot-suggestion"
      data-target-kind={suggestion.targetKind}
      data-status={suggestion.status}
    >
      <header className="copilot-suggestion__head">
        <div className="row copilot-suggestion__pills">
          <span className="secondary-chip copilot-suggestion__kind">{targetLabel}</span>
          <StatusBadge spec={copilotSuggestionStatus(suggestion.status)} />
        </div>
      </header>

      <div className="copilot-suggestion__summary">
        <p className="copilot-suggestion__title">{summary.title}</p>
        {summary.detail ? (
          <p className="copilot-suggestion__detail muted">{summary.detail}</p>
        ) : null}
      </div>

      <ResultLine suggestion={suggestion} />

      {(canApply || canDiscard) && (
        <div className="row copilot-suggestion__actions">
          {canApply && (
            <button
              type="button"
              className="primary"
              data-testid="copilot-apply"
              disabled={busy}
              onClick={() => onApply?.(suggestion)}
            >
              {busy ? "Применение…" : "Применить"}
            </button>
          )}
          {canDiscard && (
            <button
              type="button"
              className="secondary copilot-suggestion__discard"
              data-testid="copilot-discard"
              disabled={busy}
              onClick={() => onDiscard?.(suggestion)}
            >
              Отклонить
            </button>
          )}
        </div>
      )}

      {suggestion.status === "PROPOSED" && !canApply && (
        <p className="muted copilot-suggestion__hint" data-testid="copilot-suggestion-hint">
          Применить может {applyRoleHint(suggestion.targetKind)}
        </p>
      )}

      <TechnicalDetails summary="Детали предложения" testId="copilot-suggestion-details">
        <SuggestionBody suggestion={suggestion} />
        <div className="copilot-suggestion-digest-row">
          <span className="muted">Digest предложения</span>
          <CopyValue
            value={suggestion.contentDigest}
            label="digest предложения"
            display={shortId(suggestion.contentDigest)}
            testId="copilot-suggestion-digest"
          />
        </div>
      </TechnicalDetails>
    </article>
  );
}
