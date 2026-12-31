import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { ArtifactView, RunTimelineView, RunView } from "./api";
import { HarnessHypothesisAssessment } from "./HarnessHypothesisAssessment";
import {
  COVERAGE_STATUS_LABELS,
  SCORE_BAND_LABELS,
  parseHypothesisAssessment,
  parseStarterHunt,
  sortHuntReviewRows,
  type HypothesisAssessment,
  type StarterHunt,
  type WorkflowScore,
} from "./hypothesis-assessment";
import { buildCardBindings } from "./mappers";

const DIGEST = "a".repeat(64);

function assessment(overrides: Partial<HypothesisAssessment> = {}): HypothesisAssessment {
  const base = {
    attackCatalogVersion: "attack-enterprise-20.2",
    telemetryCatalogVersion: "attack-telemetry-v1",
    profileRevisionId: "00000000-0000-4000-8000-000000000011",
    profileDigest: DIGEST,
    able: {
      actor: {
        text: "An unattributed mail sender",
        quoteIndexes: [],
        basis: "TEMPLATE",
      },
      behavior: {
        text: "WINWORD.EXE spawns powershell.exe with an encoded command.",
        quoteIndexes: [0],
        basis: "QUOTE",
      },
      location: {
        text: "Windows endpoint process creation events",
        quoteIndexes: [],
        basis: "TENANT_CONTEXT",
      },
      evidenceToLookFor: {
        text: "Process creation where the parent image is WINWORD.EXE.",
        quoteIndexes: [0],
        basis: "QUOTE",
      },
    },
    dataRequired: [
      {
        source: "windows_sysmon",
        fields: ["ParentImage", "Image", "CommandLine"],
        purpose: "PROCESS",
      },
    ],
    coverage: {
      status: "PARTIAL",
      inventoryRevisionId: "00000000-0000-4000-8000-000000000022",
      inventoryDigest: DIGEST,
      requirements: [
        {
          source: "windows_sysmon",
          matchedSource: "windows_sysmon",
          requiredFields: ["ParentImage", "Image", "CommandLine", "User"],
          matchedFields: ["ParentImage", "Image", "CommandLine"],
          missingFields: ["User"],
          status: "PARTIAL",
        },
      ],
      requiredFieldCount: 4,
      matchedFieldCount: 3,
      gapCodes: ["MISSING_FIELD"],
    },
    novelty: {
      maxSimilarity: 0.83,
      threshold: 0.8,
      lowNovelty: true,
      matchedHypothesisIds: ["00000000-0000-4000-8000-000000000033"],
      windowDays: 180,
      corpus: "TENANT_HUNTING_LEDGER",
    },
    discriminators: [
      {
        code: "PROCESS_ANCESTRY",
        statement: "Office parent spawns an encoded interpreter within seconds.",
        atomIndexes: [0, 1],
      },
    ],
    evidenceAtoms: [
      { kind: "PROCESS_OR_SERVICE", value: "WINWORD.EXE", quoteIndex: 0 },
      { kind: "PATH", value: "powershell.exe", quoteIndex: 0 },
    ],
    why: "Office-spawned encoded PowerShell separates document delivery from execution and is rare in this tenant.",
    legitimateContrast: "Legitimate administrative scripts do not originate from WINWORD.EXE with an encoded command line.",
    quality: {
      status: "PASS",
      ruleVersion: "m14-quality-v1",
      failures: [],
    },
    tenantFeasibility: "PARTIAL",
    score: {
      value: 78,
      band: "HIGH",
      components: { relevance: 20, coverage: 49, novelty: 9 },
      ruleVersion: "m14-score-v1",
      calculatedBy: "CODE",
      reasons: ["RELEVANCE_G0_MATCH=20", "COVERAGE=PARTIAL", "NOVELTY_MAX_SIMILARITY=0.830"],
    },
    modelScoreAudit: 77,
    precedentDigests: [DIGEST],
  } satisfies HypothesisAssessment;
  return { ...base, ...overrides };
}

const STARTER_HUNT: StarterHunt = {
  summary: "Correlate WINWORD.EXE parent with encoded powershell.exe command lines on Windows endpoints.",
};

