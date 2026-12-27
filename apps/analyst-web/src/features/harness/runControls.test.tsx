import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { RunTimelineView, RunView } from "./api";
import {
  HarnessRunDetails,
  HarnessRunSummary,
  harnessTimelineStats,
} from "./HarnessTimeline";
import { advanceLabel, runPrimaryAction } from "./labels";

const RUN_ID = "30000000-0000-4000-8000-000000000004";
const REPORT_ID = "30000000-0000-4000-8000-000000000001";
const REVISION_ID = "30000000-0000-4000-8000-000000000002";
const DIGEST = "a".repeat(64);

function run(overrides: Partial<RunView> = {}): RunView {
  return {
    id: RUN_ID,
    customerId: "30000000-0000-4000-8000-000000000009",
    triggerKind: "REPORT_REVISION",
    triggerRef: { reportId: REPORT_ID, reportRevisionId: REVISION_ID, reportDigest: DIGEST },
    requestedBy: "30000000-0000-4000-8000-000000000010",
    status: "WAITING_HUMAN",
    currentStage: "H1",
    revisionId: "30000000-0000-4000-8000-000000000011",
    idempotencyKey: "b".repeat(64),
    budgetLimits: { maxCost: 1, maxStages: 20, maxTokens: 2000, maxToolCalls: 60 },
    budgetSpent: { maxCost: 0, maxStages: 5, maxTokens: 0, maxToolCalls: 13 },
    createdAt: "2026-12-25T10:00:00Z",
    updatedAt: "2026-12-25T10:00:00Z",
    ...overrides,
  } as RunView;
}

function timeline(currentStage: RunView["currentStage"] = "H1"): RunTimelineView {
  return {
    run: run({ currentStage }),
    artifacts: [
      {
        id: "30000000-0000-4000-8000-000000000021",
        artifactType: "RUN_CONTEXT",
        stage: "S0",
        status: "ACCEPTED",
        digest: DIGEST,
        body: {},
        createdAt: "2026-12-25T10:00:00Z",
      },
      {
        id: "30000000-0000-4000-8000-000000000022",
        artifactType: "HUNT_PLAN",
        stage: "S3",
        status: "PROPOSED",
        digest: DIGEST,
        body: {},
        createdAt: "2026-12-25T10:01:00Z",
      },
    ],
    gateResults: [
      {
        id: "30000000-0000-4000-8000-000000000031",
        gate: "G0",
        outcome: "PASS",
        reasonCode: null,
        details: {},
        decidedAt: "2026-12-25T10:00:00Z",
      },
      {
        id: "30000000-0000-4000-8000-000000000032",
        gate: "H1",
        outcome: "ACCEPT",
        reasonCode: null,
        details: {},
        decidedAt: "2026-12-25T10:02:00Z",
      },
      {
        id: "30000000-0000-4000-8000-000000000033",
        gate: "H1",
        outcome: "REQUEST_CHANGES",
        reasonCode: null,
        details: {},
        decidedAt: "2026-12-25T10:03:00Z",
      },
    ],
    events: [
      {
        id: "30000000-0000-4000-8000-000000000041",
        seq: 1,
        eventType: "RUN_CREATED",
        stage: null,
        occurredAt: "2026-12-25T10:00:00Z",
        actorKind: "human",
        payload: {},
      },
    ],
  } as unknown as RunTimelineView;
}

describe("run primary action matrix", () => {
  it.each([
    ["WAITING_HUMAN", "H1", "review"],
    ["WAITING_HUMAN", "H2", "review"],
    ["WAITING_HUMAN", "H3", "review"],
    ["RUNNING", "S0", "advance"],
    ["RUNNING", "S1", "advance"],
    ["RUNNING", "S4", "advance"],
    ["RUNNING", "S7", "advance"],
    ["RUNNING", "S6", "outcome"],
    ["COMPLETED", "DONE", "none"],
    ["CANCELLED", "S0", "none"],
    ["FAILED", "S2", "none"],
    ["NO_GO", "DONE", "none"],
  ] as const)("%s at %s -> %s", (status, stage, expected) => {
    expect(runPrimaryAction(run({ status, currentStage: stage }))).toBe(expected);
  });

  it("uses human verbs for the advance action", () => {
    expect(advanceLabel("S0")).toBe("Зафиксировать контекст");
    expect(advanceLabel("S4")).toBe("Следующий этап");
    expect(advanceLabel("S7")).toBe("Сформировать черновик отчёта");
  });
});

