import { useMemo, useState } from "react";
import { Link } from "react-router";

import { useMe } from "../api/hooks";
import { CopyValue } from "../components/CopyValue";
import type { ApprovalStatus } from "../components/uistacks/approval-request";
import { ErrorBanner, LoadingState } from "../components/states";
import { Button } from "../components/uistacks/button";
import { CodeBlock } from "../components/uistacks/code-block";
import { EmptyState } from "../components/uistacks/empty-state";
import { StatusIcon } from "../components/uistacks/status-icon";
import { Tabs, type TabItem } from "../components/uistacks/tabs";
import { Timeline, type TimelineEvent } from "../components/uistacks/timeline";
import { ScrollArea } from "../components/ui/scroll-area";
import { Separator } from "../components/ui/separator";
import type { H1DecisionRequest } from "../features/harness/api";
import {
  useDecideHarnessH1,
  useHarnessRuns,
  useHarnessTimelines,
} from "../features/harness/hooks";
import {
  HarnessReviewPanels,
  HarnessTimelineError,
} from "../features/harness/HarnessReviewPanels";
import { HarnessHypothesisAssessment } from "../features/harness/HarnessHypothesisAssessment";
import { SCORE_BAND_LABELS, sortHuntReviewRows } from "../features/harness/hypothesis-assessment";
import { buildCardBindings, shortId } from "../features/harness/mappers";
import type { HuntDecisionRequest } from "../features/hunt-hypotheses/api";
import { HuntReviewDetail } from "../features/hunt-hypotheses/HuntReviewDetail";
import {
  useDecideHuntHypothesis,
  useHuntQueue,
} from "../features/hunt-hypotheses/hooks";
import { CONFIDENCE_LABELS } from "../features/hunt-hypotheses/labels";
import { useWorkspace } from "../workspace";

type ReviewTab = "h1" | "h2" | "h3";

export function huntReviewControls({
  binding,
  harnessSettled,
  canDecide,
  pending,
}: {
  readonly binding: boolean;
  readonly harnessSettled: boolean;
  readonly canDecide: boolean;
  readonly pending: boolean;
}): { canDecide: boolean; busy: boolean } {
  const harnessBlocks = !binding && !harnessSettled;
  return {
    canDecide: canDecide && !harnessBlocks,
    busy: pending || harnessBlocks,
  };
}

