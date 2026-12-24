import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { huntReviewControls } from "../../pages/HuntReviewQueuePage";
import type {
  ArtifactView,
  GateResultView,
  H3DecisionOut,
  RunTimelineView,
  RunView,
} from "./api";
import { HarnessH3Result } from "./HarnessH3Result";
import { HarnessReportDraftPanel } from "./HarnessReportDraftPanel";
import { HarnessReviewPanels, h3QueueNotice } from "./HarnessReviewPanels";
import { harnessInvalidationKeys } from "./hooks";

const CONTEXT = { identity: "reviewer@example.test", devEmail: "reviewer@example.test" };

function h3Result(overrides: Partial<H3DecisionOut> = {}): H3DecisionOut {
  const base = {
    run: {
      id: "00000000-0000-4000-8000-000000000010",
      customerId: "00000000-0000-4000-8000-000000000001",
      triggerKind: "REPORT_REVISION",
      triggerRef: {},
      requestedBy: "00000000-0000-4000-8000-000000000011",
      status: "COMPLETED",
      currentStage: "DONE",
      revisionId: "00000000-0000-4000-8000-000000000012",
      idempotencyKey: "a".repeat(64),
      budgetLimits: { maxCost: 1, maxStages: 20, maxTokens: 2000, maxToolCalls: 60 },
      budgetSpent: { maxCost: 0, maxStages: 12, maxTokens: 0, maxToolCalls: 0 },
      createdAt: "2026-12-23T00:00:00Z",
      updatedAt: "2026-12-23T00:00:00Z",
    },
    gateResult: {
      id: "00000000-0000-4000-8000-000000000013",
      customerId: "00000000-0000-4000-8000-000000000001",
      runId: "00000000-0000-4000-8000-000000000010",
      artifactId: "00000000-0000-4000-8000-000000000014",
      gate: "H3",
      outcome: "REJECT",
      reasonCode: "HUMAN_REJECTED",
      details: {},
      decidedBy: "00000000-0000-4000-8000-000000000015",
      decidedAt: "2026-12-23T00:00:00Z",
    },
    decision: "REJECT",
    artifactId: "00000000-0000-4000-8000-000000000014",
    artifactDigest: "c".repeat(64),
    verdict: "SUPPORTED",
    escalation: true,
    memoryRecordIds: [],
    memoryDeferred: false,
    productId: null,
    productRevisionId: null,
    feedbackIds: [],
    round: 1,
  };
  return { ...base, ...overrides } as unknown as H3DecisionOut;
}

const REJECTED_ARTIFACT = {
  id: "00000000-0000-4000-8000-000000000101",
  revisionId: "00000000-0000-4000-8000-000000000102",
  customerId: "cust-1",
  runId: "run-1",
  stage: "S7",
  artifactType: "HUNT_REPORT_DRAFT",
  schemaVersion: 1,
  parentArtifactId: null,
  body: {
    title: "Отчёт охоты",
    verdict: "SUPPORTED",
    escalation: false,
    disclaimer: "внешний отчёт ≠ локальная валидация",
    coverage: {
      windowStart: "2026-12-16T00:00:00Z",
      windowEnd: "2026-12-23T00:00:00Z",
      coverageConfirmed: true,
      plannedWindowCovered: true,
      allStoriesExecuted: true,
    },
    sections: [{ heading: "S1", body: "Тезис", artifactRefs: [] }],
    typedOutcomes: [],
    openQuestions: [],
  },
  digest: "d".repeat(64),
  status: "REJECTED",
  createdBy: "user-analyst",
  createdAt: "2026-12-23T00:00:00Z",
  updatedAt: "2026-12-23T00:00:00Z",
  reportId: null,
  reportRevisionId: null,
  reportDigest: null,
  profileRevisionId: null,
  inventoryRevisionId: null,
} as unknown as ArtifactView;

const REJECTED_GATE = {
  id: "00000000-0000-4000-8000-000000000104",
  customerId: "cust-1",
  runId: "run-1",
  artifactId: REJECTED_ARTIFACT.id,
  gate: "H3",
  outcome: "REJECT",
  reasonCode: "HUMAN_REJECTED",
  details: {},
  decidedBy: "user-reviewer",
  decidedAt: "2026-12-23T00:00:00Z",
} as unknown as GateResultView;

const COMPLETED_RUN = {
  id: "run-1",
  customerId: "cust-1",
  triggerKind: "REPORT_REVISION",
  triggerRef: {},
  requestedBy: "user-analyst",
  status: "COMPLETED",
  currentStage: "DONE",
  revisionId: "00000000-0000-4000-8000-000000000103",
  idempotencyKey: "a".repeat(64),
  budgetLimits: { maxCost: 1, maxStages: 20, maxTokens: 2000, maxToolCalls: 60 },
  budgetSpent: { maxCost: 0, maxStages: 12, maxTokens: 0, maxToolCalls: 0 },
  createdAt: "2026-12-23T00:00:00Z",
  updatedAt: "2026-12-23T00:00:00Z",
} as unknown as RunView;

const REJECTED_TIMELINE = {
  artifacts: [REJECTED_ARTIFACT],
  events: [],
  gateResults: [REJECTED_GATE],
  run: COMPLETED_RUN,
} as unknown as RunTimelineView;

const WAITING_H3_RUN = {
  ...COMPLETED_RUN,
  id: "run-2",
  status: "WAITING_HUMAN",
  currentStage: "H3",
} as unknown as RunView;

