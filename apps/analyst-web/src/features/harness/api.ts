import { postJson, request, type RequestContext } from "../../api/client";
import type { components } from "../../api/generated";

const API = "/api/analyst/v1";

export type RunView = components["schemas"]["RunView"];
export type RunTimelineView = components["schemas"]["RunTimelineView"];
export type RunEventView = components["schemas"]["RunEventView"];
export type ArtifactView = components["schemas"]["ArtifactView"];
export type GateResultView = components["schemas"]["GateResultView"];
export type RunCreateRequest = components["schemas"]["RunCreateRequest"];
export type BudgetSpec = components["schemas"]["BudgetSpec"];
export type AdvanceRequest = components["schemas"]["AdvanceRequest"];
export type AdvanceArtifact = components["schemas"]["AdvanceArtifact"];
export type AdvanceOut = components["schemas"]["AdvanceOut"];
export type CancelRunRequest = components["schemas"]["CancelRunRequest"];
export type RunContextDraft = components["schemas"]["RunContextDraft"];
export type HuntOutcomeIntake = components["schemas"]["HuntOutcomeIntake"];
export type HuntOutcome = components["schemas"]["HuntOutcome"];
export type OutcomeRecordOut = components["schemas"]["OutcomeRecordOut"];
export type ArtifactRef = components["schemas"]["ArtifactRef"];
export type H1DecisionRequest = components["schemas"]["H1DecisionRequest"];
export type H1DecisionOut = components["schemas"]["H1DecisionOut"];
export type H2DecisionRequest = components["schemas"]["H2DecisionRequest"];
export type H2DecisionOut = components["schemas"]["H2DecisionOut"];
export type H3DecisionRequest = components["schemas"]["H3DecisionRequest"];
export type H3DecisionOut = components["schemas"]["H3DecisionOut"];

export type HitDisposition = "TP" | "FP" | "BENIGN" | "UNDETERMINED";
export type HuntOutcomeType =
  | "VISIBILITY_GAP"
  | "DETECTION_OPPORTUNITY"
  | "SUSPICIOUS_SECURITY_EVENT"
  | "HUNT_OPPORTUNITY";
export type HuntVerdict = "SUPPORTED" | "REFUTED" | "INCONCLUSIVE";

export type PlanWindow = {
  readonly start: string;
  readonly end: string;
  readonly retentionBound: string;
};

export type PlanRequirement = {
  readonly dataComponent: string;
  readonly available: boolean;
  readonly source: string;
  readonly fields?: readonly string[] | undefined;
};

export type PlanStory = {
  readonly id: string;
  readonly techniqueId: string;
  readonly proposalContentDigest: string;
  readonly methodology: string;
  readonly expectedMalicious: string;
  readonly expectedBenign: string;
};

export type HuntPlan = {
  readonly schemaVersion: 1 | 2;
  readonly customerId: string;
  readonly runId: string;
  readonly hypothesisRef: ArtifactRef;
  readonly inventoryRevisionId: string;
  readonly window: PlanWindow;
  readonly requirements: readonly PlanRequirement[];
  readonly telemetryGaps: readonly string[];
  readonly feasibility: "GO" | "CONDITIONAL" | "NO-GO";
  readonly conditions: readonly string[];
  readonly stories: readonly PlanStory[];
  readonly validationPlan: string;
  readonly intelQuestion: string;
  readonly reworkRound: number;
  readonly reviewNote?: string | null;
};

export type QueryDraft = {
  readonly schemaVersion: 1;
  readonly customerId: string;
  readonly runId: string;
  readonly storyId: string;
  readonly dialect: "AQL";
  readonly query: string;
  readonly staticCheck: "PASS" | "FAIL";
  readonly checkDetails: readonly string[];
  readonly inventoryRevisionId: string;
  readonly queryDigest: string;
};

export type QueryDraftBatch = {
  readonly schemaVersion: 1;
  readonly customerId: string;
  readonly runId: string;
  readonly planRef: ArtifactRef;
  readonly drafts: readonly QueryDraft[];
  readonly reworkRound: number;
  readonly reviewNote?: string | null;
};

export type DispositionCounts = {
  readonly TP: number;
  readonly FP: number;
  readonly BENIGN: number;
  readonly UNDETERMINED: number;
};

export type ReportCoverage = {
  readonly windowStart: string;
  readonly windowEnd: string;
  readonly coverageConfirmed: boolean;
  readonly plannedWindowCovered: boolean;
  readonly allStoriesExecuted: boolean;
  readonly dispositionCounts: DispositionCounts;
  readonly hits: number;
  readonly queriesRun: readonly string[];
  readonly reasonCodes: readonly string[];
};

export type ReportSection = {
  readonly heading: string;
  readonly body: string;
  readonly artifactRefs: readonly ArtifactRef[];
};

