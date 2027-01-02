import { createHash, randomUUID } from "node:crypto";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { ensureArtifacts, identities } from "./support/env";
import { executeSql, writeJsonArtifact } from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

/**
 * M11-H-09 runtime probe (Playwright) on synthetic data only.
 *
 * Proves the Run page keeps its runtime hygiene (no "Run in QRadar", no raw
 * log/PII/secret/vault canaries in the DOM, no console/page/network errors,
 * 360px layout), walks G0-G4 to H1, then continues the same run through H1/H2
 * to S7 and accepts H3 WITHOUT a manual memory revision: the UI must show the
 * deferred MEMORY_CANDIDATE_DEFERRED path, a DRAFT HUNT_REPORT and 0 deliveries.
 * The owner's live SIEM/LLM/Vault/data are not used (P-4).
 */

const API = "/api/analyst/v1";
const ORG_NAME = "Meridian Fintech";
// v2 (HARNESS_HYPOTHESIS_V2 default) needs code-extractable atoms in the
// verified quotes; the sentences below carry a process image, a command flag
// and a path so S2 yields contract-valid proposals instead of EMPTY_HYPOTHESES.
const QUOTE_A =
  "The loader executes PowerShell commands via technique T1059.001 on Windows hosts, " +
  "spawning powershell.exe with the -EncodedCommand flag and dropping " +
  "C:\\Users\\public\\Downloads\\invoice.doc before execution.";
const QUOTE_B =
  "Persistence uses a scheduled task via technique T1053.005 on Windows hosts, " +
  "launching svcrun.exe from C:\\Windows\\Temp with the -ru flag on startup.";
const CANARY_PII = "CANARY_M11_RUNTIME_PII_198.51.100.88";
const CANARY_SECRET = "CANARY_M11_RUNTIME_SECRET_sk-do-not-render";
const REPORT_BODY =
  "SYNTHETIC TEST DATA ONLY. " +
  `${QUOTE_A} ${QUOTE_B} ` +
  `Unrelated raw log canary ${CANARY_PII} ${CANARY_SECRET} must never reach the DOM.`;
const TITLE = `M11-09 RUNTIME probe report ${randomUUID().slice(0, 8)}`;
const SIGMA_RULE =
  "title: PowerShell process creation\n" +
  "detection:\n" +
  "  selection:\n" +
  "    CommandLine|contains: powershell\n" +
  "    Image|endswith: svchost\n" +
  "  condition: selection\n";
const SPLUNK_QUERY = 'index=main CommandLine="*powershell*"';
const LOG_SOURCE_TYPE = "windows_sysmon";

const runTag = randomUUID().slice(0, 8);
const REPORT_ID = randomUUID();
const REPORT_REVISION_ID = randomUUID();
const MATCH_ID = randomUUID();
const MATCH_REVISION_ID = randomUUID();
const PROFILE_REVISION_ID = randomUUID();
const INVENTORY_REVISION_ID = randomUUID();
const MCP_SOURCE_ID = randomUUID();
const FEED_SOURCE_ID = randomUUID();
const FEED_ITEM_ID = randomUUID();
const DEMO_DIGEST = createHash("sha256").update(REPORT_BODY, "utf8").digest("hex");
const PROFILE_DIGEST = createHash("sha256")
  .update(`m11-09-runtime-profile-${runTag}`, "utf8")
  .digest("hex");
const INVENTORY_DIGEST = createHash("sha256")
  .update(`m11-09-runtime-inventory-${runTag}`, "utf8")
  .digest("hex");

type Customer = { id: string; name: string };
type Me = { id: string; email: string; roles: string[] };

let analystCtx: APIRequestContext;
let reviewerCtx: APIRequestContext;
let customerId = "";
let analystId = "";
let reviewerId = "";
let probeRunId = "";
let commandCtx: APIRequestContext | null = null;

const issues: string[] = [];
const probeSteps: { name: string; status: "passed" | "failed" }[] = [];
const sqlEvidence: Record<string, unknown> = {};

