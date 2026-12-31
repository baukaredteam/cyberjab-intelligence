import type { ArtifactView } from "./api";

export type GroundedText = {
  readonly text: string;
  readonly quoteIndexes: readonly number[];
  readonly basis: "QUOTE" | "TENANT_CONTEXT" | "TEMPLATE";
};

export type AbleBlock = {
  readonly actor: GroundedText;
  readonly behavior: GroundedText;
  readonly location: GroundedText;
  readonly evidenceToLookFor: GroundedText;
};

export type DataRequirement = {
  readonly source: string;
  readonly fields: readonly string[];
  readonly purpose:
    | "PROCESS"
    | "FILE"
    | "NETWORK"
    | "IDENTITY"
    | "AUTH"
    | "DNS"
    | "EMAIL"
    | "CLOUD_AUDIT"
    | "OTHER";
};

export type RequirementCoverage = {
  readonly source: string;
  readonly matchedSource: string | null;
  readonly requiredFields: readonly string[];
  readonly matchedFields: readonly string[];
  readonly missingFields: readonly string[];
  readonly status: TenantFeasibility;
};

export type TenantFeasibility = "READY" | "PARTIAL" | "BLOCKED" | "UNKNOWN";

export type TelemetryCoverage = {
  readonly status: TenantFeasibility;
  readonly inventoryRevisionId: string;
  readonly inventoryDigest: string;
  readonly requirements: readonly RequirementCoverage[];
  readonly requiredFieldCount: number;
  readonly matchedFieldCount: number;
  readonly gapCodes: readonly string[];
};

export type Novelty = {
  readonly maxSimilarity: number;
  readonly threshold: number;
  readonly lowNovelty: boolean;
  readonly matchedHypothesisIds: readonly string[];
  readonly windowDays: 180;
  readonly corpus: "TENANT_HUNTING_LEDGER";
};

export type Discriminator = {
  readonly code:
    | "DELIVERY_LINEAGE"
    | "PROCESS_ANCESTRY"
    | "FLEET_OUTLIER"
    | "CREDENTIAL_ACCESS_PATH"
    | "CHILD_PROCESS_FROM_SERVICE"
    | "REMOTE_SERVICE_EXECUTION"
    | "FILESYSTEM_CHANGE"
    | "NETWORK_DESTINATION"
    | "TEMPORAL_SEQUENCE";
  readonly statement: string;
  readonly atomIndexes: readonly number[];
};

export type EvidenceAtom = {
  readonly kind:
    | "PATH"
    | "REGISTRY"
    | "COMMAND_FLAG"
    | "PROCESS_OR_SERVICE"
    | "API_OPERATION"
    | "HOST_OR_URL"
    | "FILE_OR_OBJECT"
    | "EVENT_FIELD";
  readonly value: string;
  readonly quoteIndex: number;
};

export type QualityFailure = {
  readonly code: string;
  readonly field: string;
  readonly detail?: string | undefined;
};

export type QualityCheck = {
  readonly status: "PASS" | "FAIL";
  readonly ruleVersion: string;
  readonly failures: readonly QualityFailure[];
};

export type WorkflowScore = {
  readonly value: number;
  readonly band: "HIGH" | "MEDIUM" | "LOW";
  readonly components: {
    readonly relevance: number;
    readonly coverage: number;
    readonly novelty: number;
  };
  readonly ruleVersion: string;
  readonly calculatedBy: "CODE";
  readonly reasons: readonly string[];
};

export type HypothesisAssessment = {
  readonly attackCatalogVersion: string;
  readonly telemetryCatalogVersion: string;
  readonly profileRevisionId: string;
  readonly profileDigest: string;
  readonly able: AbleBlock;
  readonly dataRequired: readonly DataRequirement[];
  readonly coverage: TelemetryCoverage;
  readonly novelty: Novelty;
  readonly discriminators: readonly Discriminator[];
  readonly evidenceAtoms: readonly EvidenceAtom[];
  readonly why: string;
  readonly legitimateContrast: string;
  readonly quality: QualityCheck;
  readonly tenantFeasibility: TenantFeasibility;
  readonly score: WorkflowScore;
  readonly modelScoreAudit: number | null;
  readonly precedentDigests: readonly string[];
};

export type StarterHunt = {
  readonly summary: string;
};

export type HuntCardViewV2 = {
  readonly schemaVersion: 2;
  readonly customerId: string;
  readonly runId: string;
  readonly card: Record<string, unknown>;
  readonly assessment: HypothesisAssessment;
  readonly starterHunt: StarterHunt;
  readonly planRef: Record<string, unknown>;
  readonly queryRef: Record<string, unknown>;
  readonly reworkRound: number;
  readonly reviewNote: string | null;
};

