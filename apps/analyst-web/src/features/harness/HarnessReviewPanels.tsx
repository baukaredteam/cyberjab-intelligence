import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import type { H2DecisionOut, H3DecisionOut, RunTimelineView, RunView } from "./api";
import { h3QueueNotice } from "./h3Notices";
import type { HarnessQueryContext } from "./hooks";
import { HarnessH2Panel } from "./HarnessH2Panel";
import { HarnessReportDraftPanel } from "./HarnessReportDraftPanel";

export { h3QueueNotice } from "./h3Notices";

export function HarnessTimelineError({
  message,
  onRetry,
}: {
  readonly message?: string;
  readonly onRetry: () => void;
}) {
  return (
    <div className="harness-timeline-error" data-testid="harness-timeline-error" role="alert">
      <ErrorBanner
        error={
          new Error(
            message ??
              "Не удалось загрузить harness timeline. Решения по M10-гипотезам доступны; повторите загрузку harness.",
          )
        }
      />
      <button
        type="button"
        className="primary"
        data-testid="harness-timeline-retry"
        onClick={onRetry}
      >
        Повторить загрузку harness
      </button>
    </div>
  );
}

export function HarnessReviewPanels({
  tab,
  customerId,
  context,
  runs,
  timelines,
  currentUserId,
  canReview,
  pendingRunIds,
  failedRunIds,
  onRetry,
  onNotice,
}: {
  readonly tab: "h2" | "h3";
  readonly customerId: string;
  readonly context: HarnessQueryContext;
  readonly runs: readonly RunView[];
  readonly timelines: ReadonlyMap<string, RunTimelineView>;
  readonly currentUserId: string | null;
  readonly canReview: boolean;
  readonly pendingRunIds: readonly string[];
  readonly failedRunIds: readonly string[];
  readonly onRetry: () => void;
  readonly onNotice: (message: string) => void;
}) {
  const stage = tab === "h2" ? "H2" : "H3";
  const waiting = runs.filter(
    (run) => run.status === "WAITING_HUMAN" && run.currentStage === stage,
  );
  const waitingWithTimeline = waiting.filter((run) => timelines.has(run.id));
  const waitingFailed = waiting.filter(
    (run) => !timelines.has(run.id) && failedRunIds.includes(run.id),
  );
  const waitingPending = waiting.filter(
    (run) => !timelines.has(run.id) && pendingRunIds.includes(run.id),
  );
  const errorBlock =
    waitingFailed.length > 0 ? (
      <HarnessTimelineError
        message={`Не удалось загрузить harness timeline (${waitingFailed.length} run). Решения по M10-гипотезам доступны; повторите загрузку harness.`}
        onRetry={onRetry}
      />
    ) : null;

  if (waitingWithTimeline.length === 0) {
    if (errorBlock) {
      return errorBlock;
    }
    if (waiting.length > 0) {
      return <LoadingState label={`Загрузка ${stage}…`} />;
    }
    return (
      <div data-testid={`harness-${tab}-empty`}>
        <EmptyState
          title={tab === "h2" ? "Нет итогов на H2" : "Нет черновиков на H3"}
          hint={
            tab === "h2"
              ? "Итоги появятся после ручного ввода ANALYST на стадии S6."
              : "Черновик появится после S7 и ожидания H3."
          }
          chips={tab === "h2" ? ["итоги охоты", "H2"] : ["черновик отчёта", "H3"]}
        />
      </div>
    );
  }

  return (
    <div className="harness-review-stack" data-testid={`harness-${tab}-panels`}>
      {errorBlock}
      {waitingPending.length > 0 ? <LoadingState label={`Загрузка ${stage}…`} /> : null}
      {waitingWithTimeline.map((run) => {
        const timeline = timelines.get(run.id);
        if (!timeline) {
          return null;
        }
        return tab === "h2" ? (
          <HarnessH2Panel
            key={run.id}
            customerId={customerId}
            context={context}
            run={run}
            timeline={timeline}
            currentUserId={currentUserId}
            canReview={canReview}
            onDecided={(out: H2DecisionOut) =>
              onNotice(
                `H2 ${out.decision}: run ${out.run.currentStage} · ${out.run.status} · вердикт ${out.verdict}.`,
              )
            }
          />
        ) : (
          <HarnessReportDraftPanel
            key={run.id}
            customerId={customerId}
            context={context}
            run={run}
            timeline={timeline}
            currentUserId={currentUserId}
            canReview={canReview}
            onDecided={(out: H3DecisionOut) => onNotice(h3QueueNotice(out))}
          />
        );
      })}
    </div>
  );
}