function scoreFor(value: number): WorkflowScore {
  const relevance = Math.min(20, value);
  const coverage = Math.min(55, value - relevance);
  const novelty = value - relevance - coverage;
  return {
    ...assessment().score,
    value,
    band: value >= 75 ? "HIGH" : value >= 45 ? "MEDIUM" : "LOW",
    components: { relevance, coverage, novelty },
  };
}

function withoutAudit(a: HypothesisAssessment): HypothesisAssessment {
  return Object.fromEntries(Object.entries(a).filter(([key]) => key !== "modelScoreAudit")) as HypothesisAssessment;
}

function cardBody(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    schemaVersion: 2,
    customerId: "00000000-0000-4000-8000-000000000001",
    runId: "00000000-0000-4000-8000-000000000002",
    card: {
      id: "00000000-0000-4000-8000-000000000201",
      statement: "WINWORD.EXE spawns encoded PowerShell on Windows endpoints.",
      techniqueId: "T1059.001",
    },
    assessment: assessment(),
    starterHunt: STARTER_HUNT,
    planRef: { artifactId: "plan-1", digest: DIGEST },
    queryRef: { artifactId: "query-1", digest: DIGEST },
    reworkRound: 0,
    reviewNote: null,
    ...overrides,
  };
}

function artifact(id: string, body: Record<string, unknown>, createdAt: string): ArtifactView {
  return {
    id,
    revisionId: `${id}-rev`,
    customerId: "00000000-0000-4000-8000-000000000001",
    runId: "00000000-0000-4000-8000-000000000002",
    stage: "S4_VIEW",
    artifactType: "HUNT_HYPOTHESIS_CARD_VIEW",
    schemaVersion: body["schemaVersion"] === 2 ? 2 : 1,
    parentArtifactId: null,
    body,
    digest: DIGEST,
    status: "PROPOSED",
    createdBy: "user-author",
    createdAt,
    updatedAt: createdAt,
    reportId: null,
    reportRevisionId: null,
    reportDigest: null,
    profileRevisionId: null,
    inventoryRevisionId: null,
  } as unknown as ArtifactView;
}

