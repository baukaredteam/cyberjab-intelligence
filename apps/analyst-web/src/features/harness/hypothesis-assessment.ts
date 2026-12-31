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

export type HuntReviewSortRow = {
  readonly id: string;
  readonly createdAt?: string | null | undefined;
};

export type HuntReviewSortBinding = {
  readonly assessment?: HypothesisAssessment | null | undefined;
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

const MAX_INDEX = 1_000_000;

/** Backend NonNegativeIndex / NonNegativeCount: strict int 0..1_000_000. */
function boundedInt(value: unknown, min: number, max: number): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= min && value <= max
    ? value
    : null;
}

/** Backend bounded float: finite number within [min, max]. */
function boundedNumber(value: unknown, min: number, max: number): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= min && value <= max
    ? value
    : null;
}

function atMostDecimals(value: number, decimals: number): boolean {
  const factor = 10 ** decimals;
  return Math.abs(value * factor - Math.round(value * factor)) < 1e-9;
}

function boundedText(value: unknown, min: number, max: number): string | null {
  const parsed = text(value);
  return parsed !== null && parsed.length >= min && parsed.length <= max ? parsed : null;
}

function boolean(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[]): T | null {
  return typeof value === "string" && (allowed as readonly string[]).includes(value)
    ? (value as T)
    : null;
}