export function HuntReviewQueuePage() {
  const { customerId, identity, devEmail, roles, customers } = useWorkspace();
  const context = { identity, devEmail };
  const queue = useHuntQueue(customerId, context);
  const decide = useDecideHuntHypothesis(context);
  const decideH1 = useDecideHarnessH1(context);
  const harnessRunsQuery = useHarnessRuns(customerId, context);
  const harnessRuns = harnessRunsQuery.data ?? [];
  const runIds = useMemo(() => harnessRuns.map((run) => run.id), [harnessRuns]);
  const {
    timelines,
    pendingRunIds,
    failedRunIds,
    retry: retryTimelines,
  } = useHarnessTimelines(customerId, runIds, context);
  const bindings = useMemo(
    () => buildCardBindings(harnessRuns, timelines),
    [harnessRuns, timelines],
  );
  const meQuery = useMe(context);
  const currentUserId = meQuery.data?.id ?? null;
  const harnessSettled =
    harnessRunsQuery.status !== "pending" && pendingRunIds.length === 0;
  const harnessFailed =
    harnessRunsQuery.status === "error" || failedRunIds.length > 0;
  const retryHarness = () => {
    if (harnessRunsQuery.status === "error") {
      void harnessRunsQuery.refetch();
    }
    retryTimelines();
  };

  const [tab, setTab] = useState<ReviewTab>("h1");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [linkedCustomerId, setLinkedCustomerId] = useState(customerId ?? "");
  const [assetName, setAssetName] = useState("");
  const [assetScope, setAssetScope] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [decisionStatus, setDecisionStatus] = useState<ApprovalStatus>("pending");

  const rows = queue.data ?? [];
  const sortedRows = useMemo(() => sortHuntReviewRows(rows, bindings), [rows, bindings]);
  const selected = rows.find((row) => row.id === selectedId) ?? null;
  const binding = selected ? (bindings.get(selected.id) ?? null) : null;
  const canDecide = roles.includes("REVIEWER");
  const busy = binding ? decideH1.isPending : decide.isPending;
  const controls = huntReviewControls({
    binding: binding !== null,
    harnessSettled,
    canDecide,
    pending: busy,
  });
  const draftCount = useMemo(
    () =>
      [...timelines.values()].filter((timeline) =>
        timeline.artifacts.some((artifact) => artifact.artifactType === "HUNT_REPORT_DRAFT"),
      ).length,
    [timelines],
  );

  const select = (id: string) => {
    setSelectedId(id);
    setNote("");
    setAssetName("");
    setAssetScope("");
    setLinkedCustomerId(customerId ?? "");
    setNotice(null);
    setFormError(null);
    setDecisionStatus("pending");
    decide.reset();
    decideH1.reset();
  };

  const clearSelection = () => {
    setSelectedId(null);
    setNote("");
    setAssetName("");
    setAssetScope("");
    setDecisionStatus("pending");
  };

  const submit = (decision: "ACCEPT" | "REJECT" | "REQUEST_CHANGES") => {
    if (!selected || !customerId) {
      return;
    }
    setFormError(null);
    setNotice(null);
    const hasAssetName = assetName.trim() !== "";
    const hasAssetScope = assetScope.trim() !== "";
    if (hasAssetName !== hasAssetScope) {
      setFormError("Укажите и имя актива, и его область — или оставьте оба поля пустыми.");
      return;
    }
    const linkedAsset =
      hasAssetName && hasAssetScope
        ? { name: assetName.trim(), scope: assetScope.trim() }
        : null;

    if (binding) {
      if (decision === "REQUEST_CHANGES" && note.trim() === "") {
        setFormError("REQUEST_CHANGES требует заметку ревьюера.");
        return;
      }
      const nextStatus: ApprovalStatus =
        decision === "ACCEPT" ? "approved" : decision === "REJECT" ? "denied" : "rework";
      const body: H1DecisionRequest = {
        artifactId: binding.artifactId,
        expectedArtifactDigest: binding.artifactDigest,
        hypothesisId: selected.id,
        expectedRevisionId: selected.revisionId,
        decision,
      };
      if (note.trim() !== "") {
        body.note = note.trim();
      }
      if (linkedCustomerId !== "") {
        body.linkedCustomerId = linkedCustomerId;
      }
      if (linkedAsset) {
        body.linkedAsset = linkedAsset;
      }
      decideH1.mutate(
        { customerId, runId: binding.runId, hypothesisId: selected.id, body },
        {
          onSuccess: (out) => {
            setNotice(
              decision === "ACCEPT"
                ? `Хант-гипотеза принята к охоте (${out.hypothesisStatus}). H1 ${out.decision} · раунд ${out.round}.`
                : decision === "REJECT"
                  ? `Хант-гипотеза отклонена (${out.hypothesisStatus}). H1 ${out.decision} · раунд ${out.round}.`
                  : `Хант-гипотеза отправлена на доработку. H1 ${out.decision} · раунд ${out.round}.`,
            );
            setDecisionStatus(nextStatus);
            clearSelection();
          },
          onError: (cause) => {
            setDecisionStatus("pending");
            setFormError(cause.message);
          },
        },
      );
      return;
    }

    if (decision === "REQUEST_CHANGES") {
      return;
    }
    const nextStatus: ApprovalStatus = decision === "ACCEPT" ? "approved" : "denied";
    const body: HuntDecisionRequest = {
      expectedRevisionId: selected.revisionId,
      decision,
      note: note.trim() === "" ? null : note.trim(),
      linkedCustomerId: linkedCustomerId === "" ? null : linkedCustomerId,
      linkedAsset,
    };
    decide.mutate(
      { customerId, hypothesisId: selected.id, body },
      {
        onSuccess: (out) => {
          setNotice(
            out.decision === "ACCEPT"
              ? `Гипотеза принята. Few-shot: ${out.fewShotExample?.sector ?? "сектор"} · ${out.fewShotExample?.techniqueId ?? out.card.techniqueId}.`
              : "Гипотеза отклонена. Заметка и решение записаны в аудит.",
          );
          setDecisionStatus(nextStatus);
          clearSelection();
        },
        onError: (cause) => {
          setDecisionStatus("pending");
          setFormError(cause.message);
        },
      },
    );
  };

  const originEvents: TimelineEvent[] = binding
    ? [
        {
          id: "run",
          title: "Run охоты · H1",
          tone: "select",
          body: (
            <Link
              to={`/run?run=${binding.runId}`}
              data-testid="harness-origin-run-link"
              className="font-medium text-[var(--select-text)] underline-offset-2 hover:underline"
            >
              открыть run
            </Link>
          ),
        },
        {
          id: "artifact",
          title: "Артефакт гипотезы",
          body: (
            <span className="flex flex-col gap-1">
              <CopyValue
                value={binding.artifactId}
                label="ID артефакта"
                display={`artifact ${shortId(binding.artifactId)}`}
              />
              <CopyValue
                value={binding.artifactDigest}
                label="digest артефакта"
                display={`digest ${shortId(binding.artifactDigest)}`}
              />
            </span>
          ),
        },
        {
          id: "self-review",
          title: "Автор и ревьюер",
          body: (
            <span className="flex flex-col gap-1.5">
              <span className="flex flex-wrap gap-x-4 gap-y-1">
                <span>
                  Автор артефакта:{" "}
                  <code data-testid="harness-origin-author">{binding.authorId ?? "—"}</code>
                </span>
                <span>
                  Ревьюер сейчас:{" "}
                  <code data-testid="harness-origin-reviewer">{currentUserId ?? "—"}</code>
                </span>
              </span>
              <span className="text-fg-muted">
                Автор не может ревьюировать свою гипотезу. Автор ≠ ревьюер: self-review запрещён,
                сервер вернёт 403, и это покажется как ошибка, а не как успех. Решение H1 привязано к
                artifact id/digest и ревизии гипотезы.
              </span>
            </span>
          ),
        },
      ]
    : [];

  const h1Panel = (
    <div
      className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(280px,360px)_minmax(0,1fr)]"
      data-testid="harness-review-panel-h1"
      aria-label="H1 гипотезы"
    >
      <aside
        className="flex min-w-0 flex-col gap-2 rounded-[20px] bg-surface p-3 shadow-[var(--shadow-card)]"
        aria-label="Гипотезы на ревью"
      >
        <div className="flex items-baseline justify-between gap-2 px-1">
          <h2 className="text-[15px] font-semibold tracking-[-0.012em] text-fg">
            Гипотезы на ревью
          </h2>
          <small className="text-[12px] text-fg-muted">{rows.length} в очереди</small>
        </div>
        {queue.status === "pending" ? <LoadingState label="Загрузка очереди…" /> : null}
        {queue.status === "error" ? <ErrorBanner error={queue.error} /> : null}
        {queue.status === "success" && rows.length === 0 ? (
          <div data-testid="hunt-review-empty">
            <EmptyState
              variant="first-use"
              align="start"
              size="sm"
              title="Очередь пуста"
              description="Новые гипотезы появятся после генерации и проверки цитат."
            >
              <ul className="state__chips mt-1 flex flex-wrap gap-1.5 text-[12px] text-fg-muted">
                <li>проверка цитат</li>
                <li>ревью H1</li>
              </ul>
            </EmptyState>
          </div>
        ) : null}
        {rows.length > 0 ? (
          <ScrollArea
            className="max-h-[168px] min-h-[120px] pr-1 lg:max-h-[min(56vh,560px)]"
            data-testid="hunt-review-queue"
          >
            <ul className="flex flex-col gap-1">
              {sortedRows.map((row) => {
                const cardBinding = bindings.get(row.id);
                const active = row.id === selectedId;
                return (
                  <li key={row.id}>
                    <Button
                      variant="ghost"
                      size="sm"
                      shape="rounded"
                      data-testid="hunt-review-item"
                      aria-pressed={active}
                      onClick={() => select(row.id)}
                      className={
                        active
                          ? "!h-auto !w-full !shrink !justify-start !whitespace-normal !rounded-[14px] !bg-[var(--select-soft)] !px-2.5 !py-2 !text-left border-l-2 border-l-[var(--select)]"
                          : "!h-auto !w-full !shrink !justify-start !whitespace-normal !rounded-[14px] !px-2.5 !py-2 !text-left"
                      }
                    >
                      <span className="flex w-full min-w-0 items-start gap-2">
                        <StatusIcon
                          status="in-review"
                          size={16}
                          label={active ? "Выбрана" : "На ревью"}
                          className="mt-0.5 shrink-0"
                        />
                        <span className="flex min-w-0 flex-1 flex-col gap-1">
                          <span className="line-clamp-2 block text-[13px] font-medium leading-[1.35] whitespace-normal text-fg">
                            {row.statement}
                          </span>
                          <span className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[12px] font-normal leading-4 text-fg-muted">
                            <span>{row.techniqueId}</span>
                            <span aria-hidden="true">·</span>
                            <span>{row.logSourceType}</span>
                            <span aria-hidden="true">·</span>
                            <span>
                              уверенность {CONFIDENCE_LABELS[row.admiralty.confidence]}
                            </span>
                            <span aria-hidden="true">·</span>
                            {cardBinding?.assessment ? (
                              <span
                                className="m14-queue-score"
                                data-testid="m14-queue-score"
                              >
                                {cardBinding.assessment.score.value} / 100 ·{" "}
                                {SCORE_BAND_LABELS[cardBinding.assessment.score.band]}
                              </span>
                            ) : (
                              <span>{cardBinding ? "harness H1" : "M10"}</span>
                            )}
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
      </aside>

      <section
        className="flex min-w-0 flex-col gap-3"
        aria-label="Решение ревью"
      >
        {selected ? (
          <>
            {binding ? (
              <div className="harness-origin-note" data-testid="harness-origin-note">
                <details className="tech-details">
                  <summary>Источник, автор и digest</summary>
                  <div className="tech-details__body flex flex-col gap-3">
                    <Timeline events={originEvents} />
                    <Separator />
                    <CodeBlock
                      language="text"
                      title="Технические идентификаторы"
                      code={`run: ${binding.runId}\nartifact: ${binding.artifactId}\ndigest: ${binding.artifactDigest}`}
                      lineNumbers={false}
                      copyLabel="Копировать"
                      copiedLabel="Скопировано"
                    />
                  </div>
                </details>
                {binding.artifactStatus !== "PROPOSED" ? (
                  <p className="harness-warning">
                    Последняя карточка H1 имеет статус {binding.artifactStatus}:
                    повторное решение вернёт 409. Дождитесь перегенерации после
                    REQUEST_CHANGES.
                  </p>
                ) : null}
              </div>
            ) : null}
            <HuntReviewDetail
              card={selected}
              note={note}
              onNoteChange={setNote}
              linkedCustomerId={linkedCustomerId}
              customers={customers}
              onLinkedCustomerChange={setLinkedCustomerId}
              assetName={assetName}
              onAssetNameChange={setAssetName}
              assetScope={assetScope}
              onAssetScopeChange={setAssetScope}
              canDecide={controls.canDecide}
              busy={controls.busy}
              onDecide={submit}
              showRequestChanges={Boolean(binding)}
              onRequestChanges={binding ? () => submit("REQUEST_CHANGES") : undefined}
              decisionStatus={decisionStatus}
              assessmentSlot={
                binding?.assessment
                  ? (
                      <HarnessHypothesisAssessment
                        assessment={binding.assessment}
                        starterHunt={binding.starterHunt ?? null}
                      />
                    )
                  : undefined
              }
              assessmentFallbackNote={
                binding && !binding.assessment
                  ? binding.v2Invalid
                    ? "Оценка v2 недоступна: артефакт не прошёл проверку"
                    : "Карточка v1 · оценка недоступна"
                  : undefined
              }
            />
          </>
        ) : (
          <div className="rounded-[20px] bg-surface p-2 shadow-[var(--shadow-card)]">
            <EmptyState
              variant="first-use"
              align="center"
              size="sm"
              title="Выберите гипотезу из очереди"
              description="Слева — карточки, ожидающие решения ревьюера."
            >
              <p className="m-0 text-[12px] text-fg-muted">выберите карточку</p>
            </EmptyState>
          </div>
        )}
      </section>
    </div>
  );

  const h2Panel = (
    <div
      className="harness-review-tab-panel"
      id="harness-review-panel-h2"
      aria-label="H2 итоги охоты"
    >
      {harnessRunsQuery.status === "error" ? (
        <ErrorBanner error={harnessRunsQuery.error} />
      ) : null}
      <HarnessReviewPanels
        tab="h2"
        customerId={customerId ?? ""}
        context={context}
        runs={harnessRuns}
        timelines={timelines}
        currentUserId={currentUserId}
        canReview={canDecide}
        pendingRunIds={pendingRunIds}
        failedRunIds={failedRunIds}
        onRetry={retryHarness}
        onNotice={(message: string) => {
          setNotice(message);
        }}
      />
    </div>
  );

  const h3Panel = (
    <div
      className="harness-review-tab-panel"
      id="harness-review-panel-h3"
      aria-label="H3 черновик отчёта"
    >
      {harnessRunsQuery.status === "error" ? (
        <ErrorBanner error={harnessRunsQuery.error} />
      ) : null}
      <HarnessReviewPanels
        tab="h3"
        customerId={customerId ?? ""}
        context={context}
        runs={harnessRuns}
        timelines={timelines}
        currentUserId={currentUserId}
        canReview={canDecide}
        pendingRunIds={pendingRunIds}
        failedRunIds={failedRunIds}
        onRetry={retryHarness}
        onNotice={(message: string) => {
          setNotice(message);
        }}
      />
    </div>
  );

  const tabItems: TabItem[] = [
    {
      value: "h1",
      label: "Гипотезы · H1",
      count: rows.length,
      testId: "harness-review-tab-h1",
      content: h1Panel,
    },
    {
      value: "h2",
      label: "Итоги охоты · H2",
      count: harnessRuns.length,
      testId: "harness-review-tab-h2",
      content: h2Panel,
    },
    {
      value: "h3",
      label: "Отчёт · H3",
      count: draftCount,
      testId: "harness-review-tab-h3",
      content: h3Panel,
    },
  ];

  return (
    <div className="page harness-review-page" data-testid="hunt-review-queue-page">
      <header className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div className="flex flex-col gap-1">
          <h1>Ревью охоты</h1>
          <p className="m-0 text-[13px] text-fg-muted">
            Очереди H1–H3: принять, доработать или отклонить с заметкой и привязкой.
          </p>
        </div>
        {tab === "h1" && selected ? (
          <Link
            to={`/hunt-hypotheses/${selected.id}`}
            title="Карточка гипотезы целиком — на отдельном листе"
            className="inline-flex h-8 shrink-0 items-center rounded-full bg-surface px-3 text-[13px] font-medium text-fg shadow-[var(--shadow-btn-secondary)] transition hover:bg-[var(--hover-bg)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--select)] focus-visible:ring-offset-2"
            data-testid="hunt-review-open-card"
          >
            Открыть карточку
          </Link>
        ) : null}
      </header>

      {notice ? (
        <p className="notice" data-testid="hunt-review-notice" role="status">
          {notice}
        </p>
      ) : null}
      {formError ? <ErrorBanner error={new Error(formError)} /> : null}
      {decide.error && !formError ? <ErrorBanner error={decide.error} /> : null}
      {decideH1.error && !formError ? <ErrorBanner error={decideH1.error} /> : null}

      {tab === "h1" && harnessFailed ? <HarnessTimelineError onRetry={retryHarness} /> : null}

      <Tabs
        items={tabItems}
        value={tab}
        onValueChange={(value) => {
          setTab(value as ReviewTab);
          setFormError(null);
          setNotice(null);
        }}
        variant="underline"
        label="Гейты ревью"
      />

    </div>
  );
}
