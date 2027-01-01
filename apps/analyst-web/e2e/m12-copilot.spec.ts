import { createHash, randomUUID } from "node:crypto";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { ensureArtifacts, frontendUrl, identities } from "./support/env";
import {
  executeSql,
  runStep,
  screenshot,
  viewportScreenshot,
  writeJsonArtifact,
} from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

const API = "/api/analyst/v1";
const ORG_NAME = "Meridian Fintech";

// v2 (HARNESS_HYPOTHESIS_V2 default) needs code-extractable atoms in the
// verified quotes; the sentence below carries a process image, a command flag
// and a path so S2 yields a contract-valid proposal instead of EMPTY_HYPOTHESES.
const QUOTE =
  "The loader executes PowerShell commands via technique T1059.001 on Windows hosts, " +
  "spawning powershell.exe with the -EncodedCommand flag and dropping " +
  "C:\\Users\\public\\Downloads\\invoice.doc before execution.";
const runTag = randomUUID().slice(0, 8);
const REPORT_TITLE = `M12 H-06 synthetic copilot report ${runTag}`;
const REPORT_BODY = `SYNTHETIC TEST DATA ONLY. ${QUOTE}`;
const LOG_SOURCE_TYPE = "windows_sysmon";
const CANARY_SECRET = "sk-canary-m12-ui-do-not-render";
const CANARY_VAULT = "vault://canary-m12-ui/do-not-render";
const SIGMA_RULE =
  "title: PowerShell process creation\n" +
  "detection:\n" +
  "  selection:\n" +
  "    CommandLine|contains: powershell\n" +
  "    Image|endswith: svchost\n" +
  "  condition: selection\n";
const SPLUNK_QUERY = 'index=main CommandLine="*powershell*"';

const REPORT_ID = randomUUID();
const REPORT_REVISION_ID = randomUUID();
const MATCH_ID = randomUUID();
const MATCH_REVISION_ID = randomUUID();
const PROFILE_REVISION_ID = randomUUID();
const INVENTORY_REVISION_ID = randomUUID();
const MCP_SOURCE_ID = randomUUID();
const FEED_SOURCE_ID = randomUUID();
const FEED_ITEM_ID = randomUUID();
const RATING_PROPOSAL_ID = randomUUID();
const RATING_DECISION_ID = randomUUID();
const RATING_PROPOSAL_DIGEST = createHash("sha256")
  .update(RATING_PROPOSAL_ID, "utf8")
  .digest("hex");
const RATING_DECISION_DIGEST = createHash("sha256")
  .update(RATING_DECISION_ID, "utf8")
  .digest("hex");
const REPORT_DIGEST = createHash("sha256").update(REPORT_BODY, "utf8").digest("hex");
const PROFILE_DIGEST = createHash("sha256")
  .update(`m12-profile-${runTag}`, "utf8")
  .digest("hex");
const INVENTORY_DIGEST = createHash("sha256")
  .update(`m12-inventory-${runTag}`, "utf8")
  .digest("hex");

type Customer = { readonly id: string; readonly name: string };
type Me = { readonly id: string; readonly email: string; readonly roles: string[] };
type CreatedDefinition = { readonly id: string; readonly version: number };
type ReportRunContext = {
  readonly trigger: { readonly kind: string; readonly ref: Record<string, unknown> };
  readonly reportId: string;
  readonly reportRevisionId: string;
  readonly reportDigest: string;
  readonly profileRevisionId: string;
  readonly profileDigest: string;
  readonly inventoryRevisionId: string;
  readonly inventoryDigest: string;
  readonly relevance: Record<string, unknown>;
  readonly scope: Record<string, unknown>;
  readonly stageSetVersion: string;
};
type RunView = {
  readonly id: string;
  readonly customerId: string;
  readonly status: string;
  readonly currentStage: string;
  readonly revisionId: string;
  readonly budgetLimits: Record<string, unknown>;
};
type AdvanceOut = { readonly run: RunView };
type QueueRow = { readonly id: string; readonly statement: string };

let analystCtx: APIRequestContext;
let reviewerCtx: APIRequestContext;
let customerId = "";
let analystId = "";
let reviewerId = "";
let hypothesisGeneratorId = "";
let triagerId = "";
let runId = "";
let hypothesisId = "";