describe("parseHypothesisAssessment", () => {
  it("returns a typed v2 assessment and starter hunt, dropping unknown fields", () => {
    const extra = "CANARY_EXTRA_FIELD";
    const body = cardBody({ unknownTopLevel: extra });
    const nestedAssessment = {
      ...assessment(),
      unknownAssessmentField: extra,
      score: { ...assessment().score, unknownScoreField: extra },
      coverage: { ...assessment().coverage, unknownCoverageField: extra },
    };
    body["assessment"] = nestedAssessment;
    const parsed = parseHypothesisAssessment(artifact("art-v2", body, "2026-12-30T10:00:00Z"));
    expect(parsed).not.toBeNull();
    expect(parsed?.score.value).toBe(78);
    expect(parsed?.score.components).toEqual({
      relevance: 20,
      coverage: 49,
      novelty: 9,
    });
    expect(parsed?.coverage.requirements[0]?.missingFields).toEqual(["User"]);
    expect(parsed?.novelty.lowNovelty).toBe(true);
    expect(parsed?.why).toBe(assessment().why);
    expect(JSON.stringify(parsed)).not.toContain(extra);
  });

  it.each<[string, Record<string, unknown>]>([
    ["v1 schemaVersion", cardBody({ schemaVersion: 1 })],
    ["missing assessment", cardBody({ assessment: undefined })],
    ["missing starterHunt", cardBody({ starterHunt: undefined })],
    ["null assessment", cardBody({ assessment: null })],
    ["broken score value", cardBody({ assessment: { ...assessment(), score: { ...assessment().score, value: "78" } } })],
    ["broken score band", cardBody({ assessment: { ...assessment(), score: { ...assessment().score, band: "EXTREME" } } })],
    ["broken coverage status", cardBody({ assessment: { ...assessment(), coverage: { ...assessment().coverage, status: "OK" } } })],
    ["broken novelty flag", cardBody({ assessment: { ...assessment(), novelty: { ...assessment().novelty, lowNovelty: "true" } } })],
    ["missing able", cardBody({ assessment: { ...assessment(), able: undefined } })],
    ["mismatched tenantFeasibility", cardBody({ assessment: { ...assessment(), tenantFeasibility: "READY" } })],
    ["broken modelScoreAudit", cardBody({ assessment: { ...assessment(), modelScoreAudit: "77" } })],
  ])("returns null without throwing for %s", (_label, body) => {
    const candidate = artifact("art-bad", body, "2026-12-30T10:00:00Z");
    expect(() => parseHypothesisAssessment(candidate)).not.toThrow();
    expect(parseHypothesisAssessment(candidate)).toBeNull();
  });

  it.each<[string, HypothesisAssessment]>([
    ["modelScoreAudit null", { ...assessment(), modelScoreAudit: null }],
    ["modelScoreAudit absent", withoutAudit(assessment())],
  ])("accepts valid backend form with %s (P1)", (_label, a) => {
    const body = cardBody({ assessment: a });
    const parsed = parseHypothesisAssessment(artifact("art-null-audit", body, "2026-12-30T10:00:00Z"));
    expect(parsed).not.toBeNull();
    expect(parsed?.modelScoreAudit).toBeNull();
    expect(typeof parsed?.score.value).toBe("number");
    expect(parsed?.score.value).toBe(78);
    expect(parseStarterHunt(body)).toEqual(STARTER_HUNT);
    const html = renderToStaticMarkup(<HarnessHypothesisAssessment assessment={parsed!} starterHunt={STARTER_HUNT} />);
    expect(html).toContain('data-testid="m14-score-value"');
    expect(html).not.toContain('data-testid="m14-model-score-audit"');
    const sorted = sortHuntReviewRows(
      [{ id: "null-audit" }, { id: "v1" }],
      new Map([["null-audit", { createdAt: "2026-12-30T10:00:00Z", assessment: parsed }]]),
    );
    expect(sorted.map((r) => r.id)).toEqual(["null-audit", "v1"]);
  });

  it.each<[string, HypothesisAssessment]>([
    ["score -1", { ...assessment(), score: { ...scoreFor(0), value: -1 } }],
    ["score 101", { ...assessment(), score: { ...scoreFor(100), value: 101 } }],
    ["score 1e308", { ...assessment(), score: { ...scoreFor(100), value: 1e308 } }],
    ["fractional score 78.5", { ...assessment(), score: { ...scoreFor(78), value: 78.5 } }],
    ["negative relevance", { ...assessment(), score: { ...scoreFor(78), components: { relevance: -5, coverage: 55, novelty: 28 } } }],
    ["relevance over 20", { ...assessment(), score: { ...scoreFor(78), components: { relevance: 21, coverage: 55, novelty: 2 } } }],
    ["coverage over 55", { ...assessment(), score: { ...scoreFor(78), components: { relevance: 20, coverage: 56, novelty: 2 } } }],
    ["novelty over 25", { ...assessment(), score: { ...scoreFor(78), components: { relevance: 20, coverage: 32, novelty: 26 } } }],
    ["fractional component", { ...assessment(), score: { ...scoreFor(78), components: { relevance: 20.5, coverage: 49, novelty: 8.5 } } }],
    ["audit -1", { ...assessment(), modelScoreAudit: -1 }],
    ["audit 101", { ...assessment(), modelScoreAudit: 101 }],
    ["audit 1e308", { ...assessment(), modelScoreAudit: 1e308 }],
    ["fractional audit", { ...assessment(), modelScoreAudit: 77.5 }],
    ["negative quoteIndex", { ...assessment(), evidenceAtoms: [{ ...assessment().evidenceAtoms[0]!, quoteIndex: -1 }, assessment().evidenceAtoms[1]!] }],
    ["fractional quoteIndex", { ...assessment(), evidenceAtoms: [{ ...assessment().evidenceAtoms[0]!, quoteIndex: 1.5 }, assessment().evidenceAtoms[1]!] }],
    ["quoteIndex over 1e6", { ...assessment(), evidenceAtoms: [{ ...assessment().evidenceAtoms[0]!, quoteIndex: 1_000_001 }, assessment().evidenceAtoms[1]!] }],
    ["negative quoteIndexes", { ...assessment(), able: { ...assessment().able, behavior: { ...assessment().able.behavior, quoteIndexes: [-1] } } }],
    ["fractional quoteIndexes", { ...assessment(), able: { ...assessment().able, behavior: { ...assessment().able.behavior, quoteIndexes: [0.5] } } }],
    ["fractional atomIndexes", { ...assessment(), discriminators: [{ ...assessment().discriminators[0]!, atomIndexes: [0.5] }] }],
    ["negative requiredFieldCount", { ...assessment(), coverage: { ...assessment().coverage, requiredFieldCount: -1 } }],
    ["fractional matchedFieldCount", { ...assessment(), coverage: { ...assessment().coverage, matchedFieldCount: 3.5 } }],
    ["negative maxSimilarity", { ...assessment(), novelty: { ...assessment().novelty, maxSimilarity: -0.5, lowNovelty: false } }],
    ["maxSimilarity over 1", { ...assessment(), novelty: { ...assessment().novelty, maxSimilarity: 1.01, lowNovelty: true } }],
    ["threshold not 0.8", { ...assessment(), novelty: { ...assessment().novelty, threshold: 0.7 } }],
    ["lowNovelty mismatch", { ...assessment(), novelty: { ...assessment().novelty, maxSimilarity: 0.3, lowNovelty: true } }],
    ["band mismatch", { ...assessment(), score: { ...scoreFor(78), band: "LOW" } }],
    ["quality PASS with failures", { ...assessment(), quality: { status: "PASS", ruleVersion: "m14-quality-v1", failures: [{ code: "X", field: "y" }] } }],
    ["quality FAIL without failures", { ...assessment(), quality: { status: "FAIL", ruleVersion: "m14-quality-v1", failures: [] } }],
    ["coverage count sum mismatch", { ...assessment(), coverage: { ...assessment().coverage, requiredFieldCount: 99 } }],
    ["able behavior not QUOTE", { ...assessment(), able: { ...assessment().able, behavior: { ...assessment().able.behavior, basis: "TEMPLATE", quoteIndexes: [] } } }],
  ])("fails closed on %s (P2/P3)", (_label, a) => {
    const candidate = artifact("art-bounds", cardBody({ assessment: a }), "2026-12-30T10:00:00Z");
    expect(() => parseHypothesisAssessment(candidate)).not.toThrow();
    expect(parseHypothesisAssessment(candidate)).toBeNull();
  });

  it.each<[number, "HIGH" | "MEDIUM" | "LOW"]>([
    [0, "LOW"],
    [45, "MEDIUM"],
    [75, "HIGH"],
    [100, "HIGH"],
  ])("accepts boundary score %i / band %s (P2)", (value, band) => {
    const parsed = parseHypothesisAssessment(
      artifact("art-bound", cardBody({ assessment: { ...assessment(), score: scoreFor(value), modelScoreAudit: value } }), "2026-12-30T10:00:00Z"),
    );
    expect(parsed?.score.value).toBe(value);
    expect(parsed?.score.band).toBe(band);
    expect(parsed?.modelScoreAudit).toBe(value);
  });

  it("returns null for v1/M10 bodies", () => {
    const v1 = artifact("art-v1", { schemaVersion: 1, card: { id: "h1" } }, "2026-12-30T10:00:00Z");
    expect(parseHypothesisAssessment(v1)).toBeNull();
  });

  it("parses a starter hunt from direct or artifact shapes", () => {
    expect(parseStarterHunt(STARTER_HUNT)).toEqual(STARTER_HUNT);
    expect(parseStarterHunt({ summary: "Hunt", extra: "drop" })).toEqual({ summary: "Hunt" });
    expect(parseStarterHunt(cardBody())).toEqual(STARTER_HUNT);
    expect(parseStarterHunt(artifact("a", cardBody(), "2026-12-30T10:00:00Z"))).toEqual(STARTER_HUNT);
    expect(parseStarterHunt({ summary: "" })).toBeNull();
    expect(parseStarterHunt(null)).toBeNull();
  });

  it("exports Russian labels for score bands and coverage statuses", () => {
    expect(SCORE_BAND_LABELS).toEqual({ HIGH: "Высокий", MEDIUM: "Средний", LOW: "Низкий" });
    expect(COVERAGE_STATUS_LABELS).toEqual({
      READY: "Готово",
      PARTIAL: "Частично",
      BLOCKED: "Заблокировано",
      UNKNOWN: "Неизвестно",
    });
  });
});

