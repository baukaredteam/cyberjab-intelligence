import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";

import type { IntelligenceItem } from "../api/client";
import { useFeed, useMe } from "../api/hooks";
import { CopyValue } from "../components/CopyValue";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { ErrorBanner, LoadingState } from "../components/states";
import { Button } from "../components/uistacks/button";
import { EmptyState } from "../components/uistacks/empty-state";
import { StatusIcon, type WorkflowStatus } from "../components/uistacks/status-icon";
import { Card } from "../components/ui/card";
import { ScrollArea } from "../components/ui/scroll-area";
import { CopilotEntryButton } from "../features/copilot/CopilotEntryButton";
import { copilotTitle } from "../features/copilot/api";
import type { AdvanceArtifact, AdvanceRequest, RunView } from "../features/harness/api";
import {
  UI_RUN_BUDGET,
  buildRunContextBody,
  fetchReportRunContext,
} from "../features/harness/api";
import {
  useAdvanceHarnessRun,
  useCancelHarnessRun,
  useCreateHarnessRun,
  useHarnessRuns,
  useHarnessTimeline,
  useReportRunContext,
} from "../features/harness/hooks";
import { HarnessOutcomeForm } from "../features/harness/HarnessOutcomeForm";
import { HarnessOutcomeResult } from "../features/harness/HarnessOutcomeResult";
import { HarnessReportDraftPanel } from "../features/harness/HarnessReportDraftPanel";
import { HarnessRunDetails, HarnessRunSummary } from "../features/harness/HarnessTimeline";
import {
  RUN_STATUS_LABELS,
  STAGE_LABELS,
  advanceLabel,
  nextStepText,
  runPrimaryAction,
} from "../features/harness/labels";
import {
  latestArtifact,
  parseHuntOutcome,
  shortId,
} from "../features/harness/mappers";
import { useWorkspace } from "../workspace";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : "Неизвестная ошибка";
}

function reportTitle(
  titles: ReadonlyMap<string, string>,
  run: RunView,
): string {
  const reportId = run.triggerRef.reportId;
  return reportId ? (titles.get(reportId) ?? "Отчёт без названия") : "Run без отчёта";
}

function runListIcon(status: string): WorkflowStatus {
  switch (status) {
    case "RUNNING":
      return "in-progress";
    case "WAITING_HUMAN":
      return "in-review";
    case "COMPLETED":
      return "done";
    case "FAILED":
    case "NO_GO":
      return "blocked";
    case "CANCELLED":
      return "canceled";
    default:
      return "todo";
  }
}

const PRIMARY_LINK_CLASS =
  "primary relative isolate inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-full px-3.5 text-[14px] font-medium tracking-[-0.006em] text-[var(--inverse-fg)] shadow-[var(--shadow-btn-primary)] outline-none transition active:scale-[0.97] focus-visible:ring-2 focus-visible:ring-[var(--select)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--bg)]";

const FIELD_SELECT_CLASS =
  "h-9 w-full rounded-[12px] border border-[var(--line-strong)] bg-bg px-2.5 text-[13px] text-fg outline-none focus-visible:border-[var(--select)] focus-visible:ring-2 focus-visible:ring-[var(--accent-soft)]";

