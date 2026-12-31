import type {
  ArtifactView,
  GateResultView,
  HuntOutcome,
  HuntPlan,
  HuntReportDraft,
  MemoryCandidateBatch,
  QueryDraftBatch,
  RunEventView,
  RunTimelineView,
  RunView,
} from "./api";
import {
  parseHypothesisAssessment,
  parseStarterHunt,
  type HypothesisAssessment,
  type StarterHunt,
} from "./hypothesis-assessment";
import { HUNT_STATUS_LABELS } from "./labels";

export type HarnessCardBinding = {
  readonly runId: string;
  readonly runStatus: RunView["status"];
  readonly runStage: RunView["currentStage"];
  readonly artifactId: string;
  readonly artifactDigest: string;
  readonly artifactStatus: ArtifactView["status"];
  readonly authorId: string | null;
  readonly hypothesisId: string;
  readonly statement: string;
  readonly techniqueId: string;
  readonly createdAt: string;
  readonly schemaVersion?: 1 | 2 | undefined;
  readonly assessment?: HypothesisAssessment | null | undefined;
  readonly starterHunt?: StarterHunt | null | undefined;
  readonly v2Invalid?: boolean | undefined;
};

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function stringField(record: Record<string, unknown>, key: string): string | null {
  const value = record[key];
  return typeof value === "string" && value.length > 0 ? value : null;
}

function arrayField(record: Record<string, unknown>, key: string): unknown[] {
  const value = record[key];
  return Array.isArray(value) ? value : [];
}

export function shortId(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  return value.length > 12 ? value.slice(0, 8) : value;
}

export function sortArtifacts(artifacts: readonly ArtifactView[]): ArtifactView[] {
  return [...artifacts].sort((left, right) => {
    const byTime = left.createdAt.localeCompare(right.createdAt);
    return byTime !== 0 ? byTime : left.id.localeCompare(right.id);
  });
}

export function latestArtifact(
  artifacts: readonly ArtifactView[],
  artifactType: ArtifactView["artifactType"],
  stage?: ArtifactView["stage"],
  status?: ArtifactView["status"],
): ArtifactView | null {
  const matches = sortArtifacts(artifacts).filter(
    (artifact) =>
      artifact.artifactType === artifactType &&
      (stage === undefined || artifact.stage === stage) &&
      (status === undefined || artifact.status === status),
  );
  return matches.length > 0 ? (matches[matches.length - 1] ?? null) : null;
}

export function sortedGates(gates: readonly GateResultView[]): GateResultView[] {
  return [...gates].sort((left, right) => {
    const byTime = left.decidedAt.localeCompare(right.decidedAt);
    return byTime !== 0 ? byTime : left.id.localeCompare(right.id);
  });
}

export function sortedEvents(events: readonly RunEventView[]): RunEventView[] {
  return [...events].sort((left, right) => left.seq - right.seq);
}

export function buildCardBindings(
  runs: readonly RunView[],
  timelines: ReadonlyMap<string, RunTimelineView>,
): Map<string, HarnessCardBinding> {
  const bindings = new Map<string, HarnessCardBinding>();
  for (const run of runs) {
    const timeline = timelines.get(run.id);
    if (!timeline) {
      continue;
    }
    for (const artifact of sortArtifacts(timeline.artifacts)) {
      if (
        artifact.artifactType !== "HUNT_HYPOTHESIS_CARD_VIEW" ||
        artifact.stage !== "S4_VIEW"
      ) {
        continue;
      }
      const card = isRecord(artifact.body) && isRecord(artifact.body["card"])
        ? artifact.body["card"]
        : null;
      if (!card) {
        continue;
      }
      const hypothesisId = stringField(card, "id");
      const statement = stringField(card, "statement");
      const techniqueId = stringField(card, "techniqueId");
      if (!hypothesisId || !statement || !techniqueId) {
        continue;
      }
      const isV2 = isRecord(artifact.body) && artifact.body["schemaVersion"] === 2;
      const assessment = isV2 ? parseHypothesisAssessment(artifact) : null;
      const starterHunt = isV2 ? parseStarterHunt(artifact) : null;
      const v2 = isV2 && assessment && starterHunt ? { assessment, starterHunt } : null;
      bindings.set(hypothesisId, {
        runId: run.id,
        runStatus: run.status,
        runStage: run.currentStage,
        artifactId: artifact.id,
        artifactDigest: artifact.digest,
        artifactStatus: artifact.status,
        authorId: artifact.createdBy,
        hypothesisId,
        statement,
        techniqueId,
        createdAt: artifact.createdAt,
        schemaVersion: v2 ? 2 : 1,
        assessment: v2?.assessment ?? null,
        starterHunt: v2?.starterHunt ?? null,
        v2Invalid: isV2 && !v2,
      });
    }
  }
  return bindings;
}

export function parseHuntPlan(artifact: ArtifactView | null): HuntPlan | null {
  if (!artifact || !isRecord(artifact.body)) {
    return null;
  }
  const body = artifact.body;
  if (
    !isRecord(body["window"]) ||
    !Array.isArray(body["stories"]) ||
    !isRecord(body["hypothesisRef"])
  ) {
    return null;
  }
  return body as unknown as HuntPlan;
}

export function parseQueryBatch(artifact: ArtifactView | null): QueryDraftBatch | null {
  if (!artifact || !isRecord(artifact.body)) {
    return null;
  }
  const body = artifact.body;
  if (!Array.isArray(body["drafts"]) || !isRecord(body["planRef"])) {
    return null;
  }
  return body as unknown as QueryDraftBatch;
}