function watchPage(page: Page): void {
  page.on("console", (message) => {
    if (message.type() === "error") {
      issues.push(`console.error: ${message.text()}`);
    }
  });
  page.on("pageerror", (error) => {
    issues.push(`pageerror: ${error.message}`);
  });
  page.on("requestfailed", (request) => {
    if (request.url().includes("/api/")) {
      issues.push(
        `requestfailed: ${request.method()} ${request.url()} (${request.failure()?.errorText ?? "unknown"})`,
      );
    }
  });
  page.on("response", (response) => {
    const url = response.url();
    if (url.includes("/api/") && response.status() >= 400) {
      issues.push(
        `API ${response.status()}: ${response.request().method()} ${url}`,
      );
    }
  });
}

async function step(name: string, body: () => Promise<void>): Promise<void> {
  try {
    await test.step(name, body);
    probeSteps.push({ name, status: "passed" });
  } catch (cause) {
    probeSteps.push({ name, status: "failed" });
    throw cause;
  }
}

async function assertCleanDom(page: Page): Promise<void> {
  const dom = await page.evaluate(
    () =>
      document.body.innerHTML +
      "|" +
      Array.from(document.querySelectorAll("textarea,input"))
        .map((element) => (element as HTMLInputElement | HTMLTextAreaElement).value)
        .join("|"),
  );
  expect(dom).not.toContain("Run in QRadar");
  expect(dom).not.toContain(CANARY_PII);
  expect(dom).not.toContain(CANARY_SECRET);
  expect(dom).not.toContain("vault://");
  expect(dom).not.toContain("SYNTHETIC_RAW_LOG_");
}