export type HuntReportDraft = {
  readonly schemaVersion: 1;
  readonly customerId: string;
  readonly runId: string;
  readonly title: string;
  readonly sections: readonly ReportSection[];
  readonly verdict: HuntVerdict;
  readonly coverage: ReportCoverage;
  readonly typedOutcomes: readonly HuntOutcomeType[];
  readonly openQuestions: readonly string[];
  readonly escalation: boolean;
  readonly disclaimer: string;
  readonly status: "DRAFT";
};

export type MemoryLinkCandidate = {
  readonly type: "DERIVED_FROM" | "SUPPORTS" | "CONTRADICTS" | "SUPERSEDES" | "RELATES_TO";
  readonly toRecordId: string;
  readonly toRevisionId: string;
};

export type MemoryCandidate = {
  readonly entityType: "HYPOTHESIS" | "CLAIM";
  readonly statement: string;
  readonly uncertainty: "LOW" | "MODERATE" | "HIGH";
  readonly epistemicClass: "OBSERVATION" | "DECISION";
  readonly sourceRefs: readonly ArtifactRef[];
  readonly linkCandidates: readonly MemoryLinkCandidate[];
  readonly retentionDays: number;
};

export type MemoryCandidateBatch = {
  readonly schemaVersion: 1;
  readonly customerId: string;
  readonly runId: string;
  readonly candidates: readonly MemoryCandidate[];
};

export const UI_RUN_BUDGET: BudgetSpec = {
  maxTokens: 2000,
  maxCost: 1,
  maxToolCalls: 60,
  maxStages: 20,
};

function harnessBase(customerId: string): string {
  return `${API}/customers/${customerId}/harness`;
}

function runBase(customerId: string, runId: string): string {
  return `${harnessBase(customerId)}/runs/${runId}`;
}

export function fetchHarnessRuns(
  customerId: string,
  context: RequestContext,
): Promise<RunView[]> {
  return request<RunView[]>(`${harnessBase(customerId)}/runs`, context, {
    limit: 50,
    offset: 0,
  });
}

export function fetchRunTimeline(
  customerId: string,
  runId: string,
  context: RequestContext,
): Promise<RunTimelineView> {
  return request<RunTimelineView>(`${runBase(customerId, runId)}/timeline`, context);
}

export function fetchReportRunContext(
  customerId: string,
  reportId: string,
  context: RequestContext,
): Promise<RunContextDraft> {
  return request<RunContextDraft>(
    `${harnessBase(customerId)}/report-run-context`,
    context,
    { report_id: reportId },
  );
}

export function createHarnessRun(
  customerId: string,
  body: RunCreateRequest,
  context: RequestContext,
): Promise<RunView> {
  return postJson<RunView>(`${harnessBase(customerId)}/runs`, context, body);
}

export function advanceHarnessRun(
  customerId: string,
  runId: string,
  body: AdvanceRequest,
  context: RequestContext,
): Promise<AdvanceOut> {
  return postJson<AdvanceOut>(`${runBase(customerId, runId)}/advance`, context, body);
}

export function cancelHarnessRun(
  customerId: string,
  runId: string,
  body: CancelRunRequest,
  context: RequestContext,
): Promise<RunView> {
  return postJson<RunView>(`${runBase(customerId, runId)}/cancel`, context, body);
}

export function recordHarnessOutcome(
  customerId: string,
  runId: string,
  body: HuntOutcomeIntake,
  context: RequestContext,
): Promise<OutcomeRecordOut> {
  return postJson<OutcomeRecordOut>(
    `${runBase(customerId, runId)}/outcome`,
    context,
    body,
  );
}

export function decideHarnessH1(
  customerId: string,
  runId: string,
  body: H1DecisionRequest,
  context: RequestContext,
): Promise<H1DecisionOut> {
  return postJson<H1DecisionOut>(
    `${runBase(customerId, runId)}/h1/decisions`,
    context,
    body,
  );
}

export function decideHarnessH2(
  customerId: string,
  runId: string,
  body: H2DecisionRequest,
  context: RequestContext,
): Promise<H2DecisionOut> {
  return postJson<H2DecisionOut>(
    `${runBase(customerId, runId)}/h2/decisions`,
    context,
    body,
  );
}

export function decideHarnessH3(
  customerId: string,
  runId: string,
  body: H3DecisionRequest,
  context: RequestContext,
): Promise<H3DecisionOut> {
  return postJson<H3DecisionOut>(
    `${runBase(customerId, runId)}/h3/decisions`,
    context,
    body,
  );
}

export function buildRunContextBody(
  run: RunView,
  draft: RunContextDraft,
): Record<string, unknown> {
  return {
    schemaVersion: 1,
    customerId: run.customerId,
    runId: run.id,
    trigger: draft.trigger,
    reportId: draft.reportId,
    reportRevisionId: draft.reportRevisionId,
    reportDigest: draft.reportDigest,
    profileRevisionId: draft.profileRevisionId,
    profileDigest: draft.profileDigest,
    inventoryRevisionId: draft.inventoryRevisionId,
    inventoryDigest: draft.inventoryDigest,
    relevance: draft.relevance,
    scope: draft.scope,
    budget: run.budgetLimits,
    stageSetVersion: draft.stageSetVersion,
  };
}