function sqlText(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

function seedDatabase(): void {
  const profileContent = {
    sector: "finance",
    geo: ["Singapore"],
    platforms: [LOG_SOURCE_TYPE],
    technologies: [LOG_SOURCE_TYPE, "website"],
    website: "https://meridian.example",
  };
  const rawFeed = {
    title: REPORT_TITLE,
    summary: REPORT_BODY,
    sigma: [SIGMA_RULE],
    splunk: [SPLUNK_QUERY],
  };
  const matchFactors = [
    {
      factor: "sector",
      state: "MATCH",
      explanation: "Customer sector matches the report sector.",
      evidence_field: "sector",
      evidence_value: "finance",
    },
    {
      factor: "geography",
      state: "MATCH",
      explanation: "Customer geography matches the report geography.",
      evidence_field: "geo",
      evidence_value: "Singapore",
    },
    {
      factor: "platform",
      state: "MATCH",
      explanation: "Affected platform is in the customer inventory.",
      evidence_field: "platforms",
      evidence_value: LOG_SOURCE_TYPE,
    },
  ];
  const inventoryContent = {
    siem: [
      {
        name: "qradar",
        scope: "customer",
        source: "qradar",
        status_code: "verified",
      },
    ],
    log_sources: [
      {
        name: LOG_SOURCE_TYPE,
        scope: "customer",
        source: "synthetic-vpn",
        status_code: "verified",
      },
    ],
    // v2 G3/G4 derive the AQL field schema source-scoped from the pinned
    // inventory, so the sampled fields must carry the telemetry source token
    // (windows_sysmon) and cover every required field, including User.
    fields: ["CommandLine", "Image", "ParentImage", "User"].map((name) => ({
      name,
      scope: "customer",
      source: LOG_SOURCE_TYPE,
      status_code: "verified",
      gap_reason: null,
      last_validated_at: "2026-12-01T00:00:00+00:00",
    })),
    retentionDays: 90,
  };
  const sql = `
DO $$
DECLARE
  v_profile_revision_no integer;
  v_inventory_revision_no integer;
BEGIN
  SELECT COALESCE(MAX(revision_no), 0) + 1
    INTO v_profile_revision_no
  FROM customers.profile_revisions
  WHERE customer_id = CAST(${sqlText(customerId)} AS uuid);

  INSERT INTO customers.profile_revisions
    (id, customer_id, revision_no, content, content_digest)
  VALUES
    (CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), v_profile_revision_no,
     CAST(${sqlText(JSON.stringify(profileContent))} AS jsonb),
     ${sqlText(PROFILE_DIGEST)});
  INSERT INTO customers.revision_approvals
    (id, customer_id, entity_type, revision_id, revision_no, content_digest,
     decision, approver_id, rationale, correlation_id)
  VALUES
    (CAST(${sqlText(randomUUID())} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     'profile', CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), v_profile_revision_no,
     ${sqlText(PROFILE_DIGEST)}, 'APPROVED',
     CAST(${sqlText(reviewerId)} AS uuid), 'm12-ui synthetic approval',
     ${sqlText(`m12-ui-profile-${runTag}`)});

  SELECT COALESCE(MAX(revision_no), 0) + 1
    INTO v_inventory_revision_no
  FROM customers.inventory_revisions
  WHERE customer_id = CAST(${sqlText(customerId)} AS uuid);

  INSERT INTO customers.inventory_revisions
    (id, customer_id, revision_no, content, content_digest, schema_marker, created_by)
  VALUES
    (CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), v_inventory_revision_no,
     CAST(${sqlText(JSON.stringify(inventoryContent))} AS jsonb),
     ${sqlText(INVENTORY_DIGEST)}, 'm12-ui-v1', CAST(${sqlText(analystId)} AS uuid));
  INSERT INTO customers.revision_approvals
    (id, customer_id, entity_type, revision_id, revision_no, content_digest,
     decision, approver_id, rationale, correlation_id)
  VALUES
    (CAST(${sqlText(randomUUID())} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     'inventory', CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid), v_inventory_revision_no,
     ${sqlText(INVENTORY_DIGEST)}, 'APPROVED',
     CAST(${sqlText(reviewerId)} AS uuid), 'm12-ui synthetic approval',
     ${sqlText(`m12-ui-inventory-${runTag}`)});
  INSERT INTO customers.field_catalog_entries
    (id, customer_id, inventory_revision_id, name, scope, source, status_code)
  VALUES
    ${["CommandLine", "Image", "ParentImage"]
      .map(
        (name) =>
          `(CAST(${sqlText(randomUUID())} AS uuid), CAST(${sqlText(customerId)} AS uuid), ` +
          `CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid), ${sqlText(name)}, ` +
          `'customer', '${LOG_SOURCE_TYPE}', 'verified')`,
      )
      .join(",\n    ")};

  INSERT INTO intelligence.reports (id, source_key)
  VALUES
    (CAST(${sqlText(REPORT_ID)} AS uuid), ${sqlText(`feed:m12-ui-demo-${runTag}`)});

  INSERT INTO intelligence.report_revisions
    (id, report_id, revision_no, title, summary, affected_platforms,
     applicability, sectors, geography, content_digest)
  VALUES
    (CAST(${sqlText(REPORT_REVISION_ID)} AS uuid), CAST(${sqlText(REPORT_ID)} AS uuid),
     1, ${sqlText(REPORT_TITLE)}, ${sqlText(REPORT_BODY)}, ARRAY['${LOG_SOURCE_TYPE}'],
     'exhaustive', ARRAY['finance'], ARRAY['Singapore'], ${sqlText(REPORT_DIGEST)});

  INSERT INTO relevance.matches (id, customer_id, report_id)
  VALUES
    (CAST(${sqlText(MATCH_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     CAST(${sqlText(REPORT_ID)} AS uuid));

  INSERT INTO relevance.match_revisions
    (id, match_id, customer_id, report_id, report_revision_id,
     profile_revision_id, revision_no, rule_version, outcome, rationale,
     factors, content_digest, actor)
  VALUES
    (CAST(${sqlText(MATCH_REVISION_ID)} AS uuid), CAST(${sqlText(MATCH_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), CAST(${sqlText(REPORT_ID)} AS uuid),
     CAST(${sqlText(REPORT_REVISION_ID)} AS uuid),
     CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), 1, 'relevance-v1', 'MATCH',
     'm12-ui synthetic match', CAST(${sqlText(JSON.stringify(matchFactors))} AS jsonb),
     ${sqlText(REPORT_DIGEST)}, 'system');

  UPDATE relevance.matches
  SET current_revision_id = CAST(${sqlText(MATCH_REVISION_ID)} AS uuid),
      effective_revision_id = CAST(${sqlText(MATCH_REVISION_ID)} AS uuid)
  WHERE id = CAST(${sqlText(MATCH_ID)} AS uuid);

  INSERT INTO intel.mcp_sources
    (id, customer_id, scope_key, url, auth_mode, auth_secret_ref,
     tool_allowlist, sync_schedule, enabled, source_reliability, status)
  VALUES
    (CAST(${sqlText(MCP_SOURCE_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)},
     ${sqlText(`https://intel.feed.example/mcp/m12-ui-${runTag}`)},
     'token_header', 'vault://m12-ui/synthetic/feed-ref',
     ARRAY['get_report'], 'interval:15m', false, 'B', 'ACTIVE');

  INSERT INTO intel.feed_sources
    (id, customer_id, scope_key, mcp_source_id, channel_key,
     source_reliability, status)
  VALUES
    (CAST(${sqlText(FEED_SOURCE_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(MCP_SOURCE_ID)} AS uuid),
     ${sqlText(`m12-ui-${runTag}`)}, 'B', 'ACTIVE');

  INSERT INTO intel.feed_items
    (id, customer_id, scope_key, source_id, external_id, content_digest,
     raw, tlp, report_id)
  VALUES
    (CAST(${sqlText(FEED_ITEM_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(FEED_SOURCE_ID)} AS uuid),
     ${sqlText(`m12-ui-demo-${runTag}`)}, ${sqlText(REPORT_DIGEST)},
     CAST(${sqlText(JSON.stringify(rawFeed))} AS jsonb), 'CLEAR',
     CAST(${sqlText(REPORT_ID)} AS uuid));

  INSERT INTO intel.feed_item_ratings
    (id, customer_id, scope_key, item_id, record_kind, source_reliability,
     credibility, proposed_by, author_id, rationale, content_digest)
  VALUES
    (CAST(${sqlText(RATING_PROPOSAL_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(FEED_ITEM_ID)} AS uuid),
     'PROPOSAL', 'B', '2', 'rule', CAST(${sqlText(analystId)} AS uuid),
     'm12-ui synthetic rating proposal', ${sqlText(RATING_PROPOSAL_DIGEST)});

  INSERT INTO intel.feed_item_ratings
    (id, customer_id, scope_key, item_id, record_kind, proposal_id,
     source_reliability, credibility, proposed_by, author_id, decided_by,
     decision, rationale, content_digest)
  VALUES
    (CAST(${sqlText(RATING_DECISION_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(FEED_ITEM_ID)} AS uuid),
     'DECISION', CAST(${sqlText(RATING_PROPOSAL_ID)} AS uuid), 'B', '2', 'rule',
     CAST(${sqlText(analystId)} AS uuid), CAST(${sqlText(reviewerId)} AS uuid),
     'ACCEPTED', 'm12-ui synthetic rating decision', ${sqlText(RATING_DECISION_DIGEST)});
END $$;
`;
  executeSql(sql);
}

async function createApprovedDefinition(
  role: "hypothesis_generator" | "intel_ingest_triager",
  name: string,
  tools: readonly string[],
): Promise<CreatedDefinition> {
  const created = await apiCall(
    analystCtx,
    `m12-def-create-${role}`,
    "POST",
    `${API}/customers/${customerId}/agents/definitions`,
    {
      name,
      role,
      systemPrompt: "Synthetic M12 prompt; deterministic answers only.",
      model: "neutral-analyst-model",
      toolAllowlist: [...tools],
      customerScope: customerId,
      guardrails: {},
      outputSchema: { type: "object", additionalProperties: false, properties: {} },
    },
  );
  expect(created.status, JSON.stringify(created.body)).toBe(201);
  const definition = created.body as CreatedDefinition;
  const approved = await apiCall(
    reviewerCtx,
    `m12-def-approve-${role}`,
    "POST",
    `${API}/customers/${customerId}/agents/definitions/${definition.id}/decisions`,
    { expectedVersion: definition.version, decision: "ACCEPT", rationale: "m12 ui e2e" },
  );
  expect(approved.status, JSON.stringify(approved.body)).toBeLessThan(300);
  return definition;
}

function buildRunContextBody(
  run: RunView,
  draft: ReportRunContext,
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

async function seedH1Run(): Promise<{ readonly runId: string; readonly hypothesisId: string }> {
  const draftResponse = await apiCall(
    analystCtx,
    "m12-report-run-context",
    "GET",
    `${API}/customers/${customerId}/harness/report-run-context?report_id=${REPORT_ID}`,
  );
  expect(draftResponse.status, JSON.stringify(draftResponse.body)).toBe(200);
  const draft = draftResponse.body as ReportRunContext;
  const created = await apiCall(
    analystCtx,
    "m12-harness-run-create",
    "POST",
    `${API}/customers/${customerId}/harness/runs`,
    {
      triggerKind: "REPORT_REVISION",
      triggerRef: draft.trigger.ref,
      budgetLimits: { maxTokens: 2000, maxCost: 1, maxToolCalls: 60, maxStages: 20 },
    },
  );
  expect([200, 201], JSON.stringify(created.body)).toContain(created.status);
  let run = created.body as RunView;
  for (let step = 0; step < 8 && run.currentStage !== "H1"; step += 1) {
    const body: Record<string, unknown> = {
      expectedRevisionId: run.revisionId,
      idempotencyKey: `m12-ui-${run.currentStage.toLowerCase()}-${run.id}-${run.revisionId}`,
    };
    if (run.currentStage === "S0") {
      body.artifact = {
        stage: "S0",
        artifactType: "RUN_CONTEXT",
        schemaVersion: 1,
        body: buildRunContextBody(run, draft),
      };
    }
    const advanced = await apiCall(
      analystCtx,
      `m12-harness-advance-${run.currentStage}`,
      "POST",
      `${API}/customers/${customerId}/harness/runs/${run.id}/advance`,
      body,
    );
    expect(advanced.status, JSON.stringify(advanced.body)).toBe(200);
    run = (advanced.body as AdvanceOut).run;
  }
  expect(run.currentStage, JSON.stringify(run)).toBe("H1");
  const queue = await apiCall(
    analystCtx,
    "m12-hunt-queue",
    "GET",
    `${API}/customers/${customerId}/hunting/hypotheses/queue`,
  );
  expect(queue.status, JSON.stringify(queue.body)).toBe(200);
  const rows = queue.body as QueueRow[];
  expect(rows.length, "H1 hypothesis card exists").toBeGreaterThan(0);
  return { runId: run.id, hypothesisId: rows[0]!.id };
}

async function assertNoHorizontalOverflow(page: Page, label: string): Promise<void> {
  const metrics = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(
    metrics.scrollWidth,
    `${label} horizontal overflow: ${JSON.stringify(metrics)}`,
  ).toBeLessThanOrEqual(metrics.innerWidth);
}

async function assertWindowLocked(page: Page, label: string): Promise<void> {
  const metrics = await page.evaluate(() => ({
    doc: document.documentElement.scrollHeight,
    body: document.body.scrollHeight,
    inner: window.innerHeight,
    scrollY: window.scrollY,
  }));
  expect(metrics.doc, `${label} documentElement.scrollHeight <= innerHeight`).toBeLessThanOrEqual(
    metrics.inner + 1,
  );
  expect(metrics.body, `${label} body.scrollHeight <= innerHeight`).toBeLessThanOrEqual(
    metrics.inner + 1,
  );
  const afterScroll = await page.evaluate(() => {
    window.scrollTo(0, 500);
    return window.scrollY;
  });
  expect(afterScroll, `${label} window.scrollY stays 0`).toBe(0);
  const topbar = await page.locator(".topbar").boundingBox();
  expect(topbar, `${label} topbar`).not.toBeNull();
  expect(Math.abs(topbar!.y), `${label} topbar stays at y=0`).toBeLessThanOrEqual(1);
}

async function assertFullyInsideViewport(
  page: Page,
  testId: string,
  label: string,
  locator?: ReturnType<Page["getByTestId"]>,
): Promise<void> {
  const target = locator ?? page.getByTestId(testId);
  const box = await target.boundingBox();
  const viewport = page.viewportSize();
  expect(box, label).not.toBeNull();
  expect(viewport, label).not.toBeNull();
  expect(box!.x, `${label} left`).toBeGreaterThanOrEqual(-0.5);
  expect(box!.y, `${label} top`).toBeGreaterThanOrEqual(-0.5);
  expect(box!.x + box!.width, `${label} right`).toBeLessThanOrEqual(viewport!.width + 0.5);
  expect(box!.y + box!.height, `${label} bottom`).toBeLessThanOrEqual(viewport!.height + 0.5);
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystCtx = await apiContext(identities.analyst);
  reviewerCtx = await apiContext(identities.reviewer);
  const analystMe = (await apiCall(analystCtx, "m12-me-analyst", "GET", `${API}/me`)).body as Me;
  const reviewerMe = (await apiCall(reviewerCtx, "m12-me-reviewer", "GET", `${API}/me`)).body as Me;
  analystId = analystMe.id;
  reviewerId = reviewerMe.id;
  expect(analystId).not.toBe(reviewerId);
  const customers = (
    await apiCall(analystCtx, "m12-customers", "GET", `${API}/customers`)
  ).body as Customer[];
  const chosen = customers.find((row) => row.name === ORG_NAME) ?? customers[0];
  expect(chosen, "seeded synthetic organization").toBeTruthy();
  customerId = chosen!.id;
  seedDatabase();

  const generator = await createApprovedDefinition(
    "hypothesis_generator",
    "M12 Generator",
    ["read_feed_item"],
  );
  hypothesisGeneratorId = generator.id;
  const triager = await createApprovedDefinition(
    "intel_ingest_triager",
    "M12 Triager",
    ["read_feed_item"],
  );
  triagerId = triager.id;

  const thread = await apiCall(
    analystCtx,
    "m12-onboarding-thread",
    "POST",
    `${API}/customers/${customerId}/onboarding/threads`,
    { title: "Онбординг логов" },
  );
  expect(thread.status, JSON.stringify(thread.body)).toBeLessThan(300);

  const seeded = await seedH1Run();
  runId = seeded.runId;
  hypothesisId = seeded.hypothesisId;
});

test.afterAll(async () => {
  await analystCtx?.dispose();
  await reviewerCtx?.dispose();
  await stopAll();
});

test("M12 H-06: Copilot UI, suggestions, entry points, badge, 360px and DOM hygiene", async ({
  page,
}) => {
  // Deliberate 422 responses must stay local to this spec: do not use the
  // shared watchPage() unexpected buffer that the next spec drains.
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];
  const apiRequests: URL[] = [];
  const externalRequests: string[] = [];
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error" && !message.text().includes("422")) {
      consoleErrors.push(message.text());
    }
  });
  page.on("request", (requestRequest) => {
    const url = new URL(requestRequest.url());
    if (url.origin !== new URL(frontendUrl).origin) {
      externalRequests.push(requestRequest.url());
    }
    if (url.pathname.startsWith("/api/")) {
      apiRequests.push(url);
    }
  });

  let analystSessionId = "";
  await page.setViewportSize({ width: 1440, height: 900 });

  await runStep("Report entry creates a pinned Copilot session and explains relevance", async () => {
    await page.goto(`/intelligence/${REPORT_ID}`);
    await expect(page.getByTestId("detail-drawer")).toBeVisible();
    await expect(page.getByTestId("copilot-ask-report")).toBeVisible();
    const reportAsk = page.getByTestId("copilot-ask-report").getByTestId("copilot-ask");
    await expect(
      page.getByTestId("detail-drawer").getByRole("heading", { name: REPORT_TITLE }),
    ).toBeVisible();
    await expect(reportAsk).toBeEnabled();
    await expect(reportAsk).toHaveAttribute("data-context", "REPORT");
    await reportAsk.click();
    await expect(page).toHaveURL(/\/copilot\/[0-9a-f-]+$/);
    analystSessionId = page.url().split("/copilot/")[1] ?? "";
    expect(analystSessionId).toMatch(/^[0-9a-f-]{36}$/);
    await expect(page.getByTestId("copilot-page")).toBeVisible();
    await expect(page.getByTestId("copilot-context-chip")).toContainText("Отчёт");
    await expect(page.getByTestId("copilot-context-chip")).toContainText("rev");
    await expect(page.getByTestId("copilot-input")).toBeVisible();
    await expect(page.getByTestId("copilot-agent-select")).toBeVisible();

    const options = await page.getByTestId("copilot-agent-select").locator("option").allTextContents();
    expect(options.join(" | ")).toContain("M12 Generator");
    expect(options.join(" | ")).toContain("Генератор гипотез");
    expect(options.join(" | ")).not.toContain("M12 Triager");

    await page.getByTestId("copilot-input").fill("почему relevance = MATCH");
    await page.getByTestId("copilot-send").click();
    await expect(page.getByTestId("copilot-message")).toHaveCount(2);
    await expect(page.getByTestId("copilot-message").nth(0)).toContainText(
      "почему relevance = MATCH",
    );
    await expect(page.getByTestId("copilot-message").nth(1)).toContainText(/relevance/i);
    await expect(page.getByTestId("copilot-tool-calls")).toBeVisible();
    await expect(page.getByTestId("copilot-tool-calls")).toContainText("explain_relevance");
    await expect(page.getByTestId("copilot-tool-calls")).toContainText("ALLOW");
    const firstAssistant = page.getByTestId("copilot-message").nth(1);
    const firstToggle = firstAssistant.getByTestId("copilot-message-toggle");
    await expect(firstToggle).toBeVisible();
    await expect(firstToggle).toHaveAttribute("aria-expanded", "false");
    await expect(firstToggle).toContainText("Показать полностью");
    await viewportScreenshot(page, "ui-pass-copilot-answer-compact-1440");
    await firstToggle.click();
    await expect(firstToggle).toHaveAttribute("aria-expanded", "true");
    await expect(firstAssistant).toContainText("Источник:");
    await viewportScreenshot(page, "ui-pass-copilot-answer-expanded-1440");
    await screenshot(page, "m12-copilot-report-session");
  });

  await runStep("Agent selector attributes a definition and a HUNT_HYPOTHESIS suggestion can be applied", async () => {
    await page.getByTestId("copilot-agent-select").selectOption("hypothesis_generator");
    await page.getByTestId("copilot-input").fill("сгенерируй гипотезу по отчёту");
    await page.getByTestId("copilot-send").click();
    const card = page.locator(
      '[data-testid="copilot-suggestion"][data-target-kind="HUNT_HYPOTHESIS"]',
    );
    await expect(card).toBeVisible();
    await expect(card).toHaveAttribute("data-status", "PROPOSED");
    await expect(page.getByTestId("copilot-msg-author").last()).toContainText("M12 Generator");
    await expect(page.getByTestId("copilot-msg-author").last()).toContainText(
      "Генератор гипотез",
    );
    await expect(page.getByTestId("copilot-msg-author").last()).toContainText("v1");
    await expect(card.getByTestId("copilot-apply")).toBeVisible();
    await expect(card.getByTestId("copilot-discard")).toBeVisible();
    // v2 composes the statement from atoms, so the report word "PowerShell" is
    // no longer echoed; the card carries the code-extracted command flag instead.
    await expect(card).toContainText("EncodedCommand");
    await expect(card.getByTestId("copilot-suggestion-details")).not.toHaveAttribute("open", "");
    await expect(card.getByTestId("copilot-suggestion-details")).toContainText("Детали предложения");
    await expect(card.getByTestId("copilot-apply")).toHaveAttribute("data-variant", "primary");
    await expect(page.getByTestId("copilot-send")).not.toHaveAttribute("data-variant", "primary");
    await assertWindowLocked(page, "copilot suggestion 1440");
    await expect(page.locator(".sidebar")).toBeVisible();
    await expect(page.getByTestId("copilot-composer")).toBeVisible();
    await assertFullyInsideViewport(page, "copilot-composer", "composer 1440");

    const generatorReply = page.getByTestId("copilot-message").nth(3);
    const generatorToggle = generatorReply.getByTestId("copilot-message-toggle");
    await expect(generatorToggle).toBeVisible();
    await expect(generatorToggle).toHaveAttribute("aria-expanded", "false");
    const collapsedReply = await generatorReply.innerText();
    expect(collapsedReply).toMatch(/Гипотеза H-?\d+ предложена/);
    expect(collapsedReply).toContain("решение за REVIEWER");
    expect(collapsedReply).not.toContain("idempotency");
    expect(collapsedReply).not.toContain("WAITING_HUMAN");
    await generatorToggle.click();
    await expect(generatorToggle).toHaveAttribute("aria-expanded", "true");
    await expect(generatorReply).toContainText("idempotency key");
    await expect(generatorReply).toContainText("WAITING_HUMAN");
    await generatorToggle.click();
    await expect(generatorToggle).toHaveAttribute("aria-expanded", "false");
    const firstReplyToggle = page
      .getByTestId("copilot-message")
      .nth(1)
      .getByTestId("copilot-message-toggle");
    await firstReplyToggle.click();
    await expect(firstReplyToggle).toHaveAttribute("aria-expanded", "false");
    await expect(generatorToggle).toHaveAttribute("aria-expanded", "false");
    await card.evaluate((element) => element.scrollIntoView({ block: "center" }));
    await assertWindowLocked(page, "copilot card centered 1440");
    await expect(page.locator(".sidebar")).toBeVisible();
    await expect(page.locator(".copilot-thread__head")).toBeVisible();
    await expect(page.getByTestId("copilot-composer")).toBeVisible();
    await assertFullyInsideViewport(page, "copilot-composer", "composer after card scroll 1440");
    for (const testId of ["copilot-suggestion", "copilot-apply", "copilot-discard"]) {
      await assertFullyInsideViewport(page, testId, `${testId} 1440`);
    }
    await viewportScreenshot(page, "ui-pass-copilot-suggestion-1440");
    await screenshot(page, "m12-copilot-suggestion-1440");

    // 360: default top after only a viewport resize (no reload, scripted scrolling or CSS injection).
    await page.setViewportSize({ width: 360, height: 800 });
    await expect(page.getByTestId("copilot-page")).toBeVisible();
    await expect(page.getByTestId("copilot-message")).toHaveCount(4);
    await expect(card).toBeVisible();
    await assertNoHorizontalOverflow(page, "copilot session with suggestion");
    await assertWindowLocked(page, "copilot suggestion 360");
    await expect(page.locator(".topbar")).toBeVisible();
    await expect(page.getByTestId("copilot-thread-title")).toBeVisible();
    await expect(page.getByTestId("copilot-composer")).toBeVisible();
    await assertFullyInsideViewport(page, "copilot-composer", "composer 360");
    await expect(card.getByTestId("copilot-apply")).toBeInViewport({ ratio: 1 });
    await expect(card.getByTestId("copilot-discard")).toBeInViewport({ ratio: 1 });
    await assertFullyInsideViewport(page, "copilot-apply", "apply 360");
    await assertFullyInsideViewport(page, "copilot-discard", "discard 360");
    await viewportScreenshot(page, "ui-pass-copilot-suggestion-360");
    await screenshot(page, "m12-copilot-360px");
    await page.setViewportSize({ width: 1440, height: 900 });

    await card.getByTestId("copilot-apply").click();
    await expect(card).toHaveAttribute("data-status", "APPLIED");
    await expect(card.getByTestId("copilot-suggestion-result")).toContainText("Применено");
    const link = card.getByRole("link");
    await expect(link).toHaveAttribute("href", "/hunt-reviews");
    await expect(card.getByTestId("copilot-apply")).toHaveCount(0);
    await expect(page.getByTestId("copilot-notice")).toContainText("применено");
    await screenshot(page, "m12-copilot-applied");

    // UI-pass v2: a second suggestion in the same session is discarded via the
    // same installed ApprovalRequest card and shows the Russian result label.
    await page.getByTestId("copilot-input").fill("сгенерируй гипотезу по отчёту");
    await page.getByTestId("copilot-send").click();
    const secondCard = page
      .locator('[data-testid="copilot-suggestion"][data-target-kind="HUNT_HYPOTHESIS"]')
      .filter({ hasText: "EncodedCommand" })
      .last();
    await expect(secondCard).toHaveAttribute("data-status", "PROPOSED");
    await expect(secondCard.getByTestId("copilot-discard")).toBeVisible();
    await expect(secondCard.getByTestId("copilot-apply")).toHaveAttribute("data-variant", "primary");
    await secondCard.getByTestId("copilot-discard").click();
    await expect(secondCard).toHaveAttribute("data-status", "DISCARDED");
    await expect(secondCard.getByTestId("copilot-suggestion-result")).toContainText("Отклонено");
    await expect(secondCard.getByTestId("copilot-apply")).toHaveCount(0);
    await expect(secondCard.getByTestId("copilot-discard")).toHaveCount(0);
    await page.getByTestId("copilot-suggestion").last().scrollIntoViewIfNeeded();
    await viewportScreenshot(page, "ui-pass-copilot-discarded-1440");
  });

  await runStep("Session filters and reviewer isolation hide the analyst session", async () => {
    await page.goto("/copilot");
    await expect(page.getByTestId("copilot-sessions")).toBeVisible();
    const currentSession = page
      .getByTestId("copilot-session-item")
      .filter({ hasText: REPORT_TITLE });
    await expect(currentSession).toBeVisible();
    await expect(currentSession).toContainText("Отчёт:");
    await page.getByTestId("copilot-filter-archived").click();
    await expect(currentSession).toHaveCount(0);
    await page.getByTestId("copilot-filter-all").click();
    await expect(currentSession).toBeVisible();

    const foreignGet = await apiCall(
      reviewerCtx,
      "m12-reviewer-cannot-read-analyst-session",
      "GET",
      `${API}/customers/${customerId}/copilot/sessions/${analystSessionId}`,
    );
    expect(foreignGet.status).toBe(404);

    await page.getByTestId("auth-switch-reviewer").click();
    await expect(
      page.getByTestId("copilot-session-item").filter({ hasText: REPORT_TITLE }),
    ).toHaveCount(0);
    await expect(page.getByTestId("copilot-message")).toHaveCount(0);
    const reviewerText = await page.locator("body").innerText();
    expect(reviewerText).not.toContain(REPORT_TITLE);
    await page.getByTestId("auth-switch-analyst").click();
    const analystSession = page
      .getByTestId("copilot-session-item")
      .filter({ hasText: REPORT_TITLE });
    await expect(analystSession).toBeVisible();
    await analystSession.click();
    await expect(page).toHaveURL(new RegExp(`/copilot/${analystSessionId}$`));
    await expect(page.getByTestId("copilot-message")).toHaveCount(6);
  });

  await runStep("422 secret rejection leaves no secret in the thread or DOM", async () => {
    const before = await page.getByTestId("copilot-message").count();
    await page.getByTestId("copilot-input").fill(CANARY_SECRET);
    await page.getByTestId("copilot-send").click();
    await expect(page.getByTestId("error-banner")).toBeVisible();
    await expect(page.getByTestId("error-banner")).toContainText(/secret/i);
    await expect(page.getByTestId("copilot-message")).toHaveCount(before);
    const dom = await page.evaluate(
      () =>
        document.body.innerHTML +
        "|" +
        Array.from(document.querySelectorAll("textarea,input"))
          .map((element) => (element as HTMLInputElement).value)
          .join("|"),
    );
    expect(dom).not.toContain(CANARY_SECRET);
    expect(dom).not.toContain("sk-canary-m12");
    expect(dom).not.toContain(CANARY_VAULT);
    expect(dom).not.toContain("vault://");
  });

  await runStep("Clean DOM, storage, and same-origin network", async () => {
    const dom = await page.evaluate(
      () =>
        document.body.innerHTML +
        "|" +
        Array.from(document.querySelectorAll("textarea,input"))
          .map((element) => (element as HTMLInputElement).value)
          .join("|"),
    );
    expect(dom).not.toContain("sk-");
    expect(dom).not.toContain("vault://");
    const storage = await page.evaluate(() =>
      JSON.stringify({ ...localStorage, ...sessionStorage }),
    );
    expect(storage).not.toContain("relevance");
    expect(storage).not.toContain("Почему relevance = MATCH");
    expect(storage).not.toContain(CANARY_SECRET);
    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
    expect(externalRequests).toEqual([]);
    const copilotBase = `/api/analyst/v1/customers/${customerId}/copilot/`;
    const copilotCalls = apiRequests.filter((url) => url.pathname.includes("copilot"));
    expect(copilotCalls.length).toBeGreaterThan(0);
    for (const url of copilotCalls) {
      expect(url.pathname.startsWith(copilotBase), url.pathname).toBe(true);
    }
    const copilotPaths = [...new Set(copilotCalls.map((url) => url.pathname))].sort();
    writeJsonArtifact("m12-ui/network.json", {
      copilotPaths,
      externalRequests,
      apiRequestCount: apiRequests.length,
    });
  });

  await runStep("360px /copilot has no horizontal overflow and keeps composer + topbar on screen", async () => {
    await page.setViewportSize({ width: 360, height: 800 });
    await page.goto(`/copilot/${analystSessionId}`);
    await expect(page.getByTestId("copilot-page")).toBeVisible();
    await expect(page.getByTestId("copilot-message")).toHaveCount(6);
    await assertNoHorizontalOverflow(page, "/copilot at 360px");
    await assertWindowLocked(page, "/copilot at 360px");
    await expect(page.locator(".topbar")).toBeVisible();
    await expect(page.getByTestId("copilot-composer")).toBeVisible();
    await assertFullyInsideViewport(page, "copilot-composer", "composer /copilot 360px");
    await page.setViewportSize({ width: 1280, height: 900 });
  });

  await runStep("Four entry points are present on their pages", async () => {
    await page.goto(`/hunt-hypotheses/${hypothesisId}`);
    await expect(
      page.locator('[data-testid="copilot-ask"][data-context="HUNT_HYPOTHESIS"]'),
    ).toBeVisible();

    await page.goto(`/run?run=${runId}`);
    await expect(page.getByTestId("hunt-run-page")).toBeVisible();
    await expect(
      page.locator('[data-testid="copilot-ask"][data-context="HARNESS_RUN"]'),
    ).toBeVisible();

    await page.goto("/onboarding");
    await expect(
      page.locator('[data-testid="copilot-ask"][data-context="FIELD_ONBOARDING"]'),
    ).toBeVisible();
  });

  await runStep("Agents registry shows Copilot badge only for the capable role", async () => {
    await page.goto("/agents-registry");
    await expect(page.getByTestId("agents-page")).toBeVisible();
    const capableBadge = page.getByTestId(`agent-copilot-badge-${hypothesisGeneratorId}`);
    await expect(capableBadge).toBeVisible();
    await expect(capableBadge).toContainText("Доступен в Copilot");
    await expect(page.getByTestId(`agent-copilot-badge-${triagerId}`)).toHaveCount(0);
    await screenshot(page, "m12-copilot-agents-badge");
  });
});
