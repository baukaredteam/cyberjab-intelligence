import { Fragment, useEffect, useRef, useState, type RefObject } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  editHypothesis,
  fetchHistory,
  startAnalysis,
  submitHypothesis,
  type Analysis,
  type HistoryEntry,
} from "../api/analysis";
import { createProductDraft, type Product } from "../api/review";
import {
  createIntelNotification,
  describeError,
  type IntelNotificationOut,
} from "../api/deliverables";
import {
  useFeed,
  useIntelligenceDetail,
  useMatchDetail,
  useNeedsContext,
  useOverrideMatch,
  useReassessMatch,
} from "../api/hooks";
import {
  ApiError,
  type IntelligenceItem,
  type MatchDetail,
  type RequestContext,
} from "../api/client";
import {
  EmptyState,
  ErrorBanner,
  LoadingState,
} from "../components/states";
import { Badge } from "../components/uistacks/badge";
import { Button } from "../components/uistacks/button";
import { EmptyState as UiEmptyState } from "../components/uistacks/empty-state";
import { FilterChips } from "../components/uistacks/filter-chips";
import { SearchInput } from "../components/uistacks/search-input";
import { StatusIcon } from "../components/uistacks/status-icon";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";
import { CopilotEntryButton } from "../features/copilot/CopilotEntryButton";
import type { CopilotEntryContext } from "../features/copilot/api";
import { fetchReportRunContext } from "../features/harness/api";
import { OverrideDialog } from "../features/intelligence/OverrideDialog";
import { ReassessmentBadge } from "../features/intelligence/ReassessmentBadge";
import { SearchPanel } from "../features/search/SearchPanel";
import { useWorkspace } from "../workspace";

/** /intelligence?q= accepts at most 200 characters (longer returns 422). */
const MAX_SEARCH_LENGTH = 200;

type Tab = "overview" | "analysis" | "evidence" | "history";

const DECISION_ROLES: readonly string[] = ["ANALYST", "CUSTOMER_STEWARD", "REVIEWER"];

const TABS: { key: Tab; label: string }[] = [
  { key: "overview", label: "Обзор" },
  { key: "analysis", label: "Анализ" },
  { key: "evidence", label: "Доказательства" },
  { key: "history", label: "История" },
];

const ROUTE_LABEL: Record<string, string> = {
  START_ANALYSIS: "Начать анализ",
  NEEDS_CONTEXT: "Требует контекста",
  ARCHIVE: "В архив",
};

function outcomeLabel(outcome: string): string {
  return outcome === "MATCH" ? "Соответствие" : outcome === "UNKNOWN" ? "Неизвестно" : "Не соответствует";
}