describe("buildCardBindings", () => {
  const RUN = {
    id: "run-1",
    status: "WAITING_HUMAN",
    currentStage: "H1",
  } as RunView;

  it("parses v2 bindings, keeps v1/M10 null and picks the latest artifact", () => {
    const early = artifact(
      "art-early",
      cardBody({ assessment: { ...assessment(), score: scoreFor(45) } }),
      "2026-12-30T09:00:00Z",
    );
    const late = artifact("art-late", cardBody(), "2026-12-30T10:00:00Z");
    const v1 = artifact(
      "art-v1",
      {
        schemaVersion: 1,
        card: {
          id: "00000000-0000-4000-8000-000000000202",
          statement: "Legacy v1 statement.",
          techniqueId: "T1566.001",
        },
      },
      "2026-12-30T11:00:00Z",
    );
    const invalidV2 = artifact(
      "art-invalid",
      cardBody({ schemaVersion: 2, assessment: null }),
      "2026-12-30T12:00:00Z",
    );
    invalidV2.body["card"] = { ...(cardBody()["card"] as object), id: "h-invalid" };

    const timelines = new Map<string, RunTimelineView>([
      ["run-1", { artifacts: [late, early, invalidV2, v1] } as unknown as RunTimelineView],
    ]);
    const bindings = buildCardBindings([RUN], timelines);
    const v2Binding = bindings.get("00000000-0000-4000-8000-000000000201");
    expect(v2Binding?.artifactId).toBe("art-late");
    expect(v2Binding?.artifactDigest).toBe(DIGEST);
    expect(v2Binding?.authorId).toBe("user-author");
    expect(v2Binding?.runId).toBe("run-1");
    expect(v2Binding?.createdAt).toBe("2026-12-30T10:00:00Z");
    expect(v2Binding?.statement).toBe("WINWORD.EXE spawns encoded PowerShell on Windows endpoints.");
    expect(v2Binding?.techniqueId).toBe("T1059.001");
    expect(v2Binding?.schemaVersion).toBe(2);
    expect(v2Binding?.assessment?.score.value).toBe(78);
    expect(v2Binding?.starterHunt).toEqual(STARTER_HUNT);

    const v1Binding = bindings.get("00000000-0000-4000-8000-000000000202");
    expect(v1Binding?.schemaVersion).toBe(1);
    expect(v1Binding?.assessment ?? null).toBeNull();
    expect(v1Binding?.starterHunt ?? null).toBeNull();
    expect(v1Binding?.v2Invalid ?? false).toBe(false);
    expect(bindings.get("h-invalid")?.assessment ?? null).toBeNull();
    expect(bindings.get("h-invalid")?.v2Invalid).toBe(true);
  });

  it("binds real backend v2 form with modelScoreAudit null and sorts it above v1 (P1)", () => {
    const body = cardBody({ assessment: { ...assessment(), modelScoreAudit: null } });
    const art = artifact("art-backend", body, "2026-12-30T10:00:00Z");
    const timelines = new Map<string, RunTimelineView>([
      ["run-1", { artifacts: [art] } as unknown as RunTimelineView],
    ]);
    const bindings = buildCardBindings([RUN], timelines);
    const binding = bindings.get("00000000-0000-4000-8000-000000000201");
    expect(binding?.schemaVersion).toBe(2);
    expect(binding?.assessment?.score.value).toBe(78);
    expect(binding?.assessment?.modelScoreAudit).toBeNull();
    expect(binding?.starterHunt).toEqual(STARTER_HUNT);
    expect(
      sortHuntReviewRows(
        [{ id: "v1-row" }, { id: "00000000-0000-4000-8000-000000000201" }],
        bindings,
      ).map((r) => r.id),
    ).toEqual(["00000000-0000-4000-8000-000000000201", "v1-row"]);
  });
});