function stringList(value: unknown, defaultValue: "empty" | "required" = "required"): string[] | null {
  if (value === undefined && defaultValue === "empty") {
    return [];
  }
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

function boundedStringList(
  value: unknown,
  min: number,
  max: number,
  defaultValue: "empty" | "required" = "required",
): string[] | null {
  const list = stringList(value, defaultValue);
  if (list === null || list.some((item) => item.length < min || item.length > max)) {
    return null;
  }
  return list;
}

function indexList(
  value: unknown,
  minLength: number,
  maxLength: number,
  defaultValue: "empty" | "required" = "required",
): number[] | null {
  if (value === undefined && defaultValue === "empty") {
    return minLength === 0 ? [] : null;
  }
  if (!Array.isArray(value) || value.length < minLength || value.length > maxLength) {
    return null;
  }
  const result: number[] = [];
  for (const item of value) {
    const parsed = boundedInt(item, 0, MAX_INDEX);
    if (parsed === null || result.includes(parsed)) {
      return null;
    }
    result.push(parsed);
  }
  return result;
}

function unique(values: readonly string[]): boolean {
  return new Set(values).size === values.length;
}

const SOURCE_TOKEN = /^[a-z0-9]+(?:_[a-z0-9]+)*$/;
const EXACT_FIELD_NAME = /^[A-Za-z_][A-Za-z0-9_.-]{0,99}$/;
const DIGEST = /^[0-9a-f]{64}$/;
const INVALID_AUDIT = Symbol("invalidModelScoreAudit");

function sourceToken(value: unknown): string | null {
  const parsed = boundedText(value, 1, 80);
  return parsed !== null && SOURCE_TOKEN.test(parsed) ? parsed : null;
}

function exactFieldList(
  value: unknown,
  defaultValue: "empty" | "required" = "empty",
  requireUnique = false,
): string[] | null {
  const list = boundedStringList(value, 1, 100, defaultValue);
  return list !== null &&
    list.every((item) => EXACT_FIELD_NAME.test(item)) &&
    (!requireUnique || unique(list))
    ? list
    : null;
}

function parseGroundedText(value: unknown): GroundedText | null {
  if (!isRecord(value)) {
    return null;
  }
  const textValue = boundedText(value["text"], 1, 500);
  const quoteIndexes = indexList(value["quoteIndexes"], 0, 10, "empty");
  const basis = oneOf(value["basis"], BASIS);
  if (
    textValue === null ||
    quoteIndexes === null ||
    basis === null ||
    (basis === "QUOTE" && quoteIndexes.length === 0) ||
    (basis !== "QUOTE" && quoteIndexes.length > 0)
  ) {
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
  if (
    !actor ||
    !behavior ||
    !location ||
    !evidenceToLookFor ||
    behavior.basis !== "QUOTE" ||
    evidenceToLookFor.basis !== "QUOTE"
  ) {
    return null;
  }
  return { actor, behavior, location, evidenceToLookFor };
}

function parseDataRequirements(value: unknown): DataRequirement[] | null {
  if (!Array.isArray(value) || value.length > 5) {
    return null;
  }
  const result: DataRequirement[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const source = sourceToken(item["source"]);
    const fields = exactFieldList(item["fields"], "empty", true);
    const purpose = oneOf(item["purpose"], PURPOSES);
    if (source === null || fields === null || fields.length > 10 || purpose === null) {
      return null;
    }
    result.push({ source, fields, purpose });
  }
  return result;
}

function parseRequirementCoverages(value: unknown): RequirementCoverage[] | null {
  if (value === undefined) {
    return [];
  }
  if (!Array.isArray(value) || value.length > 5) {
    return null;
  }
  const result: RequirementCoverage[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const source = sourceToken(item["source"]);
    const matchedSourceRaw = item["matchedSource"];
    const matchedSource =
      matchedSourceRaw === null || matchedSourceRaw === undefined
        ? null
        : boundedText(matchedSourceRaw, 1, 200);
    const requiredFields = exactFieldList(item["requiredFields"]);
    const matchedFields = exactFieldList(item["matchedFields"]);
    const missingFields = exactFieldList(item["missingFields"]);
    const status = oneOf(item["status"], FEASIBILITY);
    if (
      source === null ||
      matchedSourceRaw !== null && matchedSourceRaw !== undefined && matchedSource === null ||
      requiredFields === null ||
      requiredFields.length > 10 ||
      matchedFields === null ||
      matchedFields.length > 10 ||
      missingFields === null ||
      missingFields.length > 10 ||
      status === null
    ) {
      return null;
    }
    result.push({
      source,
      matchedSource,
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
  const requiredFieldCount = boundedInt(value["requiredFieldCount"], 0, MAX_INDEX);
  const matchedFieldCount = boundedInt(value["matchedFieldCount"], 0, MAX_INDEX);
  const gapCodes = boundedStringList(value["gapCodes"], 1, 200, "empty");
  const expectedRequired = requirements?.reduce((sum, item) => sum + item.requiredFields.length, 0);
  const expectedMatched = requirements?.reduce((sum, item) => sum + item.matchedFields.length, 0);
  if (
    status === null ||
    inventoryRevisionId === null ||
    inventoryDigest === null ||
    !DIGEST.test(inventoryDigest) ||
    requirements === null ||
    requiredFieldCount === null ||
    matchedFieldCount === null ||
    gapCodes === null ||
    gapCodes.length > 10 ||
    requiredFieldCount !== expectedRequired ||
    matchedFieldCount !== expectedMatched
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
  const maxSimilarity = boundedNumber(value["maxSimilarity"], 0, 1);
  const threshold = boundedNumber(value["threshold"] === undefined ? 0.8 : value["threshold"], 0, 1);
  const lowNovelty = boolean(value["lowNovelty"]);
  const matchedHypothesisIds = boundedStringList(value["matchedHypothesisIds"], 1, 128, "empty");
  if (
    maxSimilarity === null ||
    !atMostDecimals(maxSimilarity, 3) ||
    threshold !== 0.8 ||
    lowNovelty === null ||
    lowNovelty !== (maxSimilarity >= threshold) ||
    matchedHypothesisIds === null ||
    matchedHypothesisIds.length > 5 ||
    !unique(matchedHypothesisIds) ||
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
  if (!Array.isArray(value) || value.length < 1 || value.length > 3) {
    return null;
  }
  const result: Discriminator[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const code = oneOf(item["code"], DISCRIMINATOR_CODES);
    const statement = boundedText(item["statement"], 1, 300);
    const atomIndexes = indexList(item["atomIndexes"], 1, 10);
    if (code === null || statement === null || atomIndexes === null) {
      return null;
    }
    result.push({ code, statement, atomIndexes });
  }
  return result;
}

function parseEvidenceAtoms(value: unknown): EvidenceAtom[] | null {
  if (!Array.isArray(value) || value.length < 1 || value.length > 8) {
    return null;
  }
  const result: EvidenceAtom[] = [];
  for (const item of value) {
    if (!isRecord(item)) {
      return null;
    }
    const kind = oneOf(item["kind"], ATOM_KINDS);
    const atomValue = boundedText(item["value"], 1, 500);
    const quoteIndex = boundedInt(item["quoteIndex"], 0, MAX_INDEX);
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
  const ruleVersion = value["ruleVersion"] === undefined ? "m14-quality-v1" : text(value["ruleVersion"]);
  const failures = value["failures"] === undefined ? [] : value["failures"];
  if (status === null || ruleVersion === null || !Array.isArray(failures) || failures.length > 10) {
    return null;
  }
  const parsedFailures: QualityFailure[] = [];
  for (const item of failures) {
    if (!isRecord(item)) {
      return null;
    }
    const code = boundedText(item["code"], 1, 100);
    const field = boundedText(item["field"], 1, 200);
    const rawDetail = item["detail"];
    const detail = rawDetail === null || rawDetail === undefined ? null : boundedText(rawDetail, 0, 300);
    if (code === null || field === null || rawDetail !== null && rawDetail !== undefined && detail === null) {
      return null;
    }
    parsedFailures.push(detail === null ? { code, field } : { code, field, detail });
  }
  if ((status === "PASS") !== (parsedFailures.length === 0)) {
    return null;
  }
  return { status, ruleVersion, failures: parsedFailures };
}

function parseScore(value: unknown): WorkflowScore | null {
  if (!isRecord(value) || !isRecord(value["components"])) {
    return null;
  }
  const scoreValue = boundedInt(value["value"], 0, 100);
  const band = oneOf(value["band"], BANDS);
  const relevance = boundedNumber(value["components"]["relevance"], 0, 20);
  const coverage = boundedNumber(value["components"]["coverage"], 0, 55);
  const novelty = boundedNumber(value["components"]["novelty"], 0, 25);
  const ruleVersion = value["ruleVersion"] === undefined ? "m14-score-v1" : text(value["ruleVersion"]);
  const reasons = boundedStringList(value["reasons"], 1, 200, "empty");
  if (
    scoreValue === null ||
    band === null ||
    relevance === null ||
    coverage === null ||
    novelty === null ||
    !atMostDecimals(relevance, 2) ||
    !atMostDecimals(coverage, 2) ||
    !atMostDecimals(novelty, 2) ||
    ruleVersion === null ||
    reasons === null ||
    reasons.length > 10 ||
    value["calculatedBy"] !== "CODE"
  ) {
    return null;
  }
  const totalHundredths =
    Math.round(relevance * 100) + Math.round(coverage * 100) + Math.round(novelty * 100);
  const expectedValue = Math.floor((totalHundredths + 50) / 100);
  const expectedBand = expectedValue >= 75 ? "HIGH" : expectedValue >= 45 ? "MEDIUM" : "LOW";
  if (scoreValue !== expectedValue || band !== expectedBand) {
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
  const why = boundedText(value["why"], 1, 420);
  const legitimateContrast = boundedText(value["legitimateContrast"], 1, 420);
  const quality = parseQuality(value["quality"]);
  const tenantFeasibility = oneOf(value["tenantFeasibility"], FEASIBILITY);
  const score = parseScore(value["score"]);
  const precedentDigests = boundedStringList(value["precedentDigests"], 64, 64, "empty");
  const auditRaw = value["modelScoreAudit"];
  const modelScoreAudit =
    auditRaw === null || auditRaw === undefined
      ? null
      : boundedInt(auditRaw, 0, 100) ?? INVALID_AUDIT;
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
    precedentDigests === null ||
    precedentDigests.length > 3 ||
    precedentDigests.some((item) => !DIGEST.test(item)) ||
    modelScoreAudit === INVALID_AUDIT ||
    tenantFeasibility !== coverage.status ||
    (dataRequired.length === 0 && coverage.status !== "UNKNOWN")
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
  const summary = boundedText(candidate["summary"], 1, 800);
  return summary === null ? null : { summary };
}

export function parseHypothesisAssessment(artifact: ArtifactView): HypothesisAssessment | null {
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
  const aTime = Date.parse(a);
  const bTime = Date.parse(b);
  if (Number.isFinite(aTime) && Number.isFinite(bTime)) {
    return aTime < bTime ? -1 : aTime > bTime ? 1 : 0;
  }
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
    const leftBinding = bindings.get(left.id);
    const rightBinding = bindings.get(right.id);
    const leftScore = leftBinding?.assessment?.score.value;
    const rightScore = rightBinding?.assessment?.score.value;
    const leftScored = typeof leftScore === "number";
    const rightScored = typeof rightScore === "number";
    if (leftScored !== rightScored) {
      return leftScored ? -1 : 1;
    }
    if (leftScored && rightScored && leftScore !== rightScore) {
      return rightScore - leftScore;
    }
    const leftTime = leftBinding?.createdAt ?? left.createdAt;
    const rightTime = rightBinding?.createdAt ?? right.createdAt;
    const byTime = compareIso(leftTime, rightTime);
    return byTime !== 0 ? byTime : compareId(left.id, right.id);
  });
}