export function parseHuntOutcome(artifact: ArtifactView | null): HuntOutcome | null {
  if (!artifact || !isRecord(artifact.body)) {
    return null;
  }
  const body = artifact.body;
  if (
    !isRecord(body["validation"]) ||
    !isRecord(body["window"]) ||
    typeof body["verdict"] !== "string"
  ) {
    return null;
  }
  return body as unknown as HuntOutcome;
}

export function parseReportDraft(artifact: ArtifactView | null): HuntReportDraft | null {
  if (!artifact || !isRecord(artifact.body)) {
    return null;
  }
  const body = artifact.body;
  if (!Array.isArray(body["sections"]) || !isRecord(body["coverage"])) {
    return null;
  }
  return body as unknown as HuntReportDraft;
}

export function parseCandidateBatch(
  artifact: ArtifactView | null,
): MemoryCandidateBatch | null {
  if (!artifact || !isRecord(artifact.body)) {
    return null;
  }
  const body = artifact.body;
  if (!Array.isArray(body["candidates"])) {
    return null;
  }
  return body as unknown as MemoryCandidateBatch;
}

function count(value: unknown): number {
  return Array.isArray(value) ? value.length : 0;
}

function scalarLabel(value: unknown): string | null {
  if (typeof value === "string") {
    return /^[A-Za-z0-9_.:-]{1,128}$/.test(value) ? value : null;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return null;
}

function outcomeReasonLabel(value: unknown): string | null {
  if (!isRecord(value) || !Array.isArray(value["reasonCodes"])) {
    return null;
  }
  const codes = value["reasonCodes"].filter(
    (item): item is string =>
      typeof item === "string" && /^[A-Z0-9_]{1,80}$/.test(item),
  );
  return codes.length > 0 ? codes.join(", ") : null;
}

/** Only allowlisted enum/id fields from a canonical artifact body reach the DOM. */
export function artifactSummary(artifact: ArtifactView): string {
  const body = isRecord(artifact.body) ? artifact.body : {};
  switch (artifact.artifactType) {
    case "RUN_CONTEXT": {
      const relevance = isRecord(body["relevance"]) ? body["relevance"] : {};
      const outcome = scalarLabel(relevance["outcome"]) ?? "—";
      const rule = scalarLabel(relevance["ruleVersion"]) ?? "—";
      return `relevance ${outcome} · ${rule} · факторов ${count(relevance["factors"])}`;
    }
    case "INTEL_BRIEF":
      return `источников ${count(body["sources"])} · суждений ${count(body["judgments"])} · техник ${count(body["techniques"])}`;
    case "HYPOTHESIS_PROPOSAL": {
      const proposals = arrayField(body, "proposals");
      const techniques = proposals
        .map((item) => (isRecord(item) ? scalarLabel(item["techniqueId"]) : null))
        .filter((item): item is string => item !== null);
      return `предложений ${proposals.length}${techniques.length > 0 ? ` · ${techniques.join(", ")}` : ""}`;
    }
    case "HUNT_PLAN": {
      const feasibility = scalarLabel(body["feasibility"]) ?? "—";
      const stories = count(body["stories"]);
      const gaps = count(body["telemetryGaps"]);
      return `feasibility ${feasibility} · историй ${stories} · пробелов ${gaps}`;
    }
    case "QUERY_DRAFT": {
      const drafts = arrayField(body, "drafts");
      const passed = drafts.filter((item) => isRecord(item) && item["staticCheck"] === "PASS").length;
      return `AQL-черновиков ${drafts.length} · static-check PASS ${passed}`;
    }
    case "HUNT_HYPOTHESIS_CARD_VIEW": {
      const card = isRecord(body["card"]) ? body["card"] : {};
      const technique = scalarLabel(card["techniqueId"]) ?? "—";
      const status = HUNT_STATUS_LABELS[artifact.status] ?? artifact.status;
      return `Хант-гипотеза · ${technique} · ${status}`;
    }
    case "HUNT_OUTCOME": {
      const verdict = scalarLabel(body["verdict"]) ?? "—";
      const escalate = body["escalate"] === true ? "эскалация" : "без эскалации";
      const reasons = outcomeReasonLabel(body["validation"]);
      return `${verdict} · ${escalate}${reasons ? ` · ${reasons}` : ""}`;
    }
    case "HUNT_REPORT_DRAFT": {
      const verdict = scalarLabel(body["verdict"]) ?? "—";
      const escalation = body["escalation"] === true ? "эскалация первой строкой" : "без эскалации";
      return `DRAFT · ${verdict} · ${escalation}`;
    }
    case "MEMORY_CANDIDATE":
      return `кандидатов ${count(body["candidates"])} · retention 1826 дн.`;
    default:
      return "";
  }
}

const ALLOWED_EVENT_KEYS = [
  "gate",
  "outcome",
  "reasonCode",
  "decision",
  "round",
  "verdict",
  "escalate",
  "artifactType",
  "artifactId",
  "artifactDigest",
  "gateResultId",
  "hypothesisId",
  "hypothesisRevisionId",
  "productRevisionId",
  "memoryDeferred",
  "memoryAccepted",
  "policyVerdict",
  "tool",
] as const;

export function allowlistedEventDetails(
  payload: Readonly<Record<string, unknown>>,
): { key: string; value: string }[] {
  const details: { key: string; value: string }[] = [];
  for (const key of ALLOWED_EVENT_KEYS) {
    const value = scalarLabel(payload[key]);
    if (value !== null) {
      details.push({ key, value: value.length > 72 ? `${value.slice(0, 64)}…` : value });
    }
  }
  return details;
}