describe("sortHuntReviewRows", () => {
  const row = (id: string, createdAt = "2026-12-30T10:00:00Z") => ({ id, createdAt });
  const binding = (scoreValue: number | null, createdAt = "2026-12-30T10:00:00Z") => ({
    createdAt,
    assessment: scoreValue === null
      ? null
      : { ...assessment(), score: scoreFor(scoreValue) },
  });

  it.each<{
    name: string;
    rows: readonly { id: string; createdAt: string }[];
    bindings: ReadonlyMap<string, ReturnType<typeof binding>>;
    expected: readonly string[];
  }>([
    {
      name: "orders v2 scores descending",
      rows: [row("s45"), row("s75"), row("s90")],
      bindings: new Map([["s45", binding(45)], ["s75", binding(75)], ["s90", binding(90)]]),
      expected: ["s90", "s75", "s45"],
    },
    {
      name: "breaks score ties by binding createdAt asc then row id asc",
      rows: [row("b"), row("a"), row("c")],
      bindings: new Map([
        ["b", binding(75, "2026-12-30T09:00:00Z")],
        ["a", binding(75, "2026-12-30T11:00:00Z")],
        ["c", binding(75, "2026-12-30T09:00:00Z")],
      ]),
      expected: ["b", "c", "a"],
    },
    {
      name: "puts any scored v2 above unscored v1, including score 0",
      rows: [row("v1-old", "2026-12-01T00:00:00Z"), row("v2-zero", "2026-12-30T12:00:00Z")],
      bindings: new Map([["v2-zero", binding(0)]]),
      expected: ["v2-zero", "v1-old"],
    },
    {
      name: "orders unscored rows by createdAt asc then row id asc",
      rows: [row("z-new", "2026-12-30T12:00:00Z"), row("b-old", "2026-12-01T00:00:00Z"), row("a-old", "2026-12-01T00:00:00Z")],
      bindings: new Map(),
      expected: ["a-old", "b-old", "z-new"],
    },
    {
      name: "handles mixed list and empty list",
      rows: [row("m10"), row("v2-low", "2026-12-30T09:00:00Z"), row("v1"), row("v2-high", "2026-12-30T08:00:00Z")],
      bindings: new Map([["v2-low", binding(10)], ["v2-high", binding(90)]]),
      expected: ["v2-high", "v2-low", "m10", "v1"],
    },
    {
      name: "empty input",
      rows: [],
      bindings: new Map(),
      expected: [],
    },
  ])("$name", ({ rows, bindings, expected }) => {
    const snapshot = [...rows];
    expect(sortHuntReviewRows(rows, bindings).map((r) => r.id)).toEqual(expected);
    expect(rows).toEqual(snapshot);
  });
});

