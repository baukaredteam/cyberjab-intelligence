import { EmptyState, LoadingState } from "../../components/states";
import type { H2DecisionOut, H3DecisionOut, RunTimelineView, RunView } from "./api";
import type { HarnessQueryContext } from "./hooks";
import { HarnessH2Panel } from "./HarnessH2Panel";
import { HarnessReportDraftPanel } from "./HarnessReportDraftPanel";

export function HarnessReviewPanels({
  tab,
  customerId,
  context,
  runs,
  timelines,
  currentUserId,
  canReview,
  onNotice,
}: {
  readonly tab: "h2" | "h3";
  readonly customerId: string;
  readonly context: HarnessQueryContext;
  readonly runs: readonly RunView[];
  readonly timelines: ReadonlyMap<string, RunTimelineView>;
  readonly currentUserId: string | null;
  readonly canReview: boolean;
  readonly onNotice: (message: string) => void;
}) {
  const stage = tab === "h2" ? "H2" : "H3";
  const waiting = runs.filter(
    (run) => run.status === "WAITING_HUMAN" && run.currentStage === stage,
  );
  const waitingWithTimeline = waiting.filter((run) => timelines.has(run.id));

  if (waiting.length > 0 && waitingWithTimeline.length === 0) {
    return <LoadingState label={`Загрузка ${stage}…`} />;
  }
  if (waitingWithTimeline.length === 0) {
    return (
      <div data-testid={`harness-${tab}-empty`}>
        <EmptyState
          title={tab === "h2" ? "Нет итогов на H2" : "Нет черновиков на H3"}
          hint={
            tab === "h2"
              ? "Итоги охоты появятся здесь после ручного ввода ANALYST на стадии S6."
              : "Черновик отчёта появится здесь после S7 и ожидания H3."
          }
        />
      </div>
    );
  }

  return (
    <div className="harness-review-stack" data-testid={`harness-${tab}-panels`}>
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
            onDecided={(out: H3DecisionOut) =>
              onNotice(
                out.memoryDeferred
                  ? `H3 ${out.decision}: MEMORY_CANDIDATE_DEFERRED · отчёт DRAFT · 0 доставок.`
                  : `H3 ${out.decision}: HUNT_REPORT DRAFT · memory.accept ${out.memoryRecordIds.length} · 0 доставок.`,
              )
            }
          />
        );
      })}
    </div>
  );
}
