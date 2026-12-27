import type { ReactNode } from "react";

import { CopyValue } from "../../components/CopyValue";
import { ApprovalRequest } from "../../components/uistacks/approval-request";
import { Badge } from "../../components/uistacks/badge";
import { CodeBlock } from "../../components/uistacks/code-block";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../../components/ui/table";
import type { CopilotSuggestion, CopilotSuggestionTargetKind } from "./api";
import { applyRoleHint, formatCopilotDate, shortId, SUGGESTION_TARGET_LABELS } from "./labels";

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

function FactRows({ rows }: { readonly rows: readonly { label: string; value: ReactNode }[] }) {
  return (
    <dl className="m-0 grid gap-1.5 rounded-[14px] bg-bg px-3 py-2.5 text-[13px]">
      {rows.map((row) => (
        <div key={row.label} className="grid grid-cols-[104px_minmax(0,1fr)] gap-2">
          <dt className="text-fg-muted">{row.label}</dt>
          <dd className="m-0 min-w-0 break-words text-fg">{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function CheckBadge({ value }: { readonly value: string }) {
  const ok = value === "PASS";
  return (
    <Badge tone={ok ? "success" : "danger"} variant="soft" size="sm">
      static-check: {value || "—"}
    </Badge>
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
        <div className="flex min-w-0 flex-col gap-2">
          <FactRows
            rows={[
              { label: "Техника", value: <code>{asString(preview.techniqueId)}</code> },
              { label: "Лог-источник", value: asString(preview.logSourceType) },
              { label: "Заявление", value: asString(preview.statement) },
              {
                label: "Admiralty",
                value: `${asString(admiralty.reliability)} · достоверность ${asString(admiralty.credibility)}`,
              },
            ]}
          />
          {query && (
            <CodeBlock
              className="copilot-suggestion-aql"
              language="text"
              code={query}
              lineNumbers={false}
              copyLabel="Копировать"
              copiedLabel="Скопировано"
            />
          )}
          {staticCheck && <CheckBadge value={staticCheck} />}
        </div>
      );
    }
    case "HUNT_PLAN": {
      const plan = asObject(body.plan);
      const window = asObject(plan.window);
      const requirements = asArray(plan.requirements).map(asObject);
      const gaps = asArray(plan.telemetryGaps).map((gap) => asString(gap));
      return (
        <div className="flex min-w-0 flex-col gap-2">
          <FactRows
            rows={[
              { label: "Feasibility", value: asString(plan.feasibility) },
              {
                label: "Окно",
                value: `${asString(window.start)} — ${asString(window.end)}`,
              },
              { label: "Retention bound", value: asString(window.retentionBound) },
            ]}
          />
          <div className="text-[13px]">
            <strong>Требования</strong>
            <ul className="mt-1 flex list-disc flex-col gap-0.5 pl-5">
              {requirements.length === 0 ? (
                <li className="text-fg-muted">Требования не заданы.</li>
              ) : (
                requirements.map((item, index) => (
                  <li key={`${asString(item.code)}:${index}`}>
                    <code>{asString(item.code)}</code> — {asString(item.statement)}{" "}
                    <span className="text-fg-muted">({asString(item.status)})</span>
                  </li>
                ))
              )}
            </ul>
          </div>
          <div className="text-[13px]">
            <strong>Пробелы телеметрии</strong>
            <ul className="mt-1 flex list-disc flex-col gap-0.5 pl-5">
              {gaps.length === 0 ? (
                <li className="text-fg-muted">Пробелы не указаны.</li>
              ) : (
                gaps.map((gap, index) => <li key={`${gap}:${index}`}>{gap}</li>)
              )}
            </ul>
          </div>
        </div>
      );
    }
    case "QUERY_DRAFT": {
      const draft = asObject(body.draft);
      const query = asString(draft.query, "");
      const staticCheck = asString(draft.staticCheck);
      const mapping = asArray(draft.mapping).map(asObject);
      return (
        <div className="flex min-w-0 flex-col gap-2">
          {query && (
            <CodeBlock
              className="copilot-suggestion-aql"
              language="text"
              code={query}
              lineNumbers={false}
              copyLabel="Копировать"
              copiedLabel="Скопировано"
            />
          )}
          <div>
            <CheckBadge value={staticCheck} />
          </div>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Поле</TableHead>
                <TableHead>Источник маппинга</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {mapping.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={2} className="text-fg-muted">
                    Маппинг не сформирован.
                  </TableCell>
                </TableRow>
              ) : (
                mapping.map((item, index) => (
                  <TableRow key={`${asString(item.field)}:${index}`}>
                    <TableCell className="font-mono">{asString(item.field)}</TableCell>
                    <TableCell>{asString(item.source)}</TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      );
    }
    case "FIELD_MAPPING": {
      const fields = asArray(body.fields).map(asObject);
      return (
        <div className="flex min-w-0 flex-col gap-2">
          <FactRows rows={[{ label: "Лог-источник", value: asString(body.logSourceType) }]} />
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Поле</TableHead>
                <TableHead>Тип</TableHead>
                <TableHead>PII</TableHead>
                <TableHead>Пример</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {fields.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={4} className="text-fg-muted">
                    Поля не предложены.
                  </TableCell>
                </TableRow>
              ) : (
                fields.map((field, index) => (
                  <TableRow key={`${asString(field.name)}:${index}`}>
                    <TableCell className="font-mono">{asString(field.name)}</TableCell>
                    <TableCell className="font-mono">{asString(field.type)}</TableCell>
                    <TableCell>{field.pii === true ? "да" : "нет"}</TableCell>
                    <TableCell className="font-mono">{asString(field.example, "***")}</TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </div>
      );
    }
    case "REPORT_DRAFT": {
      const disclaimer = asString(body.disclaimer, "DRAFT · 0 доставок");
      const coverage = asObject(body.coverage);
      const rows: { label: string; value: ReactNode }[] = [
        { label: "Заголовок", value: asString(body.title) },
        { label: "Verdict", value: asString(body.verdict) },
        { label: "Секции", value: asString(body.sectionCount) },
      ];
      if (coverage.hits !== undefined) {
        rows.push({ label: "Hits", value: asString(coverage.hits) });
      }
      return (
        <div className="flex min-w-0 flex-col gap-2">
          <FactRows rows={rows} />
          <p className="m-0 text-[12px] text-fg-muted">{disclaimer}</p>
        </div>
      );
    }
    case "MEMORY_CANDIDATE":
      return (
        <FactRows
          rows={[
            { label: "Kind", value: asString(body.candidateKind) },
            { label: "Statement", value: asString(body.statement) },
            { label: "Retention", value: `${asString(body.retentionDays)} дней` },
          ]}
        />
      );
    case "NOTE":
      return (
        <div className="flex min-w-0 flex-col gap-2">
          <FactRows
            rows={[
              {
                label: "Цель",
                value: (
                  <>
                    {asString(body.targetKind)} · <code>{shortId(asString(body.targetId))}</code>
                  </>
                ),
              },
            ]}
          />
          <p className="m-0 text-[13px] leading-5 text-fg">{asString(body.text)}</p>
        </div>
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

/** 2–3 key facts rendered as the installed ApprovalRequest `details` block. */
function suggestionFacts(suggestion: CopilotSuggestion): { label: string; value: string; mono?: boolean }[] {
  const { body, targetKind } = suggestion;
  switch (targetKind) {
    case "HUNT_HYPOTHESIS": {
      const preview = asObject(body.preview);
      const admiralty = asObject(preview.admiralty);
      return [
        { label: "Техника", value: asString(preview.techniqueId), mono: true },
        { label: "Лог-источник", value: asString(preview.logSourceType) },
        {
          label: "Admiralty",
          value: `${asString(admiralty.reliability)} · достоверность ${asString(admiralty.credibility)}`,
        },
      ];
    }
    case "HUNT_PLAN": {
      const plan = asObject(body.plan);
      const window = asObject(plan.window);
      return [
        { label: "Feasibility", value: asString(plan.feasibility) },
        { label: "Окно", value: `${asString(window.start)} — ${asString(window.end)}` },
        { label: "Retention", value: asString(window.retentionBound) },
      ];
    }
    case "QUERY_DRAFT": {
      const draft = asObject(body.draft);
      return [
        { label: "Static-check", value: asString(draft.staticCheck), mono: true },
        { label: "Полей маппинга", value: String(asArray(draft.mapping).length) },
      ];
    }
    case "FIELD_MAPPING":
      return [
        { label: "Лог-источник", value: asString(body.logSourceType) },
        { label: "Полей", value: String(asArray(body.fields).length) },
      ];
    case "REPORT_DRAFT": {
      const coverage = asObject(body.coverage);
      const facts = [
        { label: "Вердикт", value: asString(body.verdict) },
        { label: "Секций", value: asString(body.sectionCount) },
      ];
      if (coverage.hits !== undefined) {
        facts.push({ label: "Hits", value: asString(coverage.hits) });
      }
      return facts;
    }
    case "MEMORY_CANDIDATE":
      return [
        { label: "Kind", value: asString(body.candidateKind) },
        { label: "Retention", value: `${asString(body.retentionDays)} дней` },
      ];
    case "NOTE":
      return [
        { label: "Цель", value: asString(body.targetKind) },
        { label: "Объект", value: shortId(asString(body.targetId)) },
      ];
    default:
      return [];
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
      <span
        className="inline-flex flex-wrap items-center gap-x-1 gap-y-0.5 text-[13px] font-medium text-fg"
        data-testid="copilot-suggestion-result"
      >
        Применено · {formatCopilotDate(suggestion.appliedAt)} ·{" "}
        <span className="font-mono" title={suggestion.appliedBy ?? undefined}>
          {shortId(suggestion.appliedBy)}
        </span>{" "}
        →{" "}
        {kind === "AUDIT_NOTE" ? (
          <span>Записано в журнал от вашего имени (human)</span>
        ) : link ? (
          <a
            className="copilot-result-link inline-flex min-h-6 items-center py-0.5 font-medium text-[var(--select-text)] underline underline-offset-2"
            href={link.href}
          >
            {link.label} · {kind}
          </a>
        ) : (
          <span>{kind || "—"}</span>
        )}
      </span>
    );
  }
  if (suggestion.status === "DISCARDED") {
    return (
      <span className="text-[13px] font-medium text-fg" data-testid="copilot-suggestion-result">
        Отклонено · {formatCopilotDate(suggestion.discardedAt)}
      </span>
    );
  }
  if (suggestion.status === "SUPERSEDED") {
    return (
      <span className="text-[13px] font-medium text-fg" data-testid="copilot-suggestion-result">
        Заменено новым предложением
      </span>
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

/**
 * Suggestion = installed UI Stacks ApprovalRequest. Apply/Deny are wired to the
 * existing Copilot mutations; body fields, AQL/table, static-check and digest
 * live inside a closed native disclosure with CodeBlock.
 */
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
  const facts = suggestionFacts(suggestion);
  const pending = suggestion.status === "PROPOSED";
  const approvalStatus = suggestion.status === "APPLIED"
    ? "approved"
    : suggestion.status === "DISCARDED" || suggestion.status === "SUPERSEDED"
      ? "denied"
      : "pending";
  const resultNode = <ResultLine suggestion={suggestion} />;

  return (
    <article
      className={`copilot-suggestion copilot-suggestion--${suggestion.targetKind.toLowerCase()} w-full min-w-0`}
      data-testid="copilot-suggestion"
      data-target-kind={suggestion.targetKind}
      data-status={suggestion.status}
    >
      <ApprovalRequest
        allowAlways={false}
        risk="low"
        riskLabelLow="Низкий риск"
        overline={targetLabel}
        title={summary.title}
        {...(summary.detail ? { description: summary.detail } : {})}
        details={facts}
        status={approvalStatus}
        showApprove={pending && canApply}
        showDeny={pending && canDiscard}
        approveLabel="Применить"
        denyLabel="Отклонить"
        busy={busy}
        onApprove={() => onApply?.(suggestion)}
        onDeny={() => onDiscard?.(suggestion)}
        resultLabels={{ approved: "Применено", denied: "Отклонено", rework: "На доработке" }}
        resultOverride={{ approved: resultNode, denied: resultNode }}
        testIds={{ approve: "copilot-apply", deny: "copilot-discard" }}
        className="max-w-none"
      >
        {pending && !canApply ? (
          <p
            className="m-0 text-[12px] text-fg-muted"
            data-testid="copilot-suggestion-hint"
          >
            Применить может {applyRoleHint(suggestion.targetKind)}
          </p>
        ) : null}

        <details
          className="tech-details mt-1 rounded-[14px] bg-bg px-3 py-2"
          data-testid="copilot-suggestion-details"
        >
          <summary>Детали предложения</summary>
          <div className="tech-details__body mt-2 flex flex-col gap-2">
            <SuggestionBody suggestion={suggestion} />
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-fg-muted">
              <span>Digest предложения</span>
              <CopyValue
                value={suggestion.contentDigest}
                label="digest предложения"
                display={shortId(suggestion.contentDigest)}
                testId="copilot-suggestion-digest"
              />
            </div>
          </div>
        </details>
      </ApprovalRequest>
    </article>
  );
}