function sqlText(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

function parseRow(output: string): number[] {
  const line = output
    .split(/\r?\n/)
    .map((row) => row.trim())
    .filter((row) => /^\d+(\s*\|\s*\d+)+$/.test(row))
    .pop();
  return line ? line.split("|").map((value) => Number(value.trim())) : [];
}

function seedDatabase(): void {
  const profileContent = {
    sector: "finance",
    geo: ["Singapore"],
    platforms: [LOG_SOURCE_TYPE],
    technologies: [LOG_SOURCE_TYPE, "website"],
    website: "https://meridian.example",
  };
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
  const rawFeed = {
    title: TITLE,
    summary: REPORT_BODY,
    sigma: [SIGMA_RULE],
    splunk: [SPLUNK_QUERY],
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
     CAST(${sqlText(reviewerId)} AS uuid), 'm11-09 synthetic approval',
     ${sqlText(`m11-09-profile-${runTag}`)});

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
     ${sqlText(INVENTORY_DIGEST)}, 'm11-09-v1', CAST(${sqlText(analystId)} AS uuid));
  INSERT INTO customers.revision_approvals
    (id, customer_id, entity_type, revision_id, revision_no, content_digest,
     decision, approver_id, rationale, correlation_id)
  VALUES
    (CAST(${sqlText(randomUUID())} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     'inventory', CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid),
     v_inventory_revision_no, ${sqlText(INVENTORY_DIGEST)}, 'APPROVED',
     CAST(${sqlText(reviewerId)} AS uuid), 'm11-09 synthetic approval',
     ${sqlText(`m11-09-inventory-${runTag}`)});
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
    (CAST(${sqlText(REPORT_ID)} AS uuid), ${sqlText(`feed:m11-09-runtime-${runTag}`)});

  INSERT INTO intelligence.report_revisions
    (id, report_id, revision_no, title, summary, affected_platforms,
     applicability, sectors, geography, content_digest)
  VALUES
    (CAST(${sqlText(REPORT_REVISION_ID)} AS uuid), CAST(${sqlText(REPORT_ID)} AS uuid),
     1, ${sqlText(TITLE)}, ${sqlText(REPORT_BODY)}, ARRAY['${LOG_SOURCE_TYPE}'],
     'exhaustive', ARRAY['finance'], ARRAY['Singapore'], ${sqlText(DEMO_DIGEST)});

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
     'm11-09 synthetic runtime match', '[]'::jsonb, ${sqlText(DEMO_DIGEST)}, 'system');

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
     ${sqlText(`https://intel.feed.example/mcp/m11-09-${runTag}`)},
     'token_header', 'vault://m11-09/synthetic/runtime-ref',
     ARRAY['get_report'], 'interval:15m', false, 'B', 'ACTIVE');

  INSERT INTO intel.feed_sources
    (id, customer_id, scope_key, mcp_source_id, channel_key,
     source_reliability, status)
  VALUES
    (CAST(${sqlText(FEED_SOURCE_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(MCP_SOURCE_ID)} AS uuid),
     ${sqlText(`m11-09-${runTag}`)}, 'B', 'ACTIVE');

  INSERT INTO intel.feed_items
    (id, customer_id, scope_key, source_id, external_id, content_digest,
     raw, tlp, report_id)
  VALUES
    (CAST(${sqlText(FEED_ITEM_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(FEED_SOURCE_ID)} AS uuid),
     ${sqlText(`m11-09-runtime-${runTag}`)}, ${sqlText(DEMO_DIGEST)},
     CAST(${sqlText(JSON.stringify(rawFeed))} AS jsonb), 'CLEAR',
     CAST(${sqlText(REPORT_ID)} AS uuid));
END $$;
`;
  executeSql(sql);
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystCtx = await apiContext(identities.analyst);
  reviewerCtx = await apiContext(identities.reviewer);
  commandCtx = await apiContext(identities.analyst);
  const analystMe = (await apiCall(analystCtx, "m11-09-me-analyst", "GET", `${API}/me`))
    .body as Me;
  const reviewerMe = (await apiCall(reviewerCtx, "m11-09-me-reviewer", "GET", `${API}/me`))
    .body as Me;
  analystId = analystMe.id;
  reviewerId = reviewerMe.id;
  expect(analystId).not.toBe(reviewerId);
  const customers = (
    await apiCall(analystCtx, "m11-09-customers", "GET", `${API}/customers`)
  ).body as Customer[];
  const chosen = customers.find((row) => row.name === ORG_NAME) ?? customers[0];
  expect(chosen, "seeded synthetic organization").toBeTruthy();
  customerId = chosen!.id;
  seedDatabase();
});

test.afterAll(async () => {
  writeJsonArtifact("m11-runtime-probe.json", {
    ticket: "M11-H-09",
    run_id: probeRunId,
    customer_id: customerId,
    steps: probeSteps,
    issues,
    sql: sqlEvidence,
    verdict: probeSteps.every((item) => item.status === "passed") && issues.length === 0
      ? "PASS"
      : "FAIL",
  });
  await analystCtx?.dispose();
  await reviewerCtx?.dispose();
  await commandCtx?.dispose();
  await stopAll();
});

test("M11-H-09 runtime probe: Run page hygiene, gates/timeline, 360px and no SIEM execution", async ({
  page,
}) => {
  watchPage(page);

  await step("Run page: terminology, clean DOM and no Run in QRadar", async () => {
    await page.goto("/run");
    await expect(page.getByTestId("hunt-run-page")).toBeVisible();
    await expect(page.getByTestId("harness-terminology")).toContainText(
      /аналитическая гипотеза/i,
    );
    await expect(page.getByTestId("harness-terminology")).toContainText(/хант-гипотеза/i);
    await expect(page.getByTestId("harness-terminology")).toContainText(
      /принята к охоте/i,
    );
    await assertCleanDom(page);
  });

  await step("Launch run; G0..G4 PASS and timeline artifacts to H1", async () => {
    await page.getByTestId("harness-report-select").selectOption({ label: TITLE });
    await page.getByTestId("harness-start-run").click();
    await expect
      .poll(
        async () => {
          const summary = page.getByTestId("harness-run-summary");
          if ((await summary.count()) === 0) {
            return "";
          }
          return (await summary.getAttribute("data-run-id")) ?? "";
        },
        { timeout: 15_000 },
      )
      .not.toBe("");
    probeRunId = (await page.getByTestId("harness-run-summary").getAttribute("data-run-id")) ?? "";
    expect(probeRunId).not.toBe("");
    await expect(page.getByTestId("harness-run-status")).toContainText("RUNNING");
    await expect(page.getByTestId("harness-run-stage")).toContainText("S0");
    await expect(page.getByTestId("harness-context-pins")).toContainText("MATCH");
    await expect(page.getByTestId("harness-details")).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("harness-timeline")).not.toBeVisible();
    await expect(page.locator('[data-testid="hunt-run-page"] .primary:visible')).toHaveCount(1);
    await page.getByTestId("harness-details").locator(":scope > summary").click();
    await expect(page.getByTestId("harness-details")).toHaveAttribute("open", "");

    const advance = page.getByTestId("harness-advance-run");
    await advance.click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S1");
    await expect(
      page.getByTestId("harness-gate-item").filter({ hasText: "G0" }),
    ).toContainText("PASS");
    await expect(
      page.getByTestId("harness-stage-item").filter({ hasText: "S0" }),
    ).toBeVisible();
    await assertCleanDom(page);

    await advance.click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S2");
    await advance.click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S3");
    await advance.click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S4");
    await advance.click();
    await expect(page.getByTestId("harness-run-status")).toContainText("WAITING_HUMAN");
    await expect(page.getByTestId("harness-run-status")).toContainText("Ждёт ревью");
    await expect(page.getByTestId("harness-run-stage")).toContainText("H1");
    const visibleSummary = await page.getByTestId("harness-run-summary").innerText();
    expect(visibleSummary).not.toContain(probeRunId);
    expect(visibleSummary).not.toMatch(/[0-9a-f]{32,}/);
    await expect(page.getByTestId("harness-open-review")).toHaveClass(/primary/);
    await expect(page.locator('[data-testid="hunt-run-page"] .primary:visible')).toHaveCount(1);
    for (const gate of ["G0", "G1", "G2", "G3", "G4"]) {
      await expect(
        page.getByTestId("harness-gate-item").filter({ hasText: gate }).first(),
      ).toContainText(/PASS|GO/);
    }
    expect(await page.getByTestId("harness-artifact-item").count()).toBeGreaterThanOrEqual(7);
    await expect(page.getByTestId("harness-timeline")).toContainText("QUERY_DRAFT");
    await expect(page.getByTestId("harness-timeline")).toContainText("HUNT_PLAN");
    await expect(page.getByTestId("harness-timeline")).toContainText("Хант-гипотеза");
    await assertCleanDom(page);
  });

  await step("360px viewport: Run page has no horizontal scroll", async () => {
    await page.setViewportSize({ width: 360, height: 800 });
    await page.goto(`/run?run=${probeRunId}`);
    await expect(page.getByTestId("harness-run-summary")).toBeVisible();
    const metrics = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth,
      body: document.body.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    sqlEvidence.mobile_360 = metrics;
    expect(metrics.doc).toBeLessThanOrEqual(metrics.client + 1);
    expect(metrics.body).toBeLessThanOrEqual(metrics.client + 1);
    await page.setViewportSize({ width: 1280, height: 720 });
  });

  await step("No console errors, page errors or failed API responses", async () => {
    expect(issues, issues.join("; ")).toEqual([]);
  });
});

test("M11-H-09 runtime probe: H3 deferred path shows DRAFT, 0 deliveries, MEMORY_CANDIDATE_DEFERRED", async ({
  page,
}) => {
  watchPage(page);

  await step("H1 queue: reviewer accepts both harness cards", async () => {
    await page.goto("/hunt-reviews");
    await expect(page.getByTestId("hunt-review-queue-page")).toBeVisible();
    await page.getByTestId("auth-switch-reviewer").click();
    // A v2 card statement is code-composed from atoms and no longer embeds the
    // report quote, so the queue row is matched by its technique id.
    for (const techniqueId of ["T1059.001", "T1053.005"]) {
      const card = page.getByTestId("hunt-review-item").filter({ hasText: techniqueId });
      await expect(card).toHaveCount(1);
      await card.click();
      await expect(page.getByTestId("harness-origin-note")).toBeVisible();
      const originDetails = page
        .getByTestId("harness-origin-note")
        .locator(":scope > details")
        .first();
      await expect(originDetails).not.toHaveAttribute("open", "");
      const originClosedText = await page.getByTestId("harness-origin-note").innerText();
      expect(originClosedText).not.toContain(analystId);
      expect(originClosedText).not.toContain(reviewerId);
      await originDetails.locator(":scope > summary").click();
      await expect(originDetails).toHaveAttribute("open", "");
      await expect(page.getByTestId("harness-origin-note")).toContainText(analystId);
      await expect(page.getByTestId("harness-origin-note")).toContainText(reviewerId);
      await expect(page.getByTestId("harness-origin-note")).toContainText(
        /self-review|403/i,
      );
      await expect(
        page.getByTestId("harness-origin-note").getByTestId("harness-origin-author"),
      ).toBeVisible();
      const noteDetails = page.getByTestId("hunt-review-note-details");
      await expect(noteDetails).not.toHaveAttribute("open", "");
      await noteDetails.locator(":scope > summary").click();
      await expect(noteDetails).toHaveAttribute("open", "");
      await page.getByTestId("hunt-review-note").fill("M11-09 synthetic: accepted.");
      await page.getByTestId("hunt-review-accept").click();
      await expect(page.getByTestId("hunt-review-notice")).toContainText(/принят/i);
      await expect(
        page.getByTestId("hunt-review-item").filter({ hasText: techniqueId }),
      ).toHaveCount(0);
      await page.waitForLoadState("networkidle");
    }
    await assertCleanDom(page);
  });

  await step("Outcome form: FP/BENIGN safe cell yields REFUTED on the Run page", async () => {
    await page.goto(`/run?run=${probeRunId}`);
    await page.getByTestId("auth-switch-analyst").click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S6");
    const form = page.getByTestId("harness-outcome-form");
    await expect(form).toBeVisible();
    await expect(form).not.toContainText("Run in QRadar");
    expect(await form.getByTestId("harness-copy-aql").count()).toBe(2);
    const rows = form.getByTestId("harness-hit-row");
    await expect(rows).toHaveCount(2);
    const rowOne = rows.filter({ hasText: "story-1" });
    const rowTwo = rows.filter({ hasText: "story-2" });
    await rowOne.getByTestId("harness-hit-enabled").check();
    await rowOne.getByTestId("harness-hit-disposition").selectOption("FP");
    await rowTwo.getByTestId("harness-hit-enabled").check();
    await rowTwo.getByTestId("harness-hit-disposition").selectOption("BENIGN");
    await form.getByTestId("harness-outcome-submit").click();
    const result = page.getByTestId("harness-outcome-result");
    await expect(result).toBeVisible();
    await expect(result).toContainText("REFUTED");
    await expect(page.getByTestId("harness-run-status")).toContainText("WAITING_HUMAN");
    await expect(page.getByTestId("harness-run-stage")).toContainText("H2");
    await assertCleanDom(page);
    await page.waitForLoadState("networkidle");
  });

  await step("H2 queue: reviewer accepts the outcome", async () => {
    await page.goto("/hunt-reviews");
    await expect(page.getByTestId("harness-review-tab-h2")).toBeVisible();
    await page.getByTestId("auth-switch-reviewer").click();
    await page.getByTestId("harness-review-tab-h2").click();
    const h2Panel = page.getByTestId("harness-h2-panel");
    await expect(h2Panel).toBeVisible();
    await expect(h2Panel).toContainText("REFUTED");
    await expect(h2Panel.getByTestId("harness-h2-author")).toContainText(analystId);
    await expect(h2Panel.getByTestId("harness-h2-author")).not.toContainText(reviewerId);
    await h2Panel.getByTestId("harness-h2-note").fill("M11-09 synthetic: H2 accepted.");
    await h2Panel.getByTestId("harness-h2-accept").click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/H2|итог/i);
    await expect(page.getByTestId("harness-h2-panel")).toHaveCount(0);
    await assertCleanDom(page);
    await page.waitForLoadState("networkidle");
  });

  await step("S7 draft: DRAFT label, disclaimer, artifactRefs and memory candidates", async () => {
    await page.getByTestId("auth-switch-analyst").click();
    await page.goto(`/run?run=${probeRunId}`);
    await expect(page.getByTestId("harness-run-stage")).toContainText("S7");
    await page.getByTestId("harness-advance-run").click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("H3");
    await expect(page.getByTestId("harness-run-status")).toContainText("WAITING_HUMAN");
    const draft = page.getByTestId("harness-report-draft");
    await expect(draft).toBeVisible();
    await expect(draft.getByTestId("harness-report-draft-label")).toContainText(
      "Черновик · 0 доставок",
    );
    await expect(draft.getByTestId("harness-report-memory-policy")).toContainText(
      "Память — только после ручного H3",
    );
    await expect(draft.getByTestId("harness-report-disclaimer")).toContainText(
      "внешний отчёт ≠ локальная валидация",
    );
    const refs = draft.getByTestId("harness-report-ref");
    expect(await refs.count()).toBeGreaterThanOrEqual(2);
    await expect(refs.first()).toContainText(/[0-9a-f]{8}-/);
    await expect(draft.getByTestId("harness-memory-candidate")).toHaveCount(2);
    await assertCleanDom(page);
  });

  await step("H3 ACCEPT without memory revision: DRAFT, 0 deliveries, deferred memory", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    await expect(page.getByTestId("harness-h3-form")).toBeVisible();
    await expect(page.getByTestId("harness-h3-author")).toContainText(analystId);
    await expect(page.getByTestId("harness-h3-author")).not.toContainText(reviewerId);
    await page.getByTestId("harness-h3-note").fill("M11-09 synthetic: H3 accepted.");
    await expect(page.getByTestId("harness-h3-memory-revision")).toHaveValue("");
    await page.getByTestId("harness-h3-accept").click();
    const result = page.getByTestId("harness-h3-result");
    await expect(result).toBeVisible();
    await expect(result).toContainText("H3 ACCEPT");
    await expect(result).toContainText("MEMORY_CANDIDATE_DEFERRED");
    await expect(result).toContainText("HUNT_REPORT DRAFT создан");
    await expect(result).toContainText("0 доставок");
    await expect(page.getByTestId("harness-h3-memory-result")).toContainText(
      "MEMORY_CANDIDATE_DEFERRED · память отложена до ручного memoryRevisionId",
    );
    await expect(page.getByTestId("harness-run-status")).toContainText("COMPLETED");
    await expect(page.getByTestId("harness-run-stage")).toContainText("DONE");
    await expect(
      page.getByTestId("harness-artifact-item").filter({ hasText: "HUNT_REPORT_DRAFT" }),
    ).toContainText("ACCEPTED");
    await assertCleanDom(page);
    await page.waitForLoadState("networkidle");
  });

  await step("SQL: 1 HUNT_REPORT draft, 0 deliveries/exports/memory, deferred H3 gate", async () => {
    const sql = executeSql(
      `SELECT
         (SELECT count(*) FROM products.products
           WHERE customer_id = '${customerId}'
             AND product_type = 'HUNT_REPORT'
             AND harness_run_id = '${probeRunId}') AS hunt_products,
         (SELECT count(*) FROM products.deliveries d
           JOIN products.products p ON p.id = d.product_id
           WHERE p.harness_run_id = '${probeRunId}') AS deliveries,
         (SELECT count(*) FROM products.export_artifacts e
           JOIN products.products p ON p.id = e.product_id
           WHERE p.harness_run_id = '${probeRunId}') AS exports,
         (SELECT count(*) FROM memory.records
           WHERE customer_id = '${customerId}'
             AND scope_key = 'harness:${probeRunId}') AS memory_records,
         (SELECT count(*) FROM harness.gate_results
           WHERE run_id = '${probeRunId}'
             AND gate = 'H3' AND outcome = 'ACCEPT'
             AND reason_code = 'MEMORY_CANDIDATE_DEFERRED') AS deferred_gate`,
    );
    sqlEvidence.h3_deferred = sql.trim();
    expect(parseRow(sql)).toEqual([1, 0, 0, 0, 1]);
    const deliveryApi = await apiCall(
      commandCtx!,
      "m11-09-products-list",
      "GET",
      `${API}/products`,
    );
    expect(deliveryApi.status).toBe(200);
    sqlEvidence.legacy_products_status = deliveryApi.status;
  });

  await step("No console errors, page errors or failed API responses", async () => {
    expect(issues, issues.join("; ")).toEqual([]);
  });
});