describe("HarnessHypothesisAssessment panel", () => {
  const render = (a: HypothesisAssessment = assessment(), starterHunt: StarterHunt | null = STARTER_HUNT) =>
    renderToStaticMarkup(<HarnessHypothesisAssessment assessment={a} starterHunt={starterHunt} />);

  it("shows score, band, components, disclaimer and catalog versions", () => {
    const html = render();
    expect(html).toContain('data-testid="m14-assessment"');
    expect(html).toContain('data-testid="m14-score-value"');
    expect(html).toContain("78 / 100");
    expect(html).toContain('data-testid="m14-score-band"');
    expect(html).toContain("Высокий");
    expect(html).toContain("Релевантность 0–20");
    expect(html).toContain("Покрытие 0–55");
    expect(html).toContain("Новизна 0–25");
    expect(html).toContain('data-testid="m14-score-disclaimer"');
    expect(html).toContain("Приоритет очереди, не вероятность");
    expect(html).toContain('lang="en"');
    expect(html).toContain("workflow priority, not probability");
    expect(html).toContain("attack-enterprise-20.2");
    expect(html).toContain("attack-telemetry-v1");
    expect(html).toContain("m14-score-v1");
  });

  it("shows low-novelty warning with threshold and matched IDs only when lowNovelty is true", () => {
    const withWarning = render();
    expect(withWarning).toContain('data-testid="m14-novelty-warning"');
    expect(withWarning).toContain('role="status"');
    expect(withWarning).toContain("0.80");
    expect(withWarning).toContain("00000000-0000-4000-8000-000000000033");

    const clean = render(assessment({ novelty: { ...assessment().novelty, lowNovelty: false } }));
    expect(clean).not.toContain('data-testid="m14-novelty-warning"');
  });

  it("shows modelScoreAudit as audit-only, and hides it completely when null", () => {
    const withAudit = render();
    expect(withAudit).toContain('data-testid="m14-model-score-audit"');
    expect(withAudit).toContain("Оценка модели: только аудит, не влияет на приоритет");
    expect(withAudit).toContain("77");

    const withoutAudit = render(assessment({ modelScoreAudit: null }));
    expect(withoutAudit).not.toContain('data-testid="m14-model-score-audit"');
    expect(withoutAudit).not.toContain("Оценка модели:");
  });

  it("renders all v2 sections from the fixture", () => {
    const html = render();
    for (const testId of [
      "m14-able",
      "m14-why",
      "m14-contrast",
      "m14-data-required",
      "m14-coverage",
      "m14-novelty",
      "m14-discriminators",
      "m14-atoms",
      "m14-starter-hunt",
      "m14-catalog-versions",
    ]) {
      expect(html).toContain(`data-testid="${testId}"`);
    }
    expect(html).toContain("An unattributed mail sender");
    expect(html).toContain("WINWORD.EXE spawns powershell.exe with an encoded command.");
    expect(html).toContain("TENANT_CONTEXT");
    expect(html).toContain(assessment().why);
    expect(html).toContain(assessment().legitimateContrast);
    expect(html).toContain("windows_sysmon");
    expect(html).toContain("ParentImage");
    expect(html).toContain("PROCESS");
    expect(html).toContain("Частично");
    expect(html).toContain("MISSING_FIELD");
    expect(html).toContain("PROCESS_ANCESTRY");
    expect(html).toContain("Office parent spawns an encoded interpreter within seconds.");
    expect(html).toContain("PROCESS_OR_SERVICE");
    expect(html).toContain("WINWORD.EXE");
    expect(html).toContain(STARTER_HUNT.summary);
    expect(html).toContain("<details");
  });

  it("escapes hostile text as plain text with no HTML injection", () => {
    const hostile = "<script>alert(1)</script><img src=x onerror=alert(1)> javascript: http://example.test";
    const html = render(
      assessment({
        why: hostile,
        legitimateContrast: hostile,
        discriminators: [{ code: "PROCESS_ANCESTRY", statement: hostile, atomIndexes: [0] }],
        evidenceAtoms: [{ kind: "PATH", value: hostile, quoteIndex: 0 }],
      }),
      { summary: hostile },
    );
    expect(html).toContain("&lt;script&gt;alert(1)&lt;/script&gt;");
    expect(html).not.toContain("<script>");
    expect(html).not.toContain("<img ");
    expect(html).not.toContain("dangerouslySetInnerHTML");
    expect(html).not.toContain("innerHTML");
  });
});