describe("M11 H-08 review P2-1: targeted harness invalidation", () => {
  it("invalidates only the decided run's timeline, not the tenant-wide prefix", () => {
    const keys = harnessInvalidationKeys(CONTEXT, "cust-1", "run-1");
    expect(keys).toContainEqual(["harness-runs", CONTEXT.identity, "cust-1"]);
    expect(keys).toContainEqual([
      "harness-timeline",
      CONTEXT.identity,
      "cust-1",
      "run-1",
    ]);
    expect(keys).toContainEqual(["hunt-queue", CONTEXT.identity, "cust-1"]);
    expect(keys).toContainEqual(["hunt-hypothesis", CONTEXT.identity, "cust-1"]);
    expect(keys).not.toContainEqual(["harness-timeline", CONTEXT.identity, "cust-1"]);
  });

  it("does not invalidate any timeline when the mutation has no runId", () => {
    const keys = harnessInvalidationKeys(CONTEXT, "cust-1");
    expect(keys).toContainEqual(["harness-runs", CONTEXT.identity, "cust-1"]);
    expect(keys.filter((key) => key.includes("harness-timeline"))).toEqual([]);
  });
});

describe("M11 H-08 review P2-3: H3 REJECT shows factual state", () => {
  it("shows the rejected gate, no product, no memory writes and 0 deliveries", () => {
    const html = renderToStaticMarkup(<HarnessH3Result result={h3Result()} />);
    expect(html).toContain("H3 REJECT");
    expect(html).toContain("HUMAN_REJECTED");
    expect(html).toContain("не публиковался");
    expect(html).toContain("память не записывалась");
    expect(html).toContain("0 доставок");
    expect(html).not.toContain("memory.accept");
    expect(html).not.toContain("DRAFT создан");
    expect(html).not.toContain("остаётся DRAFT");
  });

  it("builds factual queue notices for REJECT, ACCEPT without revision and ACCEPT with revision", () => {
    const rejected = h3QueueNotice(h3Result());
    expect(rejected).toContain("H3 REJECT");
    expect(rejected).toContain("HUNT_REPORT не создан");
    expect(rejected).toContain("память не записана");
    expect(rejected).toContain("0 доставок");
    expect(rejected).not.toContain("memory.accept");
    expect(rejected).not.toContain("HUNT_REPORT DRAFT");

    const deferred = h3QueueNotice(
      h3Result({ decision: "ACCEPT", memoryDeferred: true }),
    );
    expect(deferred).toContain("MEMORY_CANDIDATE_DEFERRED");
    expect(deferred).not.toContain("memory.accept");

    const accepted = h3QueueNotice(
      h3Result({
        decision: "ACCEPT",
        memoryDeferred: false,
        memoryRecordIds: [
          "00000000-0000-4000-8000-000000000021",
          "00000000-0000-4000-8000-000000000022",
        ] as unknown as H3DecisionOut["memoryRecordIds"],
      }),
    );
    expect(accepted).toContain("HUNT_REPORT DRAFT");
    expect(accepted).toContain("memory.accept 2");
    expect(accepted).toContain("0 доставок");
  });

  it("renders the rejected report panel without a DRAFT presentation", () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const html = renderToStaticMarkup(
      <QueryClientProvider client={queryClient}>
        <HarnessReportDraftPanel
          customerId="cust-1"
          context={CONTEXT}
          run={COMPLETED_RUN}
          timeline={REJECTED_TIMELINE}
          currentUserId="user-reviewer"
          canReview
        />
      </QueryClientProvider>,
    );
    expect(html).toContain('data-testid="harness-report-draft"');
    expect(html).toContain("H3 REJECT");
    expect(html).toContain("HUMAN_REJECTED");
    expect(html).toContain("не публиковался");
    expect(html).toContain("память не записывалась");
    expect(html).toContain("0 доставок");
    expect(html).not.toContain("остаётся DRAFT");
    expect(html).not.toContain("Черновик · 0 доставок");
    expect(html).not.toContain("HUNT_REPORT DRAFT создан");
    expect(html).not.toContain("memory.accept");
  });
});

describe("M11 H-08 review P2-4: timeline failure does not block M10 decisions", () => {
  it("keeps M10 decisions enabled once a failed timeline has settled", () => {
    expect(
      huntReviewControls({
        binding: false,
        harnessSettled: true,
        canDecide: true,
        pending: false,
      }),
    ).toEqual({ canDecide: true, busy: false });
    expect(
      huntReviewControls({
        binding: false,
        harnessSettled: false,
        canDecide: true,
        pending: false,
      }),
    ).toEqual({ canDecide: false, busy: true });
    expect(
      huntReviewControls({
        binding: true,
        harnessSettled: false,
        canDecide: true,
        pending: false,
      }),
    ).toEqual({ canDecide: true, busy: false });
  });

  it("shows the harness timeline error with retry instead of an endless loader", () => {
    const html = renderToStaticMarkup(
      <HarnessReviewPanels
        tab="h3"
        customerId="cust-1"
        context={CONTEXT}
        runs={[WAITING_H3_RUN]}
        timelines={new Map()}
        currentUserId="user-reviewer"
        canReview
        pendingRunIds={[]}
        failedRunIds={["run-2"]}
        onRetry={() => {}}
        onNotice={() => {}}
      />,
    );
    expect(html).toContain('data-testid="harness-timeline-error"');
    expect(html).toContain('data-testid="harness-timeline-retry"');
    expect(html).toContain("Повторить");
    expect(html).not.toContain("Загрузка H3");
  });
});
