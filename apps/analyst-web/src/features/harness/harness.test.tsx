import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { H3DecisionOut, HuntOutcome } from "./api";
import { HarnessH3Result } from "./HarnessH3Result";
import { HarnessOutcomeResult } from "./HarnessOutcomeResult";

function outcome(overrides: Partial<HuntOutcome> = {}): HuntOutcome {
  const base = {
    schemaVersion: 1,
    customerId: "00000000-0000-4000-8000-000000000001",
    runId: "00000000-0000-4000-8000-000000000002",
    hypothesisRef: {
      artifactId: "00000000-0000-4000-8000-000000000003",
      digest: "a".repeat(64),
    },
    cardDigest: "b".repeat(64),
    queriesRun: ["story-1", "story-2"],
    window: {
      start: "2026-12-16T00:00:00Z",
      end: "2026-12-23T00:00:00Z",
    },
    dataActuallyQueried: ["windows_sysmon"],
    coverageConfirmed: true,
    hits: [],
    exclusions: [],
    verdict: "SUPPORTED",
    escalate: true,
    typedOutcomes: ["SUSPICIOUS_SECURITY_EVENT", "DETECTION_OPPORTUNITY"],
    validation: {
      schemaVersion: 1,
      computedBy: "CODE",
      plannedStoryIds: ["story-1", "story-2"],
      executedStoryIds: ["story-1", "story-2"],
      allStoriesExecuted: true,
      plannedWindowCovered: true,
      windowWithinRetention: true,
      coverageConfirmed: true,
      hasTruePositive: true,
      hasUndetermined: true,
      untriagedHits: 0,
      dispositionCounts: { TP: 1, FP: 0, BENIGN: 0, UNDETERMINED: 1 },
      verdict: "SUPPORTED",
      escalate: true,
      reasonCodes: ["TRUE_POSITIVE"],
    },
  } satisfies Record<string, unknown>;
  return { ...base, ...overrides } as unknown as HuntOutcome;
}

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
      outcome: "ACCEPT",
      reasonCode: "MEMORY_CANDIDATE_DEFERRED",
      details: {},
      decidedBy: "00000000-0000-4000-8000-000000000015",
      decidedAt: "2026-12-23T00:00:00Z",
    },
    decision: "ACCEPT",
    artifactId: "00000000-0000-4000-8000-000000000014",
    artifactDigest: "c".repeat(64),
    verdict: "SUPPORTED",
    escalation: true,
    memoryRecordIds: [],
    memoryDeferred: true,
    productId: "00000000-0000-4000-8000-000000000016",
    productRevisionId: "00000000-0000-4000-8000-000000000017",
    feedbackIds: [],
    round: 1,
  };
  return { ...base, ...overrides } as unknown as H3DecisionOut;
}

describe("harness result views", () => {
  it("puts the escalation block and SUSPICIOUS_SECURITY_EVENT first", () => {
    const html = renderToStaticMarkup(<HarnessOutcomeResult outcome={outcome()} />);
    expect(html).toContain("SUPPORTED");
    expect(html).toContain('data-testid="harness-outcome-escalation"');
    expect(html.indexOf("harness-outcome-escalation")).toBeLessThan(
      html.indexOf("harness-typed-outcome-item"),
    );
    expect(html.indexOf("SUSPICIOUS_SECURITY_EVENT")).toBeLessThan(
      html.indexOf("DETECTION_OPPORTUNITY"),
    );
    expect(html).toContain("1");
  });

  it("shows MEMORY_CANDIDATE_DEFERRED when H3 had no manual memory revision", () => {
    const html = renderToStaticMarkup(<HarnessH3Result result={h3Result()} />);
    expect(html).toContain("MEMORY_CANDIDATE_DEFERRED");
    expect(html).toContain("0 доставок");
    expect(html).toContain("HUNT_REPORT DRAFT");
  });

  it("shows memory.accept records when H3 accepted an existing revision", () => {
    const html = renderToStaticMarkup(
      <HarnessH3Result
        result={h3Result({
          memoryDeferred: false,
          memoryRecordIds: [
            "00000000-0000-4000-8000-000000000021",
            "00000000-0000-4000-8000-000000000022",
          ],
          gateResult: {
            ...h3Result().gateResult,
            reasonCode: "HUNT_PUBLISHED",
          },
        })}
      />,
    );
    expect(html).not.toContain("MEMORY_CANDIDATE_DEFERRED");
    expect(html).toContain("memory.accept");
    expect(html).toContain("записей памяти 2");
    expect(html).toContain("0 доставок");
  });
});