/** Parsed, allowlisted v2 assessment view; unknown artifact fields are stripped. */
export type HypothesisAssessmentView = HypothesisAssessment;

export type HuntReviewSortRow = {
  readonly id: string;
  readonly createdAt?: string | null | undefined;
};

export type HuntReviewSortBinding = {
  readonly assessment?: HypothesisAssessmentView | null | undefined;
  readonly createdAt?: string | null | undefined;
};

export const SCORE_BAND_LABELS: Readonly<Record<WorkflowScore["band"], string>> = {
  HIGH: "Высокий",
  MEDIUM: "Средний",
  LOW: "Низкий",
};

export const COVERAGE_STATUS_LABELS: Readonly<Record<TenantFeasibility, string>> = {
  READY: "Готово",
  PARTIAL: "Частично",
  BLOCKED: "Заблокировано",
  UNKNOWN: "Неизвестно",
};

const BASIS = ["QUOTE", "TENANT_CONTEXT", "TEMPLATE"] as const;
const PURPOSES = [
  "PROCESS",
  "FILE",
  "NETWORK",
  "IDENTITY",
  "AUTH",
  "DNS",
  "EMAIL",
  "CLOUD_AUDIT",
  "OTHER",
] as const;
const FEASIBILITY = ["READY", "PARTIAL", "BLOCKED", "UNKNOWN"] as const;
const BANDS = ["HIGH", "MEDIUM", "LOW"] as const;
const DISCRIMINATOR_CODES = [
  "DELIVERY_LINEAGE",
  "PROCESS_ANCESTRY",
  "FLEET_OUTLIER",
  "CREDENTIAL_ACCESS_PATH",
  "CHILD_PROCESS_FROM_SERVICE",
  "REMOTE_SERVICE_EXECUTION",
  "FILESYSTEM_CHANGE",
  "NETWORK_DESTINATION",
  "TEMPORAL_SEQUENCE",
] as const;
const ATOM_KINDS = [
  "PATH",
  "REGISTRY",
  "COMMAND_FLAG",
  "PROCESS_OR_SERVICE",
  "API_OPERATION",
  "HOST_OR_URL",
  "FILE_OR_OBJECT",
  "EVENT_FIELD",
] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function optionalText(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function finite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function boolean(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[]): T | null {
  return typeof value === "string" && (allowed as readonly string[]).includes(value)
    ? (value as T)
    : null;
}

function stringList(value: unknown): string[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const result: string[] = [];
  for (const item of value) {
    const parsed = text(item);
    if (parsed === null) {
      return null;
    }
    result.push(parsed);
  }
  return result;
}

function numberList(value: unknown): number[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const result: number[] = [];
  for (const item of value) {
    const parsed = finite(item);
    if (parsed === null) {
      return null;
    }
    result.push(parsed);
  }
  return result;
}

function parseGroundedText(value: unknown): GroundedText | null {
  if (!isRecord(value)) {
    return null;
  }
  const textValue = text(value["text"]);
  const quoteIndexes = numberList(value["quoteIndexes"]);
  const basis = oneOf(value["basis"], BASIS);
  if (textValue === null || quoteIndexes === null || basis === null) {
    return null;
  }
  return { text: textValue, quoteIndexes, basis };
}

function parseAble(value: unknown): AbleBlock | null {
  if (!isRecord(value)) {
    return null;
  }
  const actor = parseGroundedText(value["actor"]);
  const behavior = parseGroundedText(value["behavior"]);
  const location = parseGroundedText(value["location"]);
  const evidenceToLookFor = parseGroundedText(value["evidenceToLookFor"]);
  if (!actor || !behavior || !location || !evidenceToLookFor) {
    return null;
  }
  return { actor, behavior, location, evidenceToLookFor };
}

function parseDataRequirements(value: unknown): DataRequirement[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const result: DataRequirement[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const source = text(item["source"]);
    const fields = stringList(item["fields"]);
    const purpose = oneOf(item["purpose"], PURPOSES);
    if (source === null || fields === null || purpose === null) {
      return null;
    }
    result.push({ source, fields, purpose });
  }
  return result;
}

function parseRequirementCoverages(value: unknown): RequirementCoverage[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const result: RequirementCoverage[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const source = text(item["source"]);
    const matchedSourceRaw = item["matchedSource"];
    const matchedSource =
      matchedSourceRaw === null ? null : matchedSourceRaw === undefined ? undefined : text(matchedSourceRaw);
    const requiredFields = stringList(item["requiredFields"]);
    const matchedFields = stringList(item["matchedFields"]);
    const missingFields = stringList(item["missingFields"]);
    const status = oneOf(item["status"], FEASIBILITY);
    if (
      source === null ||
      matchedSource === undefined ||
      requiredFields === null ||
      matchedFields === null ||
      missingFields === null ||
      status === null
    ) {
      return null;
    }
    result.push({
      source,
      matchedSource: matchedSource ?? null,
      requiredFields,
      matchedFields,
      missingFields,
      status,
    });
  }
  return result;
}

function parseCoverage(value: unknown): TelemetryCoverage | null {
  if (!isRecord(value)) {
    return null;
  }
  const status = oneOf(value["status"], FEASIBILITY);
  const inventoryRevisionId = text(value["inventoryRevisionId"]);
  const inventoryDigest = text(value["inventoryDigest"]);
  const requirements = parseRequirementCoverages(value["requirements"]);
  const requiredFieldCount = finite(value["requiredFieldCount"]);
  const matchedFieldCount = finite(value["matchedFieldCount"]);
  const gapCodes = stringList(value["gapCodes"]);
  if (
    status === null ||
    inventoryRevisionId === null ||
    inventoryDigest === null ||
    requirements === null ||
    requiredFieldCount === null ||
    matchedFieldCount === null ||
    gapCodes === null
  ) {
    return null;
  }
  return {
    status,
    inventoryRevisionId,
    inventoryDigest,
    requirements,
    requiredFieldCount,
    matchedFieldCount,
    gapCodes,
  };
}

function parseNovelty(value: unknown): Novelty | null {
  if (!isRecord(value)) {
    return null;
  }
  const maxSimilarity = finite(value["maxSimilarity"]);
  const threshold = finite(value["threshold"]);
  const lowNovelty = boolean(value["lowNovelty"]);
  const matchedHypothesisIds = stringList(value["matchedHypothesisIds"]);
  if (
    maxSimilarity === null ||
    threshold === null ||
    lowNovelty === null ||
    matchedHypothesisIds === null ||
    value["windowDays"] !== 180 ||
    value["corpus"] !== "TENANT_HUNTING_LEDGER"
  ) {
    return null;
  }
  return {
    maxSimilarity,
    threshold,
    lowNovelty,
    matchedHypothesisIds,
    windowDays: 180,
    corpus: "TENANT_HUNTING_LEDGER",
  };
}

function parseDiscriminators(value: unknown): Discriminator[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const result: Discriminator[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const code = oneOf(item["code"], DISCRIMINATOR_CODES);
    const statement = text(item["statement"]);
    const atomIndexes = numberList(item["atomIndexes"]);
    if (code === null || statement === null || atomIndexes === null) {
      return null;
    }
    result.push({ code, statement, atomIndexes });
  }
  return result;
}

function parseEvidenceAtoms(value: unknown): EvidenceAtom[] | null {
  if (!Array.isArray(value)) {
    return null;
  }
  const result: EvidenceAtom[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const kind = oneOf(item["kind"], ATOM_KINDS);
    const atomValue = text(item["value"]);
    const quoteIndex = finite(item["quoteIndex"]);
    if (kind === null || atomValue === null || quoteIndex === null) {
      return null;
    }
    result.push({ kind, value: atomValue, quoteIndex });
  }
  return result;
}

function parseQuality(value: unknown): QualityCheck | null {
  if (!isRecord(value)) {
    return null;
  }
  const status = oneOf(value["status"], ["PASS", "FAIL"] as const);
  const ruleVersion = text(value["ruleVersion"]);
  const failures = value["failures"];
  if (status === null || ruleVersion === null || !Array.isArray(failures)) {
    return null;
  }
  const parsedFailures: QualityFailure[] = [];
  for (const item of failures) {
    if (!isRecord(item)) {
      return null;
    }
    const code = text(item["code"]);
    const field = text(item["field"]);
    if (code === null || field === null) {
      return null;
    }
    const rawDetail = item["detail"];
    if (rawDetail === undefined) {
      parsedFailures.push({ code, field });
      continue;
    }
    const detail = text(rawDetail);
    if (detail === null) {
      return null;
    }
    parsedFailures.push({ code, field, detail });
  }
  return { status, ruleVersion, failures: parsedFailures };
}

function parseScore(value: unknown): WorkflowScore | null {
  if (!isRecord(value) || !isRecord(value["components"])) {
    return null;
  }
  const scoreValue = finite(value["value"]);
  const band = oneOf(value["band"], BANDS);
  const relevance = finite(value["components"]["relevance"]);
  const coverage = finite(value["components"]["coverage"]);
  const novelty = finite(value["components"]["novelty"]);
  const ruleVersion = text(value["ruleVersion"]);
  const reasons = stringList(value["reasons"]);
  if (
    scoreValue === null ||
    band === null ||
    relevance === null ||
    coverage === null ||
    novelty === null ||
    ruleVersion === null ||
    reasons === null ||
    value["calculatedBy"] !== "CODE"
  ) {
    return null;
  }
  return {
    value: scoreValue,
    band,
    components: { relevance, coverage, novelty },
    ruleVersion,
    calculatedBy: "CODE",
    reasons,
  };
}

function parseAssessmentFields(value: unknown): HypothesisAssessment | null {
  if (!isRecord(value)) {
    return null;
  }
  const able = parseAble(value["able"]);
  const dataRequired = parseDataRequirements(value["dataRequired"]);
  const coverage = parseCoverage(value["coverage"]);
  const novelty = parseNovelty(value["novelty"]);
  const discriminators = parseDiscriminators(value["discriminators"]);
  const evidenceAtoms = parseEvidenceAtoms(value["evidenceAtoms"]);
  const why = text(value["why"]);
  const legitimateContrast = text(value["legitimateContrast"]);
  const quality = parseQuality(value["quality"]);
  const tenantFeasibility = oneOf(value["tenantFeasibility"], FEASIBILITY);
  const score = parseScore(value["score"]);
  const precedentDigests = stringList(value["precedentDigests"]);
  const auditRaw = value["modelScoreAudit"];
  const modelScoreAudit = auditRaw === null || auditRaw === undefined ? null : finite(auditRaw);
  if (
    !able ||
    !dataRequired ||
    !coverage ||
    !novelty ||
    !discriminators ||
    !evidenceAtoms ||
    why === null ||
    legitimateContrast === null ||
    !quality ||
    tenantFeasibility === null ||
    !score ||
    !precedentDigests ||
    modelScoreAudit === null ||
    tenantFeasibility !== coverage.status
  ) {
    return null;
  }
  return {
    attackCatalogVersion: optionalText(value["attackCatalogVersion"]),
    telemetryCatalogVersion: optionalText(value["telemetryCatalogVersion"]),
    profileRevisionId: optionalText(value["profileRevisionId"]),
    profileDigest: optionalText(value["profileDigest"]),
    able,
    dataRequired,
    coverage,
    novelty,
    discriminators,
    evidenceAtoms,
    why,
    legitimateContrast,
    quality,
    tenantFeasibility,
    score,
    modelScoreAudit,
    precedentDigests,
  };
}

export function parseStarterHunt(value: unknown): StarterHunt | null {
  if (!isRecord(value)) {
    return null;
  }
  const candidate = "starterHunt" in value
    ? value["starterHunt"]
    : isRecord(value["body"])
      ? value["body"]["starterHunt"]
      : value;
  if (!isRecord(candidate)) {
    return null;
  }
  const summary = text(candidate["summary"]);
  return summary === null || summary.length === 0 ? null : { summary };
}

export function parseHypothesisAssessment(artifact: ArtifactView): HypothesisAssessmentView | null {
  if (!isRecord(artifact.body) || artifact.body["schemaVersion"] !== 2) {
    return null;
  }
  const assessment = parseAssessmentFields(artifact.body["assessment"]);
  const starterHunt = parseStarterHunt(artifact.body["starterHunt"]);
  return assessment && starterHunt ? assessment : null;
}

function compareIso(left: string | null | undefined, right: string | null | undefined): number {
  const a = typeof left === "string" ? left : "";
  const b = typeof right === "string" ? right : "";
  return a < b ? -1 : a > b ? 1 : 0;
}

function compareId(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

export function sortHuntReviewRows<R extends HuntReviewSortRow>(
  rows: readonly R[],
  bindings: ReadonlyMap<string, HuntReviewSortBinding>,
): R[] {
  return [...rows].sort((left, right) => {
    const leftScore = bindings.get(left.id)?.assessment?.score.value;
    const rightScore = bindings.get(right.id)?.assessment?.score.value;
    const leftScored = typeof leftScore === "number";
    const rightScored = typeof rightScore === "number";
    if (leftScored !== rightScored) {
      return leftScored ? -1 : 1;
    }
    if (leftScored && rightScored && leftScore !== rightScore) {
      return rightScore - leftScore;
    }
    const leftTime = bindings.get(left.id)?.createdAt ?? left.createdAt;
    const rightTime = bindings.get(right.id)?.createdAt ?? right.createdAt;
    const byTime = compareIso(leftTime, rightTime);
    return byTime !== 0 ? byTime : compareId(left.id, right.id);
  });
}