export function HuntRunPage() {
  const { identity, devEmail, customerId, roles } = useWorkspace();
  const context = { identity, devEmail };
  const [searchParams, setSearchParams] = useSearchParams();
  const runParam = searchParams.get("run");
  const [selectedReportId, setSelectedReportId] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [startError, setStartError] = useState<string | null>(null);

  useEffect(() => {
    setSelectedReportId("");
    setNotice(null);
    setError(null);
    setStartError(null);
  }, [customerId]);

  const runsQuery = useHarnessRuns(customerId, context);
  const timelineQuery = useHarnessTimeline(customerId, runParam, context);
  const runContextQuery = useReportRunContext(
    customerId,
    runsQuery.data?.find((run) => run.id === runParam)?.triggerRef.reportId ?? null,
    context,
  );
  const reportPreviewQuery = useReportRunContext(
    customerId,
    selectedReportId === "" ? null : selectedReportId,
    context,
  );
  const feedQuery = useFeed(customerId, context, "", true);
  const meQuery = useMe(context);
  const createRun = useCreateHarnessRun(context);
  const advanceRun = useAdvanceHarnessRun(context);
  const cancelRun = useCancelHarnessRun(context);

  const reportOptions = useMemo(() => {
    const unique = new Map<string, IntelligenceItem>();
    for (const item of feedQuery.data ?? []) {
      if (item.outcome === "MATCH" && !unique.has(item.report_id)) {
        unique.set(item.report_id, item);
      }
    }
    return [...unique.values()].sort((left, right) =>
      left.title.localeCompare(right.title),
    );
  }, [feedQuery.data]);
  const reportTitles = useMemo(
    () => new Map(reportOptions.map((item) => [item.report_id, item.title])),
    [reportOptions],
  );

  const runs = runsQuery.data ?? [];
  const selectedRun = runs.find((run) => run.id === runParam) ?? null;
  const timeline = timelineQuery.data ?? null;
  const currentUserId = meQuery.data?.id ?? null;
  const canReview = roles.includes("REVIEWER");
  const outcomeArtifact = timeline
    ? latestArtifact(timeline.artifacts, "HUNT_OUTCOME", "S6")
    : null;
  const outcome = parseHuntOutcome(outcomeArtifact);
  const hasReportDraft = Boolean(
    timeline && latestArtifact(timeline.artifacts, "HUNT_REPORT_DRAFT", "S7"),
  );
  const selectedReport = reportOptions.find((item) => item.report_id === selectedReportId);
  const primaryAction = selectedRun ? runPrimaryAction(selectedRun) : "none";

  const selectRun = (runId: string) => {
    setSearchParams({ run: runId }, { replace: true });
    setNotice(null);
    setError(null);
  };

  const startRun = async () => {
    if (!customerId || !selectedReportId) {
      return;
    }
    setStartError(null);
    setNotice(null);
    setError(null);
    try {
      const draft = await fetchReportRunContext(customerId, selectedReportId, context);
      const run = await createRun.mutateAsync({
        customerId,
        body: {
          triggerKind: "REPORT_REVISION",
          triggerRef: draft.trigger.ref,
          budgetLimits: UI_RUN_BUDGET,
        },
      });
      setSearchParams({ run: run.id }, { replace: true });
      setNotice("Run готов. Повторный запуск того же отчёта вернёт этот же run.");
    } catch (cause) {
      setStartError(messageOf(cause));
    }
  };

  const advance = async () => {
    if (!customerId || !selectedRun) {
      return;
    }
    setError(null);
    setNotice(null);
    try {
      let artifact: AdvanceArtifact | null = null;
      if (selectedRun.currentStage === "S0") {
        const reportId = selectedRun.triggerRef.reportId;
        if (!reportId) {
          throw new Error("В run не зафиксирован reportId.");
        }
        const draft =
          runContextQuery.data ??
          (await fetchReportRunContext(customerId, reportId, context));
        artifact = {
          stage: "S0",
          artifactType: "RUN_CONTEXT",
          schemaVersion: 1,
          body: buildRunContextBody(selectedRun, draft),
        };
      }
      const body: AdvanceRequest = {
        expectedRevisionId: selectedRun.revisionId,
        idempotencyKey: `ui-${selectedRun.currentStage.toLowerCase()}-${selectedRun.id}-${selectedRun.revisionId}`,
      };
      if (artifact) {
        body.artifact = artifact;
      }
      const out = await advanceRun.mutateAsync({
        customerId,
        runId: selectedRun.id,
        body,
      });
      const gate = out.gateResult
        ? `${out.gateResult.gate} ${out.gateResult.outcome}`
        : `стадия ${out.run.currentStage}`;
      setNotice(`Шаг выполнен: ${gate}.`);
    } catch (cause) {
      setError(messageOf(cause));
    }
  };

  const cancel = async () => {
    if (!customerId || !selectedRun) {
      return;
    }
    setError(null);
    setNotice(null);
    try {
      await cancelRun.mutateAsync({
        customerId,
        runId: selectedRun.id,
        reasonCode: "CANCELLED_BY_ANALYST",
      });
      setNotice("Run отменён аналитиком.");
    } catch (cause) {
      setError(messageOf(cause));
    }
  };

  const startDisabled =
    !customerId ||
    !selectedReportId ||
    createRun.isPending ||
    reportPreviewQuery.status === "pending";
  const startVariant = selectedRun ? "secondary" : "primary";

  return (
    <div className="page harness-page" data-testid="hunt-run-page">
      <header className="page-head harness-page__head mb-1 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1>Run охоты</h1>
          <p className="m-0 mt-1 text-[13px] text-fg-muted">
            Один run — один отчёт и человеческие гейты. Запрос в SIEM не выполняется.
          </p>
        </div>
        <TechnicalDetails
          summary="Термины и правила"
          testId="harness-terminology"
          className="harness-terminology-details"
        >
          <strong>Термины:</strong>{" "}
          <span>
            <em>аналитическая гипотеза</em> — <code>analysis.hypotheses</code> (отдельный
            контур анализа); <em>хант-гипотеза</em> —{" "}
            <code>hunting.hunt_hypotheses</code> (карточка harness/M10). Статус{" "}
            <strong>«Принята к охоте»</strong> = <code>ACCEPTED</code> (H1).
          </span>
        </TechnicalDetails>
      </header>

      <div className="harness-layout grid min-h-0 min-w-0 items-start gap-4 lg:grid-cols-[300px_minmax(0,1fr)]">
        <aside className="harness-sidebar flex shrink-0 min-w-0 flex-col gap-3">
          <Card
            className="harness-panel gap-2.5 rounded-[20px] p-4 shadow-[var(--shadow-card)] ring-0"
            aria-labelledby="harness-start-title"
          >
            <div className="flex items-baseline justify-between gap-2">
              <h2
                id="harness-start-title"
                className="text-[15px] font-semibold tracking-[-0.012em] text-fg"
              >
                Запуск
              </h2>
              <small className="text-[12px] text-fg-muted">Только MATCH-отчёты</small>
            </div>
            {feedQuery.status === "pending" ? (
              <LoadingState label="Загрузка отчётов…" />
            ) : null}
            {feedQuery.status === "error" ? <ErrorBanner error={feedQuery.error} /> : null}
            <label
              className="flex flex-col gap-1 text-[12px] font-medium text-fg-muted"
              htmlFor="harness-report-select"
            >
              Отчёт (MATCH)
              <select
                id="harness-report-select"
                data-testid="harness-report-select"
                className={FIELD_SELECT_CLASS}
                value={selectedReportId}
                onChange={(event) => {
                  setSelectedReportId(event.target.value);
                  setStartError(null);
                }}
              >
                <option value="">Выберите отчёт…</option>
                {reportOptions.map((item) => (
                  <option key={item.report_id} value={item.report_id}>
                    {item.title}
                  </option>
                ))}
              </select>
            </label>
            {selectedReport && reportPreviewQuery.data ? (
              <p
                className="harness-preview m-0 rounded-[12px] bg-bg px-2.5 py-2 text-[12px] leading-4 text-fg-muted"
                data-testid="harness-report-preview"
              >
                relevance{" "}
                <strong className="text-fg">{reportPreviewQuery.data.relevance.outcome}</strong> ·{" "}
                {reportPreviewQuery.data.relevance.ruleVersion} · profile{" "}
                <code>{shortId(reportPreviewQuery.data.profileRevisionId)}</code> · inventory{" "}
                <code>{shortId(reportPreviewQuery.data.inventoryRevisionId)}</code>
              </p>
            ) : null}
            {reportPreviewQuery.status === "error" ? (
              <ErrorBanner error={reportPreviewQuery.error} />
            ) : null}
            {startError ? <ErrorBanner error={new Error(startError)} /> : null}
            <div>
              <Button
                type="button"
                variant={startVariant}
                size="sm"
                className={
                  startVariant === "primary"
                    ? "harness-start-run primary !h-9 !w-full !text-[13px]"
                    : "harness-start-run !h-9 !w-full !text-[13px]"
                }
                data-variant={startVariant}
                data-testid="harness-start-run"
                disabled={startDisabled}
                onClick={() => {
                  void startRun();
                }}
              >
                {createRun.isPending ? "Запуск…" : "Запустить run"}
              </Button>
            </div>
          </Card>

          <Card
            className="harness-panel min-h-0 gap-2 rounded-[20px] p-4 shadow-[var(--shadow-card)] ring-0"
            aria-labelledby="harness-runs-title"
          >
            <div className="flex items-baseline justify-between gap-2">
              <h2
                id="harness-runs-title"
                className="text-[15px] font-semibold tracking-[-0.012em] text-fg"
              >
                Запуски клиента
              </h2>
              <small className="text-[12px] text-fg-muted">{runs.length} · последние 50</small>
            </div>
            {runsQuery.status === "pending" ? <LoadingState label="Загрузка run’ов…" /> : null}
            {runsQuery.status === "error" ? <ErrorBanner error={runsQuery.error} /> : null}
            {runsQuery.status === "success" && runs.length === 0 ? (
              <EmptyState
                variant="first-use"
                align="start"
                size="sm"
                title="Запусков пока нет"
                description="Выберите MATCH-отчёт и запустите проверку."
              >
                <ul className="state__chips m-0 flex list-none flex-wrap gap-1.5 p-0 text-[12px] text-fg-muted">
                  <li>выберите отчёт</li>
                  <li>запустите run</li>
                  <li>ревью H1</li>
                </ul>
              </EmptyState>
            ) : null}
            {runs.length > 0 ? (
              <ScrollArea className="max-h-[min(42vh,360px)] min-h-0 pr-1">
                <ul
                  className="harness-run-list m-0 flex list-none flex-col gap-1 p-0"
                  data-testid="harness-run-list"
                >
                  {runs.map((run) => {
                    const active = run.id === runParam;
                    return (
                      <li key={run.id}>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          shape="rounded"
                          className={
                            active
                              ? "harness-run-item harness-run-item--active !h-auto !w-full !shrink !justify-start !whitespace-normal !rounded-[14px] !bg-[var(--select-soft)] !px-2.5 !py-2 !text-left border-l-2 border-l-[var(--select)]"
                              : "harness-run-item !h-auto !w-full !shrink !justify-start !whitespace-normal !rounded-[14px] !px-2.5 !py-2 !text-left"
                          }
                          data-testid="harness-run-item"
                          aria-pressed={active}
                          title={run.id}
                          onClick={() => selectRun(run.id)}
                        >
                          <span className="flex w-full min-w-0 items-start gap-2">
                            <StatusIcon
                              status={runListIcon(run.status)}
                              size={16}
                              label={RUN_STATUS_LABELS[run.status]}
                              className="mt-0.5 shrink-0"
                            />
                            <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                              <strong className="block text-[13px] font-medium leading-[1.35] whitespace-normal text-fg">
                                {reportTitle(reportTitles, run)}
                              </strong>
                              <span className="flex flex-wrap items-center gap-x-1 text-[12px] font-normal leading-4 text-fg-muted">
                                <span>{RUN_STATUS_LABELS[run.status]}</span>
                                <span aria-hidden="true">·</span>
                                <span>{run.currentStage}</span>
                                <span aria-hidden="true">·</span>
                                <span>
                                  {STAGE_LABELS[run.currentStage] ?? run.currentStage}
                                </span>
                              </span>
                            </span>
                          </span>
                        </Button>
                      </li>
                    );
                  })}
                </ul>
              </ScrollArea>
            ) : null}
          </Card>
        </aside>

        <div className="harness-main flex shrink-0 min-w-0 flex-col gap-3">
          {notice ? (
            <p className="notice" data-testid="harness-run-notice" role="status">
              {notice}
            </p>
          ) : null}
          {!runParam ? (
            <div className="rounded-[20px] bg-surface p-2 shadow-[var(--shadow-card)]">
              <EmptyState
                variant="first-use"
                align="center"
                size="sm"
                title="Выберите run или запустите новый"
                description="Здесь появятся статус, следующий шаг и детали выполнения."
              >
                <p className="m-0 text-[12px] text-fg-muted">выберите run · запустите run</p>
              </EmptyState>
            </div>
          ) : null}
          {runParam && runsQuery.status === "pending" ? (
            <LoadingState label="Загрузка run…" />
          ) : null}
          {runParam && runsQuery.status === "success" && !selectedRun ? (
            <ErrorBanner error={new Error("Run не найден в выбранной организации.")} />
          ) : null}

          {selectedRun ? (
            <>
              <HarnessRunSummary
                run={selectedRun}
                reportTitle={reportTitle(reportTitles, selectedRun)}
                timeline={timeline}
              />
              {error ? <ErrorBanner error={new Error(error)} /> : null}
              <div
                className="harness-run-actions flex flex-wrap items-center gap-2"
                data-testid="harness-run-actions"
              >
                {primaryAction === "review" ? (
                  <Link
                    to="/hunt-reviews"
                    className={PRIMARY_LINK_CLASS}
                    data-variant="primary"
                    data-testid="harness-open-review"
                    style={{ backgroundImage: "var(--grad-primary)" }}
                  >
                    Перейти к ревью
                  </Link>
                ) : null}
                {primaryAction === "advance" ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="md"
                    className="primary harness-advance-run"
                    data-variant="primary"
                    data-testid="harness-advance-run"
                    loading={advanceRun.isPending}
                    disabled={advanceRun.isPending}
                    onClick={() => {
                      void advance();
                    }}
                  >
                    {advanceRun.isPending
                      ? "Выполняется…"
                      : advanceLabel(selectedRun.currentStage)}
                  </Button>
                ) : null}
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="harness-cancel !h-9 !px-3 !text-[13px]"
                  data-testid="harness-cancel-run"
                  disabled={
                    cancelRun.isPending ||
                    ["COMPLETED", "CANCELLED", "FAILED", "NO_GO"].includes(selectedRun.status)
                  }
                  onClick={() => {
                    void cancel();
                  }}
                >
                  {cancelRun.isPending ? "Отмена…" : "Отменить run"}
                </Button>
                <CopilotEntryButton
                  context={{ kind: "HARNESS_RUN", harnessRunId: selectedRun.id }}
                  title={copilotTitle(
                    `Run: ${reportTitle(reportTitles, selectedRun)} · ${selectedRun.currentStage}`,
                  )}
                />
              </div>
              <p
                className="harness-next-step m-0 text-[12px] text-fg-muted"
                data-testid="harness-run-next-step"
              >
                Что дальше: {nextStepText(selectedRun)}.
              </p>

              {selectedRun.currentStage === "S0" && selectedRun.status === "RUNNING" ? (
                <section className="harness-panel harness-context-panel rounded-[20px] bg-surface p-4 shadow-[var(--shadow-card)]">
                  <h3 className="text-[14px] font-semibold text-fg">S0 · Пины контекста</h3>
                  {runContextQuery.status === "pending" ? (
                    <p className="text-[12px] text-fg-muted">Загрузка серверных пинов…</p>
                  ) : null}
                  {runContextQuery.status === "error" ? (
                    <ErrorBanner error={runContextQuery.error} />
                  ) : null}
                  {runContextQuery.data ? (
                    <>
                      <p className="text-[13px] text-fg" data-testid="harness-context-pins">
                        relevance{" "}
                        <strong>{runContextQuery.data.relevance.outcome}</strong> ·{" "}
                        {runContextQuery.data.relevance.ruleVersion} · факторов{" "}
                        {runContextQuery.data.relevance.factors.length}
                      </p>
                      <TechnicalDetails summary="Технические детали">
                        <dl className="harness-meta">
                          <div className="harness-meta__cell">
                            <dt>profile revision</dt>
                            <dd>
                              <code>{runContextQuery.data.profileRevisionId}</code>
                              <br />
                              <CopyValue
                                value={runContextQuery.data.profileDigest}
                                label="digest профиля"
                                display={`digest ${runContextQuery.data.profileDigest.slice(0, 12)}…`}
                              />
                            </dd>
                          </div>
                          <div className="harness-meta__cell">
                            <dt>inventory revision</dt>
                            <dd>
                              <code>{runContextQuery.data.inventoryRevisionId}</code>
                              <br />
                              <CopyValue
                                value={runContextQuery.data.inventoryDigest}
                                label="digest инвентаря"
                                display={`digest ${runContextQuery.data.inventoryDigest.slice(0, 12)}…`}
                              />
                            </dd>
                          </div>
                          <div className="harness-meta__cell">
                            <dt>report digest</dt>
                            <dd>
                              <CopyValue
                                value={runContextQuery.data.reportDigest}
                                label="digest отчёта"
                                display={`digest ${runContextQuery.data.reportDigest.slice(0, 12)}…`}
                              />
                            </dd>
                          </div>
                        </dl>
                      </TechnicalDetails>
                    </>
                  ) : null}
                </section>
              ) : null}

              {selectedRun.currentStage === "S6" && selectedRun.status === "RUNNING" && timeline ? (
                <HarnessOutcomeForm
                  customerId={customerId ?? ""}
                  context={context}
                  run={selectedRun}
                  timeline={timeline}
                  cardBinding={null}
                />
              ) : null}

              {outcome ? <HarnessOutcomeResult outcome={outcome} /> : null}

              {timeline && hasReportDraft ? (
                <HarnessReportDraftPanel
                  customerId={customerId ?? ""}
                  context={context}
                  run={selectedRun}
                  timeline={timeline}
                  currentUserId={currentUserId}
                  canReview={canReview}
                  primaryAction={false}
                />
              ) : null}

              {timelineQuery.status === "pending" && runParam ? (
                <LoadingState label="Загрузка таймлайна…" />
              ) : null}
              {timelineQuery.status === "error" ? (
                <ErrorBanner error={timelineQuery.error} />
              ) : null}
              {timeline ? <HarnessRunDetails timeline={timeline} /> : null}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