function WhyRelevantPanel({
  reportId,
  customerId,
  context,
}: {
  readonly reportId: string;
  readonly customerId: string | null;
  readonly context: { readonly identity: string; readonly devEmail: string };
}) {
  // Existing match-detail endpoint; the hook only mounts after the row is expanded,
  // so opening /intelligence issues no per-report detail requests.
  const match = useMatchDetail(reportId, customerId, context);
  if (match.isPending) {
    return <span className="text-[12px] text-fg-muted">Загрузка факторов релевантности…</span>;
  }
  if (match.isError) {
    return <ErrorBanner error={match.error} />;
  }
  const factors = (match.data?.factors ?? []).slice(0, 3);
  if (factors.length === 0) {
    return <span className="text-[12px] text-fg-muted">Факторы релевантности не рассчитаны.</span>;
  }
  return (
    <ul
      className="intel-why-list m-0 flex list-none flex-col gap-1.5 p-0"
      data-testid="relevance-reason-inline"
    >
      {factors.map((factor) => {
        const state = factor.state.toUpperCase();
        const tone = state === "MATCH" ? "success" : state === "NO_MATCH" ? "danger" : "warning";
        return (
          <li
            key={factor.factor}
            className="flex min-w-0 flex-wrap items-start gap-x-2 gap-y-0.5 text-[12px] leading-4"
          >
            <Badge tone={tone} variant="soft" size="sm">
              {factor.state}
            </Badge>
            <strong className="text-fg">{factor.factor}</strong>
            <span className="min-w-0 text-fg-muted">{factor.explanation}</span>
            <span className="text-fg-subtle">
              {factor.evidence_field}: {factor.evidence_value}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function IntelTable({
  items,
  reportId,
  customerId,
  context,
  expandedWhy,
  onToggleWhy,
  onSelect,
  listTestId = "intel-list",
}: {
  readonly items: readonly IntelligenceItem[];
  readonly reportId: string | undefined;
  readonly customerId: string | null;
  readonly context: { readonly identity: string; readonly devEmail: string };
  readonly expandedWhy: string | null;
  readonly onToggleWhy: (reportId: string) => void;
  readonly onSelect: (item: IntelligenceItem) => void;
  readonly listTestId?: string | undefined;
}) {
  return (
    <Table className="block w-full table-fixed text-[13px] md:table">
      <TableHeader className="hidden md:table-header-group">
        <TableRow className="border-[var(--line)] hover:bg-transparent">
          <TableHead className="h-8 text-[12px] font-medium text-fg-muted">Отчёт</TableHead>
          <TableHead className="h-8 w-[150px] text-[12px] font-medium text-fg-muted">
            Статус
          </TableHead>
          <TableHead className="h-8 w-[210px] text-[12px] font-medium text-fg-muted">
            Почему релевантно
          </TableHead>
          <TableHead className="h-8 w-[110px] text-right text-[12px] font-medium text-fg-muted">
            Действия
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody className="block md:table-row-group" data-testid={listTestId}>
        {items.map((item) => {
          const active = item.report_id === reportId;
          const expanded = expandedWhy === item.report_id;
          const unknown = item.outcome === "UNKNOWN";
          return (
            <Fragment key={item.report_id}>
              <TableRow
                data-testid="intel-card"
                data-outcome={item.outcome}
                data-report-id={item.report_id}
                onClick={() => onSelect(item)}
                className={`intel-row group grid cursor-pointer grid-cols-1 gap-1.5 border-b border-[var(--line)] px-1 py-3 transition-colors md:table-row md:px-2 ${
                  active
                    ? "!bg-[var(--select-soft)]"
                    : "hover:!bg-[var(--fill-muted)]"
                }`}
              >
                <TableCell className="block min-w-0 p-0 align-top md:table-cell md:py-2 md:pr-4">
                  <button
                    type="button"
                    className="block w-full rounded-[8px] border-0 bg-transparent p-0 text-left outline-none focus-visible:ring-2 focus-visible:ring-[var(--select)] focus-visible:ring-offset-2"
                    onClick={(event) => {
                      event.stopPropagation();
                      onSelect(item);
                    }}
                  >
                    <span className="block break-words whitespace-normal text-[15px] font-semibold leading-5 tracking-[-0.012em] text-fg">
                      {item.title}
                    </span>
                    <span className="mt-0.5 line-clamp-1 block break-words whitespace-normal text-[12px] leading-4 text-fg-muted">
                      {item.summary}
                    </span>
                  </button>
                </TableCell>
                <TableCell className="block p-0 align-top md:table-cell md:py-2 md:pr-3">
                  <span className="inline-flex items-center gap-1.5">
                    <StatusIcon
                      status={unknown ? "todo" : "done"}
                      size={16}
                      label={outcomeLabel(item.outcome)}
                      className="shrink-0"
                    />
                    <Badge
                      tone={unknown ? "warning" : "success"}
                      variant="soft"
                      size="md"
                    >
                      {outcomeLabel(item.outcome)}
                    </Badge>
                  </span>
                </TableCell>
                <TableCell className="block p-0 align-top md:table-cell md:py-2 md:pr-2">
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    className="intel-why-toggle !h-7 !px-2 !text-[12px]"
                    data-testid="intel-why-toggle"
                    aria-expanded={expanded}
                    aria-controls={`intel-why-${item.report_id}`}
                    onClick={(event) => {
                      event.stopPropagation();
                      onToggleWhy(item.report_id);
                    }}
                  >
                    {expanded ? "Скрыть" : "Почему релевантно"}
                  </Button>
                </TableCell>
                <TableCell className="block p-0 text-left align-top md:table-cell md:py-2 md:text-right">
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    className="intel-analyze !h-7 !px-2 !text-[12px]"
                    data-testid="intel-analyze"
                    onClick={(event) => {
                      event.stopPropagation();
                      onSelect(item);
                    }}
                  >
                    Разобрать
                  </Button>
                </TableCell>
              </TableRow>
              {expanded ? (
                <TableRow
                  id={`intel-why-${item.report_id}`}
                  className="intel-why-row block border-b border-[var(--line)] bg-bg hover:bg-bg md:table-row"
                  data-testid="intel-why-row"
                >
                  <TableCell colSpan={4} className="block px-2 py-2 md:table-cell">
                    <WhyRelevantPanel
                      reportId={item.report_id}
                      customerId={customerId}
                      context={context}
                    />
                  </TableCell>
                </TableRow>
              ) : null}
            </Fragment>
          );
        })}
      </TableBody>
    </Table>
  );
}

function FactorList({ match }: { match: MatchDetail }) {
  return (
    <ul className="factors" data-testid="relevance-reason">
      {match.factors.map((factor) => (
        <li key={factor.factor} className="factor">
          <span className={`pill pill--${factor.state.toLowerCase()}`}>{factor.state}</span>
          <div>
            <strong>{factor.factor}</strong>
            <p>{factor.explanation}</p>
            <small>
              {factor.evidence_field}: {factor.evidence_value}
            </small>
          </div>
        </li>
      ))}
    </ul>
  );
}

function AnalysisPanel({
  match,
  item,
  analysis,
  setAnalysis,
  canStart,
}: {
  match: MatchDetail;
  item: IntelligenceItem;
  analysis: Analysis | null;
  setAnalysis: (analysis: Analysis) => void;
  canStart: boolean;
}) {
  const { identity, devEmail } = useWorkspace();
  const context = { identity, devEmail };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({
    statement: "",
    rationale: "",
    alternatives: "",
    criteria: "",
  });

  useEffect(() => {
    if (analysis) {
      const revision = analysis.hypothesis.current_revision;
      setForm({
        statement: revision.statement,
        rationale: revision.rationale,
        alternatives: revision.alternatives,
        criteria: revision.criteria,
      });
    }
  }, [analysis]);

    const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const created = await startAnalysis(context, {
        match_revision_id: match.revision_id,
        title: item.title,
        statement: match.prepared_card.hypothesis_brief.statement,
        rationale: match.prepared_card.hypothesis_brief.rationale,
      });
      setAnalysis(created);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  const isDirty = (current: Analysis): boolean => {
    const revision = current.hypothesis.current_revision;
    return (
      revision.statement !== form.statement ||
      revision.rationale !== form.rationale ||
      revision.alternatives !== form.alternatives ||
      revision.criteria !== form.criteria
    );
  };

  const save = async () => {
    if (!analysis) return;
    setBusy(true);
    setError(null);
    try {
      setAnalysis(
        await editHypothesis(context, analysis.id, {
          expected_revision: analysis.hypothesis.current_revision.revision_no,
          ...form,
        }),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  const submit = async () => {
    if (!analysis) return;
    setBusy(true);
    setError(null);
    try {
      let current = analysis;
      if (isDirty(current)) {
        current = await editHypothesis(context, analysis.id, {
          expected_revision: current.hypothesis.current_revision.revision_no,
          ...form,
        });
        setAnalysis(current);
      }
      setAnalysis(
        await submitHypothesis(
          context,
          current.id,
          current.hypothesis.current_revision.revision_no,
        ),
      );
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  if (!analysis) {
    return (
      <>
        <p className="muted">
          Анализ начнётся из точной ревизии отчёта, профиля и match-ревизии, показанных
          в этом разборе.
        </p>
        <button type="button" data-testid="analysis-start" className="primary" onClick={start}
          disabled={busy || !canStart}
          title={canStart ? undefined : "Анализ доступен только для маршрута START_ANALYSIS"}>
          Начать анализ
        </button>
        {error && <ErrorBanner error={new Error(error)} />}
      </>
    );
  }

  const revision = analysis.hypothesis.current_revision;
  const editable = analysis.hypothesis.status === "DRAFT";
  return (
    <>
      <div className="row spread">
        <span
          className={`pill pill--${analysis.hypothesis.status === "UNDER_REVIEW" ? "unknown" : "match"}`}
          data-testid="hypothesis-status"
        >
          {analysis.hypothesis.status}
        </span>
        <small className="mono" data-testid="hypothesis-revision">
          ревизия {revision.revision_no}
        </small>
      </div>
      <label className="field">
        Формулировка
        <textarea
          data-testid="hypothesis-editor"
          value={form.statement}
          readOnly={!editable}
          onChange={(event) => setForm({ ...form, statement: event.target.value })}
        />
      </label>
      <label className="field">
        Обоснование
        <textarea
          value={form.rationale}
          readOnly={!editable}
          onChange={(event) => setForm({ ...form, rationale: event.target.value })}
        />
      </label>
      <label className="field">
        Альтернативы
        <textarea
          value={form.alternatives}
          readOnly={!editable}
          onChange={(event) => setForm({ ...form, alternatives: event.target.value })}
        />
      </label>
      <label className="field">
        Критерии проверки
        <textarea
          value={form.criteria}
          readOnly={!editable}
          onChange={(event) => setForm({ ...form, criteria: event.target.value })}
        />
      </label>
      {error && <ErrorBanner error={new Error(error)} />}
      <div className="row">
        <button
          type="button"
          data-testid="hypothesis-save"
          onClick={save}
          disabled={busy || !editable}
        >
          Сохранить ревизию
        </button>
        <button
          type="button"
          data-testid="hypothesis-submit"
          className="primary"
          onClick={submit}
          disabled={busy || !editable}
        >
          Передать на ревью
        </button>
      </div>
    </>
  );
}

function HistoryPanel({ analysis }: { analysis: Analysis | null }) {
  const { identity, devEmail } = useWorkspace();
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!analysis) {
      setEntries(null);
      return;
    }
    let cancelled = false;
    fetchHistory({ devEmail }, analysis.id)
      .then((rows) => {
        if (!cancelled) setEntries(rows);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Ошибка");
      });
    return () => {
      cancelled = true;
    };
  }, [analysis, identity, devEmail]);

  if (!analysis) {
    return <EmptyState title="История появится после старта анализа" />;
  }
  if (error) {
    return <ErrorBanner error={new Error(error)} />;
  }
  if (!entries) {
    return <LoadingState />;
  }
  return (
    <ul className="history">
      {entries.map((entry) => (
        <li key={entry.id}>
          <strong>{entry.action}</strong>
          <small>
            {new Date(entry.occurred_at).toLocaleString()} · {entry.actor_email ?? "system"} ·{" "}
            {entry.correlation_id}
          </small>
        </li>
      ))}
    </ul>
  );
}

function ProductDraftForm({ analysisId }: { analysisId: string }) {
  const { devEmail } = useWorkspace();
  const [title, setTitle] = useState("Уведомление по утверждённой гипотезе");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<Product | null>(null);

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      setCreated(await createProductDraft({ devEmail }, analysisId, title, body));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <h3>Черновик уведомления</h3>
      <label className="field">
        Заголовок
        <textarea
          data-testid="product-draft-title"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
      </label>
      <label className="field">
        Текст
        <textarea
          data-testid="product-draft-body"
          value={body}
          onChange={(event) => setBody(event.target.value)}
        />
      </label>
      {error && <ErrorBanner error={new Error(error)} />}
      {created && (
        <p className="muted" data-testid="product-draft-result">
          Создан черновик ревизии {created.current_revision.revision_no}. Отправка недоступна.
        </p>
      )}
      <button
        type="button"
        data-testid="product-draft-create"
        className="primary"
        disabled={busy || title.trim().length === 0 || body.trim().length === 0}
        onClick={create}
      >
        Создать черновик
      </button>
    </>
  );
}

export function initialNotificationTitle(title: string): string {
  return title.slice(0, 300);
}

export function notificationMatchKey(
  match: Pick<MatchDetail, "match_id" | "revision_id">,
): string {
  return `${match.match_id}:${match.revision_id}`;
}

export type SubmitIntelNotificationParams = {
  readonly create?: typeof createIntelNotification | undefined;
  readonly context: RequestContext;
  readonly customerId: string;
  readonly match: Pick<MatchDetail, "revision_id">;
  readonly fields: { readonly title: string; readonly body: string };
};

export type SubmitIntelNotificationResult =
  | { readonly ok: true; readonly notification: IntelNotificationOut }
  | { readonly ok: false; readonly error: ApiError };

export async function submitIntelNotification(
  params: SubmitIntelNotificationParams,
): Promise<SubmitIntelNotificationResult> {
  const title = params.fields.title.slice(0, 300);
  const body = params.fields.body.slice(0, 20000);
  if (title.trim() === "" || body.trim() === "") {
    return {
      ok: false,
      error: new ApiError(
        0,
        "VALIDATION",
        "Заполни заголовок и текст уведомления",
      ),
    };
  }
  try {
    const create = params.create ?? createIntelNotification;
    const notification = await create(params.context, params.customerId, {
      match_revision_id: params.match.revision_id,
      title,
      body,
    });
    return { ok: true, notification };
  } catch (cause: unknown) {
    return {
      ok: false,
      error: describeError(cause, "Ошибка создания уведомления"),
    };
  }
}

export type IntelNotificationFormViewProps = {
  readonly outcome: string;
  readonly title: string;
  readonly body: string;
  readonly busy: boolean;
  readonly error: ApiError | null;
  readonly created: IntelNotificationOut | null;
  readonly onTitleChange: (value: string) => void;
  readonly onBodyChange: (value: string) => void;
  readonly onSubmit: () => void;
};

export function IntelNotificationFormView({
  outcome,
  title,
  body,
  busy,
  error,
  created,
  onTitleChange,
  onBodyChange,
  onSubmit,
}: IntelNotificationFormViewProps) {
  return (
    <form
      className="intel-notification"
      data-testid="intel-notification-form"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <p className="muted" data-testid="intel-notification-outcome">
        Итог матча: {outcome}
      </p>
      <label className="field">
        Заголовок
        <input
          type="text"
          data-testid="intel-notification-title"
          maxLength={300}
          value={title}
          onChange={(event) => onTitleChange(event.target.value)}
        />
      </label>
      <label className="field">
        Текст уведомления
        <textarea
          data-testid="intel-notification-body"
          maxLength={20000}
          value={body}
          onChange={(event) => onBodyChange(event.target.value)}
        />
      </label>
      {error && (
        <div data-testid="intel-notification-error">
          <ErrorBanner error={error} />
        </div>
      )}
      {created && (
        <div
          className="notice intel-notification__result"
          data-testid="intel-notification-result"
        >
          <p>
            Черновик уведомления создан/обновлён, ревизия{" "}
            {created.current_revision.revision_no}
          </p>
          <Link
            to="/reports"
            className="button-link"
            data-testid="intel-notification-open-reports"
          >
            Открыть в Отчётах
          </Link>
        </div>
      )}
      <button
        type="submit"
        className="primary"
        data-testid="intel-notification-create"
        disabled={busy || title.trim().length === 0 || body.trim().length === 0}
      >
        {busy ? "Создание…" : "Создать черновик"}
      </button>
    </form>
  );
}

export type IntelNotificationFormProps = {
  readonly match: MatchDetail;
  readonly item: Pick<IntelligenceItem, "title">;
  readonly customerId: string;
  readonly devEmail?: string | undefined;
  readonly create?: typeof createIntelNotification | undefined;
};

export function IntelNotificationForm({
  match,
  item,
  customerId,
  devEmail,
  create,
}: IntelNotificationFormProps) {
  const [title, setTitle] = useState(() => initialNotificationTitle(item.title));
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [created, setCreated] = useState<IntelNotificationOut | null>(null);

  const submit = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setCreated(null);
    const outcome = await submitIntelNotification({
      create,
      context: devEmail ? { devEmail } : {},
      customerId,
      match,
      fields: { title, body },
    });
    if (outcome.ok) {
      setCreated(outcome.notification);
    } else {
      setError(outcome.error);
    }
    setBusy(false);
  };

  return (
    <IntelNotificationFormView
      outcome={match.outcome}
      title={title}
      body={body}
      busy={busy}
      error={error}
      created={created}
      onTitleChange={setTitle}
      onBodyChange={setBody}
      onSubmit={() => {
        void submit();
      }}
    />
  );
}

export function IntelNotificationPanel({
  match,
  item,
  customerId,
}: {
  readonly match: MatchDetail;
  readonly item: IntelligenceItem;
  readonly customerId: string;
}) {
  const { devEmail } = useWorkspace();
  const [open, setOpen] = useState(false);
  const matchKey = notificationMatchKey(match);

  useEffect(() => {
    setOpen(false);
  }, [matchKey]);

  if (!open) {
    return (
      <div className="intel-notification-entry">
        <button
          type="button"
          data-testid="intel-notification-open"
          onClick={() => setOpen(true)}
        >
          Черновик уведомления
        </button>
        <span className="muted">
          Уведомление из разведданных по эффективной ревизии матча — без гипотезы и анализа.
        </span>
      </div>
    );
  }

  return (
    <IntelNotificationForm
      key={matchKey}
      match={match}
      item={item}
      customerId={customerId}
      devEmail={devEmail}
    />
  );
}

export function DrawerContent({
  match,
  item,
  tab,
  analysis,
  setAnalysis,
}: {
  match: MatchDetail;
  item: IntelligenceItem;
  tab: Tab;
  analysis: Analysis | null;
  setAnalysis: (analysis: Analysis) => void;
}) {
  const { customerId, identity, devEmail, roles } = useWorkspace();
  const reassess = useReassessMatch({ identity, devEmail });
  const override = useOverrideMatch({ identity, devEmail });
  const [overrideOpen, setOverrideOpen] = useState(false);
  const canDecide = roles.some((role) => DECISION_ROLES.includes(role));
  const canReassess = Boolean(customerId) && canDecide;
  const card = match.prepared_card;
  switch (tab) {
    case "overview":
      return (
        <>
          <ReassessmentBadge
            required={match.reassessment_required}
            revisionNo={match.head_revision_no}
            canReassess={canReassess}
            busy={reassess.isPending}
            overrideStale={match.override_stale}
            onReassess={() => {
              if (!customerId) return;
              reassess.mutate({
                customerId,
                matchId: match.match_id,
                expectedRevision: match.head_revision_no,
              });
            }}
          />
          {reassess.isError && <ErrorBanner error={reassess.error} />}
          {match.override_stale && !match.reassessment_required && (
            <div className="reassessment" data-testid="override-stale-notice">
              <div>
                <strong>Человеческое решение устарело</strong>
                <p className="muted">
                  Контекст изменился после вашего решения. Проверьте факторы и
                  подтвердите вывод заново.
                </p>
              </div>
            </div>
          )}
          {canDecide && (
            <div className="row">
              <button
                type="button"
                data-testid="override-open"
                onClick={() => setOverrideOpen(true)}
              >
                {match.actor === "human" || match.override_stale
                  ? "Подтвердить решение заново"
                  : "Изменить решение"}
              </button>
              <span className="muted">
                Решение человека фиксируется с обоснованием и не перезаписывается пересчётом.
              </span>
            </div>
          )}
          <OverrideDialog
            open={overrideOpen}
            currentOutcome={match.outcome}
            stale={match.override_stale}
            busy={override.isPending}
            error={override.error}
            onCancel={() => setOverrideOpen(false)}
            onSubmit={(outcome, rationale) => {
              if (!customerId) return;
              override.mutate(
                {
                  customerId,
                  matchId: match.match_id,
                  expectedRevision: match.head_revision_no,
                  outcome,
                  rationale,
                },
                { onSuccess: () => setOverrideOpen(false) },
              );
            }}
          />
          {customerId && (
            <IntelNotificationPanel match={match} item={item} customerId={customerId} />
          )}
          <p className="muted">{item.summary}</p>
          <h3>Объяснение релевантности</h3>
          <FactorList match={match} />
          <h3>Гипотеза</h3>
          <p>{card.hypothesis_brief.statement}</p>
          <p className="muted">{card.hypothesis_brief.rationale}</p>
          <h3>Ограничения</h3>
          <ul className="limitations">
            {card.limitations.map((limitation) => (
              <li key={limitation}>{limitation}</li>
            ))}
          </ul>
        </>
      );
    case "analysis":
      return (
        <>
          <h3>Подготовленный маршрут</h3>
          <p>Рекомендация: {ROUTE_LABEL[card.recommended_route] ?? card.recommended_route}</p>
          <AnalysisPanel
            match={match}
            item={item}
            analysis={analysis}
            setAnalysis={setAnalysis}
            canStart={card.recommended_route === "START_ANALYSIS"}
          />
          {analysis?.hypothesis.status === "APPROVED" && (
            <ProductDraftForm analysisId={analysis.id} />
          )}
          <h3>Альтернативы</h3>
          <ul className="limitations">
            {card.hypothesis_brief.alternatives.map((alternative) => (
              <li key={alternative}>{alternative}</li>
            ))}
          </ul>
        </>
      );
    case "evidence":
      return (
        <>
          <h3>Указатели на доказательства</h3>
          <ul className="limitations">
            {card.evidence_pointers.map((pointer) => (
              <li key={`${pointer.source}-${pointer.field}`}>
                <strong>{pointer.source}</strong> · {pointer.field}: {pointer.value}
              </li>
            ))}
          </ul>
          <p className="muted">
            Наличие технологии не подтверждает применимость уязвимости; ограничения сохранены.
          </p>
        </>
      );
    case "history":
      return <HistoryPanel analysis={analysis} />;
  }
}

export type DetailDrawerHeadProps = {
  readonly title: string;
  readonly context: CopilotEntryContext | null;
  readonly resolveContext?: (() => Promise<CopilotEntryContext>) | undefined;
  readonly contextReady?: boolean | undefined;
  readonly onClose: () => void;
  readonly closeRef?: RefObject<HTMLButtonElement | null>;
};

export function DetailDrawerHead({
  title,
  context,
  resolveContext,
  contextReady,
  onClose,
  closeRef,
}: DetailDrawerHeadProps) {
  return (
    <header className="drawer__head">
      <div>
        <small>Разбор материала</small>
        <h2>{title}</h2>
      </div>
      <div className="row drawer__head-actions">
        <CopilotEntryButton
          context={context}
          contextKind="REPORT"
          resolveContext={resolveContext}
          contextReady={contextReady}
          title={`Отчёт: ${title}`}
          wrapperTestId="copilot-ask-report"
        />
        <button
          type="button"
          className="ghost"
          onClick={onClose}
          aria-label="Закрыть разбор"
          ref={closeRef}
        >
          ✕
        </button>
      </div>
    </header>
  );
}

function DetailDrawer() {
  const { reportId } = useParams();
  const navigate = useNavigate();
  const { customerId, identity, devEmail } = useWorkspace();
  const [tab, setTab] = useState<Tab>("overview");
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const drawerRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const context = { identity, devEmail };
  const detail = useIntelligenceDetail(reportId, customerId, context);
  const match = useMatchDetail(reportId, customerId, context);
  const resolveReportContext = async (): Promise<CopilotEntryContext> => {
    if (!customerId || !reportId) {
      throw new Error("Отчёт не выбран.");
    }
    const draft = await fetchReportRunContext(customerId, reportId, context);
    return {
      kind: "REPORT",
      reportId: draft.reportId,
      reportRevisionId: draft.reportRevisionId,
      reportDigest: draft.reportDigest,
    };
  };

  useEffect(() => {
    setTab("overview");
    setAnalysis(null);
  }, [reportId]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    return () => previous?.focus();
  }, [reportId]);

  const close = () => navigate("/intelligence");

  const onDrawerKeyDown = (event: React.KeyboardEvent<HTMLElement>) => {
    const target = event.target as HTMLElement;
    if (event.key === "Escape") {
      if (
        event.defaultPrevented ||
        target.isContentEditable ||
        ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)
      ) {
        return;
      }
      event.stopPropagation();
      close();
      return;
    }
    if (event.key !== "Tab" || !drawerRef.current) {
      return;
    }
    const overlay = window.matchMedia("(max-width: 1000px)").matches;
    if (!overlay) {
      return;
    }
    const focusable = Array.from(
      drawerRef.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
      ),
    ).filter((element) => element.tabIndex !== -1 && !element.hidden);
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (!first || !last) {
      return;
    }
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  const onTabListKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const index = TABS.findIndex((entry) => entry.key === tab);
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      const delta = event.key === "ArrowRight" ? 1 : -1;
      const next = TABS[(index + delta + TABS.length) % TABS.length]!;
      setTab(next.key);
      document.getElementById(`tab-${next.key}`)?.focus();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      const next = event.key === "Home" ? TABS[0]! : TABS[TABS.length - 1]!;
      setTab(next.key);
      document.getElementById(`tab-${next.key}`)?.focus();
    }
  };

  return (
    <aside
      className="drawer"
      data-testid="detail-drawer"
      aria-label="Разбор материала"
      ref={drawerRef}
      onKeyDown={onDrawerKeyDown}
    >
      <DetailDrawerHead
        title={detail.data?.title ?? "…"}
        context={null}
        resolveContext={resolveReportContext}
        contextReady={detail.data != null}
        onClose={close}
        closeRef={closeRef}
      />
      <div
        className="tabs"
        role="tablist"
        aria-label="Разделы разбора"
        onKeyDown={onTabListKeyDown}
      >
        {TABS.map((entry) => (
          <button
            key={entry.key}
            type="button"
            role="tab"
            id={`tab-${entry.key}`}
            aria-selected={tab === entry.key}
            aria-controls={`panel-${entry.key}`}
            tabIndex={tab === entry.key ? 0 : -1}
            data-testid={`tab-${entry.key}`}
            className={tab === entry.key ? "tab tab--active" : "tab"}
            onClick={() => setTab(entry.key)}
          >
            {entry.label}
          </button>
        ))}
      </div>
      {TABS.map((entry) => (
        <div
          key={entry.key}
          className="drawer__body"
          role="tabpanel"
          id={`panel-${entry.key}`}
          aria-labelledby={`tab-${entry.key}`}
          hidden={tab !== entry.key}
          tabIndex={tab === entry.key ? 0 : -1}
        >
          {tab === entry.key && (
            <>
              {detail.isPending && <LoadingState />}
              {detail.isError && <ErrorBanner error={detail.error} />}
              {detail.data && match.isPending && <LoadingState />}
              {detail.data && match.isError && <ErrorBanner error={match.error} />}
              {detail.data && match.data && (
                <DrawerContent
                  match={match.data}
                  item={detail.data}
                  tab={tab}
                  analysis={analysis}
                  setAnalysis={setAnalysis}
                />
              )}
            </>
          )}
        </div>
      ))}
      <footer className="drawer__foot">
        <span className="muted">
          {match.data ? `Маршрут: ${ROUTE_LABEL[match.data.prepared_card.recommended_route]}` : "…"}
        </span>
        <button
          type="button"
          className="primary"
          disabled={!match.data || match.data.prepared_card.recommended_route !== "START_ANALYSIS"}
          title={
            match.data && match.data.prepared_card.recommended_route !== "START_ANALYSIS"
              ? "Анализ доступен только для маршрута START_ANALYSIS"
              : undefined
          }
          onClick={() => setTab("analysis")}
        >
          {match.data ? ROUTE_LABEL[match.data.prepared_card.recommended_route] : "Действие"}
        </button>
      </footer>
    </aside>
  );
}

type IntelFilter = "all" | "match" | "context";

export function IntelligencePage() {
  const { reportId } = useParams();
  const navigate = useNavigate();
  const { customerId, identity, devEmail, customersStatus, customersError, customers } = useWorkspace();
  const [search, setSearch] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [fulltextOpen, setFulltextOpen] = useState(false);
  const [filter, setFilter] = useState<IntelFilter>("all");
  const [expandedWhy, setExpandedWhy] = useState<string | null>(null);
  const context = { identity, devEmail };
  const ready = customersStatus === "success" && customers.length > 0;
  const feed = useFeed(customerId, context, submitted, ready);
  const needsContext = useNeedsContext(customerId, context, ready);

  const select = (item: IntelligenceItem) => navigate(`/intelligence/${item.report_id}`);
  const toggleWhy = (id: string) =>
    setExpandedWhy((current) => (current === id ? null : id));
  const resetExpanded = () => setExpandedWhy(null);

  const needle = search.trim().toLowerCase();
  const serverQuery = submitted.trim();
  // While typing (before Enter) the already loaded list is filtered locally on
  // title/summary. After Enter the existing /intelligence?q= result is shown as is.
  const localOnly = needle.length > 0 && needle !== serverQuery.toLowerCase();
  const matchesLocal = (item: IntelligenceItem) =>
    !localOnly ||
    item.title.toLowerCase().includes(needle) ||
    item.summary.toLowerCase().includes(needle);
  const matchItems = (feed.data ?? []).filter(matchesLocal);
  const contextItems = (needsContext.data ?? []).filter(matchesLocal);
  const totalCount = matchItems.length + contextItems.length;
  const showMatch = filter !== "context";
  const showContext = filter !== "match";
  const searching = needle.length > 0 || serverQuery.length > 0;

  const filterOptions = [
    { value: "match", label: "Соответствие", count: matchItems.length },
    { value: "context", label: "Требует контекста", count: contextItems.length },
  ];

  return (
    <div className={`workspace${reportId ? " workspace--with-drawer" : ""}`}>
      <section
        className="library flex min-h-0 min-w-0 flex-col gap-2 overflow-auto p-2 sm:gap-3 sm:p-3 md:p-4"
        aria-label="Библиотека разведки"
      >
        <header className="library__head flex flex-wrap items-center justify-between gap-2 px-0.5">
          <div>
            <h1>Разведка</h1>
            <p className="m-0 mt-0.5 hidden text-[13px] text-fg-muted sm:block">
              Отчёты, релевантные профилю клиента. «Почему релевантно» открывается по клику.
            </p>
          </div>
          <Button
            variant="secondary"
            size="md"
            data-testid="intel-fulltext-toggle"
            aria-expanded={fulltextOpen}
            aria-controls="intel-fulltext-panel"
            aria-label="Полнотекстовый поиск по утверждённым ревизиям"
            onClick={() => setFulltextOpen((open) => !open)}
            className="min-h-11 sm:min-h-9"
          >
            <span aria-hidden="true">{fulltextOpen ? "Скрыть полнотекстовый поиск" : "Полнотекстовый поиск"}</span>
            <span aria-hidden="true" className="hidden text-fg-muted md:inline">
              {" "}· по утверждённым ревизиям
            </span>
          </Button>
        </header>

        <div className="library__toolbar flex flex-wrap items-center gap-1.5 sm:gap-2">
          <div className="min-w-[220px] flex-1" data-testid="intel-search">
            <SearchInput
              value={search}
              maxLength={MAX_SEARCH_LENGTH}
              onValueChange={(value) => {
                const next = value.slice(0, MAX_SEARCH_LENGTH);
                setSearch(next);
                if (next.trim() === "") {
                  setSubmitted("");
                }
              }}
              onSearch={(query) => {
                setSubmitted(query.trim().slice(0, MAX_SEARCH_LENGTH));
              }}
              recent={[]}
              maxRecent={0}
              shortcut={false}
              loading={feed.isFetching && serverQuery.length > 0}
              placeholder="Поиск по названию и описанию…"
              size="md"
              aria-label="Поиск по разведданным"
            />
          </div>
          <div className="-m-0.5 max-w-full min-w-0 overflow-x-auto p-0.5" data-testid="intel-filters">
            <FilterChips
              options={filterOptions}
              value={filter === "all" ? [] : [filter]}
              onValueChange={(next) => {
                const value = next[0];
                setFilter(value === "match" || value === "context" ? value : "all");
                resetExpanded();
              }}
              multiple={false}
              all="Все"
              allCount={totalCount}
              clearLabel={false}
              size="md"
              locale="ru-RU"
              aria-label="Фильтр разведданных"
              className="flex-nowrap"
            />
          </div>
        </div>

        {fulltextOpen ? (
          <div id="intel-fulltext-panel" data-testid="intel-fulltext-panel" className="min-w-0">
            <SearchPanel context={context} customerId={customerId} />
          </div>
        ) : null}

        {customersStatus === "error" && <ErrorBanner error={customersError} />}
        {customersStatus === "pending" && <LoadingState label="Загрузка организаций…" />}
        {customersStatus === "success" && customers.length === 0 && (
          <UiEmptyState
            variant="first-use"
            size="sm"
            title="Нет доступных организаций"
            description="У учётной записи нет доступа ни к одной организации."
          />
        )}
        {ready && feed.isPending && <LoadingState label="Загрузка разведданных…" />}
        {feed.isError && <ErrorBanner error={feed.error} />}

        {showMatch && feed.isSuccess && matchItems.length === 0 && (
          <UiEmptyState
            variant={searching ? "no-results" : "first-use"}
            size="sm"
            title={searching ? "Ничего не найдено" : "Нет релевантных материалов"}
            description={
              searching
                ? "Измените запрос или очистите поиск, чтобы вернуться к списку организации."
                : "Измените организацию или профиль клиента."
            }
          />
        )}

        {showMatch && matchItems.length > 0 && (
          <div className="min-w-0 overflow-hidden rounded-[20px] bg-surface px-2 shadow-[var(--shadow-card)] md:px-3">
            <IntelTable
              items={matchItems}
              reportId={reportId}
              customerId={customerId}
              context={context}
              expandedWhy={expandedWhy}
              onToggleWhy={toggleWhy}
              onSelect={select}
            />
          </div>
        )}

        {needsContext.isPending && ready && (
          <LoadingState label="Загрузка вторичной очереди…" />
        )}
        {needsContext.isError && <ErrorBanner error={needsContext.error} />}
        {showContext && needsContext.isSuccess && contextItems.length === 0 && filter === "context" && (
          <UiEmptyState
            variant="no-results"
            size="sm"
            title="Нет материалов, требующих контекста"
            description="Для выбранной организации вторичная очередь пуста."
          />
        )}
        {showContext && needsContext.data && contextItems.length > 0 && (
          <details
            className="needs-context min-w-0 overflow-hidden rounded-[20px] bg-surface p-1 shadow-[var(--shadow-card)]"
            data-testid="needs-context"
            open={filter === "context" ? true : undefined}
          >
            <summary className="cursor-pointer select-none rounded-[14px] px-2.5 py-2 text-[13px] font-medium text-fg-muted">
              Требует контекста ({contextItems.length})
            </summary>
            <div className="mt-1 px-1 md:px-2">
              <IntelTable
                items={contextItems}
                reportId={reportId}
                customerId={customerId}
                context={context}
                expandedWhy={expandedWhy}
                onToggleWhy={toggleWhy}
                onSelect={select}
                listTestId="needs-context-list"
              />
            </div>
          </details>
        )}
      </section>
      {reportId && <DetailDrawer />}
    </div>
  );
}
