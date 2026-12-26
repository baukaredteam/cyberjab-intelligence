import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";

import type { IntelligenceItem } from "../api/client";
import { useFeed, useMe } from "../api/hooks";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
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
import { HarnessRunSummary, HarnessTimeline } from "../features/harness/HarnessTimeline";
import { RUN_STATUS_LABELS, STAGE_LABELS } from "../features/harness/labels";
import {
  latestArtifact,
  parseHuntOutcome,
  shortId,
} from "../features/harness/mappers";
import { useWorkspace } from "../workspace";
import "../features/harness/harness.css";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : "Неизвестная ошибка";
}

function reportTitle(
  titles: ReadonlyMap<string, string>,
  run: RunView,
): string {
  const reportId = run.triggerRef.reportId;
  return reportId ? (titles.get(reportId) ?? `Отчёт ${shortId(reportId)}`) : "Без отчёта";
}

function advanceLabel(run: RunView): string {
  if (run.currentStage === "S0") {
    return "Зафиксировать контекст (S0 → S1)";
  }
  if (run.currentStage === "S7") {
    return "Сформировать черновик отчёта (S7)";
  }
  return `Следующий этап (${run.currentStage})`;
}

function canAdvance(run: RunView): boolean {
  if (run.status !== "RUNNING") {
    return false;
  }
  return ["S0", "S1", "S2", "S3", "S4", "S7"].includes(run.currentStage);
}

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
      setNotice(
        `Run ${shortId(run.id)} готов. idempotency key зафиксирован; повторный запуск того же отчёта вернёт этот же run.`,
      );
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

  return (
    <div className="page harness-page" data-testid="hunt-run-page">
      <header className="page-head">
        <div>
          <p className="eyebrow">M11 · Threat-Intelligence / Hunt-Hypothesis Harness</p>
          <h1>Run охоты</h1>
          <p className="muted">
            Один run — один tenant, один пинованный отчёт и человеческие гейты. Harness
            ничего не исполняет в SIEM: AQL-черновик аналитик копирует и выполняет вручную,
            итоги вносит формой.
          </p>
        </div>
      </header>

      <div className="harness-terminology" data-testid="harness-terminology">
        <strong>Термины:</strong>{" "}
        <span>
          <em>аналитическая гипотеза</em> — <code>analysis.hypotheses</code> (отдельный
          контур анализа); <em>хант-гипотеза</em> —{" "}
          <code>hunting.hunt_hypotheses</code> (карточка harness/M10). Статус{" "}
          <strong>«Принята к охоте»</strong> = <code>ACCEPTED</code> (H1).
        </span>
      </div>

      <div className="harness-layout">
        <aside className="harness-sidebar">
          <section className="harness-panel" aria-labelledby="harness-start-title">
            <div className="harness-panel__head">
              <h2 id="harness-start-title">Запуск</h2>
              <small className="muted">REPORT_REVISION · ANALYST</small>
            </div>
            {feedQuery.status === "pending" ? (
              <LoadingState label="Загрузка отчётов…" />
            ) : null}
            {feedQuery.status === "error" ? <ErrorBanner error={feedQuery.error} /> : null}
            <label className="field" htmlFor="harness-report-select">
              Отчёт внешнего источника (только MATCH)
              <select
                id="harness-report-select"
                data-testid="harness-report-select"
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
              <p className="harness-preview" data-testid="harness-report-preview">
                relevance{" "}
                <strong>{reportPreviewQuery.data.relevance.outcome}</strong> ·{" "}
                {reportPreviewQuery.data.relevance.ruleVersion} · profile{" "}
                <code>{shortId(reportPreviewQuery.data.profileRevisionId)}</code> ·
                inventory{" "}
                <code>{shortId(reportPreviewQuery.data.inventoryRevisionId)}</code>
              </p>
            ) : null}
            {reportPreviewQuery.status === "error" ? (
              <ErrorBanner error={reportPreviewQuery.error} />
            ) : null}
            {startError ? <ErrorBanner error={new Error(startError)} /> : null}
            <div className="row">
              <button
                type="button"
                className="primary"
                data-testid="harness-start-run"
                disabled={startDisabled}
                onClick={() => {
                  void startRun();
                }}
              >
                {createRun.isPending ? "Запуск…" : "Запустить run"}
              </button>
            </div>
          </section>

          <section className="harness-panel" aria-labelledby="harness-runs-title">
            <div className="harness-panel__head">
              <h2 id="harness-runs-title">Run’ы клиента</h2>
              <small className="muted">{runs.length} · последние 50</small>
            </div>
            {runsQuery.status === "pending" ? <LoadingState label="Загрузка run’ов…" /> : null}
            {runsQuery.status === "error" ? <ErrorBanner error={runsQuery.error} /> : null}
            {runsQuery.status === "success" && runs.length === 0 ? (
              <EmptyState
                title="Run’ов пока нет"
                hint="Выберите отчёт и нажмите «Запустить run»."
              />
            ) : null}
            <ul className="harness-run-list" data-testid="harness-run-list">
              {runs.map((run) => (
                <li key={run.id}>
                  <button
                    type="button"
                    className={
                      run.id === runParam
                        ? "harness-run-item harness-run-item--active"
                        : "harness-run-item"
                    }
                    data-testid="harness-run-item"
                    aria-pressed={run.id === runParam}
                    title={run.id}
                    onClick={() => selectRun(run.id)}
                  >
                    <strong>{reportTitle(reportTitles, run)}</strong>
                    <span className="muted">
                      {RUN_STATUS_LABELS[run.status]} · {run.currentStage} ·{" "}
                      {STAGE_LABELS[run.currentStage] ?? run.currentStage}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        </aside>

        <div className="harness-main">
          {notice ? (
            <p className="notice" data-testid="harness-run-notice" role="status">
              {notice}
            </p>
          ) : null}
          {!runParam ? (
            <div className="harness-panel">
              <EmptyState
                title="Выберите run или запустите новый"
                hint="Таймлайн стадий, гейтов и артефактов появится здесь."
              />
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
              <HarnessRunSummary run={selectedRun} />
              {error ? <ErrorBanner error={new Error(error)} /> : null}
              <div className="harness-run-actions">
                <button
                  type="button"
                  className="primary"
                  data-testid="harness-advance-run"
                  disabled={!canAdvance(selectedRun) || advanceRun.isPending}
                  title={
                    canAdvance(selectedRun)
                      ? undefined
                      : selectedRun.currentStage === "S6"
                        ? "S6 вводится формой итогов охоты"
                        : "Шаг недоступен: ожидает человека или run завершён"
                  }
                  onClick={() => {
                    void advance();
                  }}
                >
                  {advanceRun.isPending ? "Выполняется…" : advanceLabel(selectedRun)}
                </button>
                <button
                  type="button"
                  className="danger"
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
                </button>
                <CopilotEntryButton
                  context={{ kind: "HARNESS_RUN", harnessRunId: selectedRun.id }}
                  title={copilotTitle(
                    `Run: ${shortId(selectedRun.id)} · ${selectedRun.currentStage}`,
                  )}
                />
                <small className="muted">
                  Текущая стадия: {selectedRun.currentStage}
                </small>
              </div>

              {selectedRun.currentStage === "S0" && selectedRun.status === "RUNNING" ? (
                <section className="harness-panel harness-context-panel">
                  <h3>S0 · Пины контекста</h3>
                  {runContextQuery.status === "pending" ? (
                    <p className="muted" data-testid="harness-context-pins">
                      Загрузка серверных пинов…
                    </p>
                  ) : null}
                  {runContextQuery.status === "error" ? (
                    <ErrorBanner error={runContextQuery.error} />
                  ) : null}
                  {runContextQuery.data ? (
                    <>
                      <p data-testid="harness-context-pins">
                        relevance{" "}
                        <strong>{runContextQuery.data.relevance.outcome}</strong> ·{" "}
                        {runContextQuery.data.relevance.ruleVersion} · факторов{" "}
                        {runContextQuery.data.relevance.factors.length}
                      </p>
                      <dl className="harness-meta">
                        <div className="harness-meta__cell">
                          <dt>profile revision</dt>
                          <dd>
                            <code>{runContextQuery.data.profileRevisionId}</code>
                            <br />
                            <code className="harness-wrap">
                              digest {runContextQuery.data.profileDigest}
                            </code>
                          </dd>
                        </div>
                        <div className="harness-meta__cell">
                          <dt>inventory revision</dt>
                          <dd>
                            <code>{runContextQuery.data.inventoryRevisionId}</code>
                            <br />
                            <code className="harness-wrap">
                              digest {runContextQuery.data.inventoryDigest}
                            </code>
                          </dd>
                        </div>
                        <div className="harness-meta__cell">
                          <dt>report digest</dt>
                          <dd>
                            <code className="harness-wrap">
                              {runContextQuery.data.reportDigest}
                            </code>
                          </dd>
                        </div>
                      </dl>
                    </>
                  ) : null}
                </section>
              ) : null}

              {selectedRun.status === "WAITING_HUMAN" ? (
                <div className="harness-human-banner" data-testid="harness-human-gate">
                  <strong>
                    {selectedRun.currentStage} ждёт решения человека
                  </strong>
                  <span>
                    {selectedRun.currentStage === "H1"
                      ? "H1: ревьюер принимает или отклоняет хант-гипотезы в очереди ревью."
                      : selectedRun.currentStage === "H2"
                        ? "H2: ревьюер (не автор ввода) принимает итоги охоты в очереди ревью."
                        : "H3: ревьюер публикует черновик отчёта; память — только после ручного H3."}
                  </span>
                  <Link to="/hunt-reviews" className="button-link" data-testid="harness-open-review">
                    Открыть очередь ревью
                  </Link>
                </div>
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
                />
              ) : null}

              {timelineQuery.status === "pending" && runParam ? (
                <LoadingState label="Загрузка таймлайна…" />
              ) : null}
              {timelineQuery.status === "error" ? (
                <ErrorBanner error={timelineQuery.error} />
              ) : null}
              {timeline ? <HarnessTimeline timeline={timeline} /> : null}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