describe("HarnessRunSummary", () => {
  it("leads with the report title, one human status with code, stage and budget", () => {
    const html = renderToStaticMarkup(
      <HarnessRunSummary run={run()} reportTitle="Отчёт о PowerShell в сервисах" />,
    );
    expect(html).toContain('data-testid="harness-run-title">Отчёт о PowerShell в сервисах<');
    expect(html).toContain('data-testid="harness-run-status"');
    expect(html).toContain("Ждёт ревью");
    expect(html).toContain("WAITING_HUMAN");
    expect(html).toContain("data-testid=\"harness-run-stage\"");
    expect(html).toMatch(/<strong[^>]*>H1<\/strong> · Ревью гипотез/);
    expect(html).toContain("Этапов: 5 из 20");
    expect(html).toContain("Инструментов: 13 из 60");
    expect(html.match(/data-testid="harness-run-status"/g)).toHaveLength(1);

    const withTimeline = renderToStaticMarkup(
      <HarnessRunSummary run={run()} reportTitle="Отчёт" timeline={timeline()} />,
    );
    expect(withTimeline).toContain('data-testid="harness-gate-item"');
    expect(withTimeline).toContain('data-testid="harness-checks-list"');
  });

  it("keeps the run UUID, digest and idempotency key behind closed technical details", () => {
    const html = renderToStaticMarkup(<HarnessRunSummary run={run()} reportTitle="Отчёт" />);
    expect(html).toContain('data-testid="harness-run-technical"');
    const detailsTag = html.match(/<details[^>]*data-testid="harness-run-technical"[^>]*>/)?.[0] ?? "";
    expect(detailsTag).not.toContain(" open");
    const visibleBlock = html.slice(
      html.indexOf(">") + 1,
      html.indexOf("harness-run-technical"),
    );
    expect(visibleBlock).not.toContain(RUN_ID);
    expect(visibleBlock).not.toContain("b".repeat(64));
    expect(html).toContain(RUN_ID);
    expect(html).toContain("b".repeat(64));
  });

  it("falls back to 'Run без отчёта' when there is no report", () => {
    const html = renderToStaticMarkup(
      <HarnessRunSummary
        run={run({ triggerRef: {} })}
        reportTitle=""
      />,
    );
    expect(html).toContain("Run без отчёта");
  });
});

describe("HarnessRunDetails", () => {
  it("is closed by default while keeping stages, gates, artifacts and events in the DOM", () => {
    const html = renderToStaticMarkup(<HarnessRunDetails timeline={timeline()} />);
    const detailsTag = html.match(/<details[^>]*data-testid="harness-details"[^>]*>/)?.[0] ?? "";
    expect(detailsTag).toContain('data-testid="harness-details"');
    expect(detailsTag).not.toContain(" open");
    expect(html).toContain("Детали выполнения ·");
    expect(html).toContain("этапов");
    expect(html).toContain("артефактов");
    expect(html).toContain('data-testid="harness-timeline"');
    expect(html).toContain('data-testid="harness-stage-item"');
    expect(html).toContain('data-testid="harness-artifact-item"');
    expect(html).toContain('data-testid="harness-event-item"');
    expect(html).toContain('data-testid="harness-events-details"');
    expect(html).toContain("Артефакты");
    expect(html).toContain("ID и digest артефакта");
  });

  it("announces each stage status once through the StatusIcon title, without a duplicate sr-only copy", () => {
    const html = renderToStaticMarkup(<HarnessRunDetails timeline={timeline()} />);
    const stageItems = html
      .split('data-testid="harness-stage-item"')
      .slice(1)
      .map((part) => part.slice(0, part.indexOf("</li>")));
    expect(stageItems.length).toBeGreaterThan(0);
    for (const item of stageItems) {
      expect(item).not.toContain('class="sr-only"');
      expect(item.match(/текущая|пройдена|ожидает/g) ?? []).toHaveLength(1);
    }
  });

  it("counts touched stages and artifacts from the timeline data", () => {
    expect(harnessTimelineStats(timeline())).toEqual({
      stages: 3,
      artifacts: 2,
      events: 1,
    });
  });
});