describe("backend model_dump(mode='json') compatibility", () => {
  const backendBody = (overrides: Record<string, unknown> = {}): Record<string, unknown> => ({
    schemaVersion: 2,
    customerId: "00000000-0000-4000-8000-000000000001",
    runId: "00000000-0000-4000-8000-000000000002",
    card: {
      id: "00000000-0000-4000-8000-000000000201",
      customerId: "00000000-0000-4000-8000-000000000001",
      reportId: "00000000-0000-4000-8000-000000000022",
      reportDigest: DIGEST,
      statement: "WINWORD.EXE spawns encoded PowerShell on Windows endpoints.",
      techniqueId: "T1059.001",
      logSourceType: "windows_sysmon",
      status: "PROPOSED",
      createdAt: "2026-12-30T10:00:00Z",
    },
    assessment: {
      ...assessment(),
      score: {
        value: 78,
        band: "HIGH",
        components: { relevance: 20.0, coverage: 49.0, novelty: 9.0 },
        ruleVersion: "m14-score-v1",
        calculatedBy: "CODE",
        reasons: ["RELEVANCE_G0_MATCH=20", "COVERAGE=PARTIAL"],
      },
      modelScoreAudit: null,
      precedentDigests: [DIGEST],
    },
    starterHunt: { summary: "Correlate WINWORD.EXE parent with encoded powershell.exe." },
    planRef: { artifactId: "00000000-0000-4000-8000-000000000022", digest: DIGEST },
    queryRef: { artifactId: "00000000-0000-4000-8000-000000000022", digest: DIGEST },
    reworkRound: 0,
    reviewNote: null,
    ...overrides,
  });

  const parseBody = (body: Record<string, unknown>) =>
    parseHypothesisAssessment(artifact("art-backend", body, "2026-12-30T10:00:00Z"));

  it("accepts genuine PASS payload with modelScoreAudit null and drives panel + sort (P1)", () => {
    const parsed = parseBody(backendBody());
    expect(parsed).not.toBeNull();
    expect(parsed?.modelScoreAudit).toBeNull();
    expect(parsed?.score.value).toBe(78);
    const html = renderToStaticMarkup(
      <HarnessHypothesisAssessment assessment={parsed!} starterHunt={STARTER_HUNT} />,
    );
    expect(html).toContain('data-testid="m14-score-value"');
    expect(html).toContain("78 / 100");
    expect(html).not.toContain('data-testid="m14-model-score-audit"');
    expect(html).toContain('data-testid="m14-assessment"');
  });

  it("accepts genuine FAIL payload with quality.failures[].detail null (P2 Verifier)", () => {
    const body = backendBody();
    body["assessment"] = {
      ...(body["assessment"] as object),
      quality: {
        status: "FAIL",
        ruleVersion: "m14-quality-v1",
        failures: [{ code: "WEAK_WHY", field: "why", detail: null }],
      },
    };
    const parsed = parseBody(body);
    expect(parsed).not.toBeNull();
    expect(parsed?.quality.status).toBe("FAIL");
    expect(parsed?.quality.failures[0]?.detail ?? null).toBeNull();
    expect(parsed?.score.value).toBe(78);
  });

  it("accepts omitted optional/default fields from backend payload", () => {
    const body = backendBody();
    const a = { ...(body["assessment"] as Record<string, unknown>) };
    const ability = a["able"] as Record<string, Record<string, unknown>>;
    ability["actor"] = { text: "An unattributed mail sender", basis: "TEMPLATE" };
    ability["location"] = { text: "Windows endpoint process creation events", basis: "TENANT_CONTEXT" };
    const coverage = a["coverage"] as Record<string, unknown>;
    delete coverage["gapCodes"];
    (coverage["requirements"] as Record<string, unknown>[])[0]!["matchedSource"] = null;
    delete a["modelScoreAudit"];
    delete a["precedentDigests"];
    delete (a["score"] as Record<string, unknown>)["reasons"];
    delete a["attackCatalogVersion"];
    delete a["telemetryCatalogVersion"];
    body["assessment"] = a;
    const parsed = parseBody(body);
    expect(parsed).not.toBeNull();
    expect(parsed?.modelScoreAudit).toBeNull();
    expect(parsed?.coverage.requirements[0]?.matchedSource).toBeNull();
    expect(parsed?.coverage.gapCodes).toEqual([]);
    expect(parsed?.score.reasons).toEqual([]);
  });

  it.each<[string, (a: Record<string, unknown>) => void]>([
    ["string detail", (a) => { (a["quality"] as Record<string, unknown>)["failures"] = [{ code: "WEAK_WHY", field: "why", detail: 123 }]; }],
    ["string instead of null audit", (a) => { a["modelScoreAudit"] = "null"; }],
    ["non-string matchedSource", (a) => { ((a["coverage"] as Record<string, unknown>)["requirements"] as Record<string, unknown>[])[0]!["matchedSource"] = 42; }],
    ["non-string reasons", (a) => { (a["score"] as Record<string, unknown>)["reasons"] = [7]; }],
  ])("fails closed on invalid type for %s", (_label, mutate) => {
    const body = backendBody();
    const a = { ...(body["assessment"] as Record<string, unknown>) };
    mutate(a);
    body["assessment"] = a;
    expect(parseBody(body)).toBeNull();
  });
});
