import { createHash, randomUUID } from "node:crypto";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { ensureArtifacts, identities } from "./support/env";
import {
  executeSql,
  finalizeEvidence,
  runStep,
  screenshot,
  watchPage,
  writeArtifact,
} from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

/**
 * M10-08 end-to-end demo on MINIMAL SYNTHETIC TEST DATA.
 *
 * The owner's real QRadar log, external MCP token and cloud LLM key are
 * not available (A-10). Every report, feed payload, log line and canary here
 * is synthetic test data, never a real customer observation. The path is the
 * real one: profile -> onboarding/redaction -> authorized feed report ->
 * additive HTTP generation (in-contour deterministic model, zero network egress)
 * -> code-verified quote -> Sigma->AQL static check -> review queue -> few-shot.
 */

const API = "/api/analyst/v1";
const STEWARD = "steward@cyberjab.local";
const ORG_NAME = "Meridian Fintech";

const RAW_IP = "203.0.113.77";
const RAW_USER_ONE = "demo.canary.one";
const RAW_USER_TWO = "demo.canary.two";
const RAW_LOG =
  `eventName="Process Creation" CommandLine="powershell -enc AAAA" ` +
  `Image="svchost.exe" Username="${RAW_USER_ONE}" host="srv-01" srcip=${RAW_IP}\n\n` +
  `eventName="Process Creation" CommandLine="cmd.exe /c whoami" ` +
  `Image="cmd.exe" Username="${RAW_USER_TWO}" host="srv-02"\n`;

const QUOTE_A =
  "The loader executes PowerShell commands via technique T1059.001 on Windows hosts.";
const QUOTE_B =
  "A second intrusion used encoded PowerShell under technique T1059.001 on Windows.";
const BODY_A =
  "SYNTHETIC_TEST_DATA_REPORT_A The actor used a public-facing gateway. " +
  `${QUOTE_A} Command and control used an internal relay only.`;
const BODY_B =
  "SYNTHETIC_TEST_DATA_REPORT_B A separate cluster targeted the same sector. " +
  `${QUOTE_B} No other technique identifier appears here.`;
const TITLE_A = "M10-08 SYNTHETIC demo report A";
const TITLE_B = "M10-08 SYNTHETIC demo report B";
const SIGMA_RULE =
  "title: PowerShell process creation\n" +
  "detection:\n" +
  "  selection:\n" +
  "    CommandLine|contains: powershell\n" +
  "    Image|endswith: svchost\n" +
  "  condition: selection\n";
const SPLUNK_QUERY = 'index=main CommandLine="*powershell*"';
const LOG_SOURCE_TYPE = "Windows Sysmon";

const run = randomUUID().slice(0, 8);
const REPORT_A = randomUUID();
const REPORT_B = randomUUID();
const REVISION_A = randomUUID();
const REVISION_B = randomUUID();
const MATCH_A = randomUUID();
const MATCH_REV_A = randomUUID();
const MATCH_B = randomUUID();
const MCP_SOURCE = randomUUID();
const FEED_SOURCE = randomUUID();
const FEED_ITEM_A = randomUUID();
const FEED_ITEM_B = randomUUID();
const DIGEST_A = createHash("sha256").update(BODY_A, "utf8").digest("hex");
const DIGEST_B = createHash("sha256").update(BODY_B, "utf8").digest("hex");
const RATING_PROPOSAL_A = randomUUID();
const RATING_DECISION_A = randomUUID();
const RATING_PROPOSAL_DIGEST_A = createHash("sha256")
  .update(`m10-08-rating-proposal-${run}`)
  .digest("hex");
const RATING_DECISION_DIGEST_A = createHash("sha256")
  .update(`m10-08-rating-decision-${run}`)
  .digest("hex");

type Customer = { id: string; name: string };
type FeedItem = { report_id: string; title: string; summary: string; outcome: string };
type EvidenceQuote = {
  quote: string;
  reportRevisionId: string;
  reportDigest: string;
  verified: boolean;
};
type AqlMapping = { sigmaField: string; qradarField: string; source: string };
type Card = {
  id: string;
  revisionId: string;
  customerId: string;
  reportId: string;
  reportDigest: string;
  techniqueId: string;
  logSourceType: string;
  statement: string;
  evidence: EvidenceQuote[];
  admiralty: {
    sourceReliability: string | null;
    informationCredibility: string | null;
    confidence: string;
  };
  aqlDraft: {
    query: string;
    mapping: AqlMapping[];
    staticCheck: string;
    note: string;
  };
  status: string;
  note: string | null;
  linkedCustomerId: string | null;
  linkedAsset: { name: string; scope: string } | null;
  contentDigest: string;
  createdAt: string;
};

let analystCtx: APIRequestContext;
let reviewerCtx: APIRequestContext;
let stewardCtx: APIRequestContext;
let customerId = "";
let orgName = "";
let analystId = "";
let reviewerId = "";
let definitionId = "";
let uploadId = "";
let cardA: Card;
let cardB: Card;

function sqlString(value: string): string {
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

async function fillField(page: Page, label: string, value: string): Promise<void> {
  const field = page.locator("label.import-field").filter({ hasText: label }).locator("input");
  await field.fill(value);
}

async function openReviewNoteDetails(page: Page): Promise<void> {
  const details = page.getByTestId("hunt-review-note-details");
  await expect(details).toBeVisible();
  const open = await details.evaluate((element) => (element as HTMLDetailsElement).open);
  if (!open) {
    await details.locator(":scope > summary").click();
  }
  await expect(details).toHaveAttribute("open", "");
  await expect(page.getByTestId("hunt-review-note")).toBeVisible();
}

async function generateViaHttp(
  context: APIRequestContext,
  label: string,
  reportId: string,
): Promise<{ status: number; card: Card }> {
  const result = await apiCall(
    context,
    label,
    "POST",
    `${API}/customers/${customerId}/hunting/hypotheses/generate`,
    { reportId, uploadId, agentDefinitionId: definitionId },
  );
  return { status: result.status, card: result.body as Card };
}

function seedSyntheticDemoReport(): void {
  const rawA = {
    title: TITLE_A,
    summary: BODY_A,
    sigma: [SIGMA_RULE],
    splunk: [SPLUNK_QUERY],
  };
  const rawB = {
    title: TITLE_B,
    summary: BODY_B,
    sigma: [SIGMA_RULE],
  };
  const sql = `
DO $$
BEGIN
  INSERT INTO intelligence.reports (id, source_key)
  VALUES
    (CAST(${sqlString(REPORT_A)} AS uuid), ${sqlString(`feed:m10-08-synthetic-a-${run}`)}),
    (CAST(${sqlString(REPORT_B)} AS uuid), ${sqlString(`feed:m10-08-synthetic-b-${run}`)});

  INSERT INTO intelligence.report_revisions (
    id, report_id, revision_no, title, summary, affected_platforms,
    applicability, sectors, geography, content_digest)
  VALUES
    (CAST(${sqlString(REVISION_A)} AS uuid), CAST(${sqlString(REPORT_A)} AS uuid),
     1, ${sqlString(TITLE_A)}, ${sqlString(BODY_A)}, ARRAY['windows'],
     'exhaustive', ARRAY['finance'], ARRAY['Singapore'], ${sqlString(DIGEST_A)}),
    (CAST(${sqlString(REVISION_B)} AS uuid), CAST(${sqlString(REPORT_B)} AS uuid),
     1, ${sqlString(TITLE_B)}, ${sqlString(BODY_B)}, ARRAY['windows'],
     'exhaustive', ARRAY['finance'], ARRAY['Singapore'], ${sqlString(DIGEST_B)});

  INSERT INTO relevance.matches (id, customer_id, report_id)
  VALUES
    (CAST(${sqlString(MATCH_A)} AS uuid), CAST(${sqlString(customerId)} AS uuid),
     CAST(${sqlString(REPORT_A)} AS uuid)),
    (CAST(${sqlString(MATCH_B)} AS uuid), CAST(${sqlString(customerId)} AS uuid),
     CAST(${sqlString(REPORT_B)} AS uuid));

  INSERT INTO relevance.match_revisions (
    id, match_id, customer_id, report_id, report_revision_id,
    profile_revision_id, revision_no, rule_version, outcome,
    rationale, factors, content_digest, actor)
  VALUES (
    CAST(${sqlString(MATCH_REV_A)} AS uuid), CAST(${sqlString(MATCH_A)} AS uuid),
    CAST(${sqlString(customerId)} AS uuid), CAST(${sqlString(REPORT_A)} AS uuid),
    CAST(${sqlString(REVISION_A)} AS uuid), NULL, 1, 'relevance-v1', 'MATCH',
    'M10-08 synthetic demo match', '[]'::jsonb, ${sqlString(DIGEST_A)}, 'system');

  UPDATE relevance.matches
  SET current_revision_id = CAST(${sqlString(MATCH_REV_A)} AS uuid),
      effective_revision_id = CAST(${sqlString(MATCH_REV_A)} AS uuid)
  WHERE id = CAST(${sqlString(MATCH_A)} AS uuid);

  INSERT INTO intel.mcp_sources (
    id, customer_id, scope_key, url, auth_mode, auth_secret_ref,
    tool_allowlist, sync_schedule, enabled, source_reliability, status)
  VALUES (
    CAST(${sqlString(MCP_SOURCE)} AS uuid), CAST(${sqlString(customerId)} AS uuid),
    ${sqlString(`customer:${customerId}`)},
    ${sqlString(`https://intel.synthetic.example/mcp/m10-08-${run}`)},
    'token_header', 'vault://m10-08/synthetic/demo-ref',
    ARRAY['get_report'], 'interval:15m', false, 'B', 'ACTIVE');

  INSERT INTO intel.feed_sources (
    id, customer_id, scope_key, mcp_source_id, channel_key,
    source_reliability, status)
  VALUES (
    CAST(${sqlString(FEED_SOURCE)} AS uuid), CAST(${sqlString(customerId)} AS uuid),
    ${sqlString(`customer:${customerId}`)}, CAST(${sqlString(MCP_SOURCE)} AS uuid),
    ${sqlString(`m10-08-${run}`)}, 'B', 'ACTIVE');

  INSERT INTO intel.feed_items (
    id, customer_id, scope_key, source_id, external_id, content_digest,
    raw, tlp, report_id)
  VALUES
    (CAST(${sqlString(FEED_ITEM_A)} AS uuid), CAST(${sqlString(customerId)} AS uuid),
     ${sqlString(`customer:${customerId}`)}, CAST(${sqlString(FEED_SOURCE)} AS uuid),
     ${sqlString(`m10-08-demo-a-${run}`)}, ${sqlString(DIGEST_A)},
     CAST(${sqlString(JSON.stringify(rawA))} AS jsonb), 'CLEAR',
     CAST(${sqlString(REPORT_A)} AS uuid)),
    (CAST(${sqlString(FEED_ITEM_B)} AS uuid), CAST(${sqlString(customerId)} AS uuid),
     ${sqlString(`customer:${customerId}`)}, CAST(${sqlString(FEED_SOURCE)} AS uuid),
     ${sqlString(`m10-08-demo-b-${run}`)}, ${sqlString(DIGEST_B)},
     CAST(${sqlString(JSON.stringify(rawB))} AS jsonb), 'CLEAR',
     CAST(${sqlString(REPORT_B)} AS uuid));

  INSERT INTO agents.analyst_keys (customer_id, user_id, api_key_ref)
  VALUES (
    CAST(${sqlString(customerId)} AS uuid),
    CAST(${sqlString(analystId)} AS uuid),
    ${sqlString(`vault://cyberjab/customers/${customerId}/analysts/${analystId}/cloud-model-key`)})
  ON CONFLICT (customer_id, user_id)
  DO UPDATE SET api_key_ref = EXCLUDED.api_key_ref;

  INSERT INTO intel.feed_item_ratings (
    id, customer_id, scope_key, item_id, record_kind, source_reliability,
    credibility, proposed_by, author_id, rationale, content_digest)
  VALUES (
    CAST(${sqlString(RATING_PROPOSAL_A)} AS uuid),
    CAST(${sqlString(customerId)} AS uuid),
    ${sqlString(`customer:${customerId}`)},
    CAST(${sqlString(FEED_ITEM_A)} AS uuid), 'PROPOSAL', 'A', '2', 'rule',
    CAST(${sqlString(analystId)} AS uuid),
    'M10-08 synthetic canonical proposal',
    ${sqlString(RATING_PROPOSAL_DIGEST_A)});

  INSERT INTO intel.feed_item_ratings (
    id, customer_id, scope_key, item_id, record_kind, proposal_id,
    source_reliability, credibility, proposed_by, author_id, decided_by,
    decision, rationale, content_digest)
  VALUES (
    CAST(${sqlString(RATING_DECISION_A)} AS uuid),
    CAST(${sqlString(customerId)} AS uuid),
    ${sqlString(`customer:${customerId}`)},
    CAST(${sqlString(FEED_ITEM_A)} AS uuid), 'DECISION',
    CAST(${sqlString(RATING_PROPOSAL_A)} AS uuid), 'A', '2', 'rule',
    CAST(${sqlString(analystId)} AS uuid),
    CAST(${sqlString(reviewerId)} AS uuid), 'ACCEPTED',
    'M10-08 synthetic canonical decision',
    ${sqlString(RATING_DECISION_DIGEST_A)});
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
  stewardCtx = await apiContext(STEWARD);
  const analystMe = (await apiCall(analystCtx, "m10-08-me-analyst", "GET", `${API}/me`))
    .body as { id: string };
  const reviewerMe = (await apiCall(reviewerCtx, "m10-08-me-reviewer", "GET", `${API}/me`))
    .body as { id: string };
  analystId = analystMe.id;
  reviewerId = reviewerMe.id;
  expect(analystId).not.toBe(reviewerId);
  const customers = (await apiCall(analystCtx, "m10-08-customers", "GET", `${API}/customers`))
    .body as Customer[];
  const chosen = customers.find((row) => row.name === ORG_NAME) ?? customers[0];
  expect(chosen, "seeded synthetic organization").toBeTruthy();
  customerId = chosen!.id;
  orgName = chosen!.name;
  const definition = await apiCall(
    analystCtx,
    "m10-08-definition",
    "POST",
    `${API}/customers/${customerId}/agents/definitions`,
    {
      name: "M10-08 hypothesis generator",
      role: "hypothesis_generator",
      systemPrompt: "Generate one hunt hypothesis from authorized report metadata only.",
      model: "neutral-cloud-hypothesis",
      toolAllowlist: ["authorized_latest_report"],
      customerScope: customerId,
      guardrails: {},
      outputSchema: { type: "object", additionalProperties: false, properties: {} },
    },
  );
  expect(definition.status, JSON.stringify(definition.body)).toBe(201);
  definitionId = (definition.body as { id: string }).id;
  const approvedDefinition = await apiCall(
    reviewerCtx,
    "m10-08-definition-approve",
    "POST",
    `${API}/customers/${customerId}/agents/definitions/${definitionId}/decisions`,
    { expectedVersion: 1, decision: "ACCEPT", rationale: "M10-08 synthetic definition approved." },
  );
  expect(approvedDefinition.status, JSON.stringify(approvedDefinition.body)).toBe(200);
  const enabledDefinition = await apiCall(
    reviewerCtx,
    "m10-08-definition-enabled",
    "POST",
    `${API}/customers/${customerId}/agents/definitions/${definitionId}/enabled`,
    { enabled: true },
  );
  expect(enabledDefinition.status, JSON.stringify(enabledDefinition.body)).toBe(200);
  seedSyntheticDemoReport();
});

test.afterAll(async () => {
  const { summary } = finalizeEvidence({ ticket: "M10-08", candidateId: customerId });
  await analystCtx?.dispose();
  await reviewerCtx?.dispose();
  await stewardCtx?.dispose();
  await stopAll();
  if (summary.verdict !== "PASS") {
    throw new Error(`Evidence gate FAIL: ${summary.gate_failures.join("; ")}`);
  }
});

test("M10-08: client profile and log onboarding produce approved context and a masked structure", async ({
  page,
}) => {
  watchPage(page);

  await runStep("Profile: steward saves technologies and website, reviewer approves", async () => {
    await page.goto("/organizations");
    await expect(page.getByTestId("org-selector")).toBeVisible();
    await page.getByTestId("auth-switch-steward").click();
    await page.getByTestId("org-selector").selectOption({ label: orgName });
    await page.getByRole("tab", { name: "Профиль" }).click();
    await expect(page.getByTestId("profile-panel")).toBeVisible();
    await page.getByRole("button", { name: "Редактировать форму" }).click();
    await expect(page.getByTestId("import-dialog")).toBeVisible();
    await fillField(page, "Организация", orgName);
    await fillField(page, "Отрасль", "finance");
    await fillField(page, "География", "Singapore");
    await fillField(page, "Технологии / вендоры", "windows, exchange");
    await fillField(page, "Сайт", "https://meridian.example");
    await page.getByRole("button", { name: "Проверить и показать diff" }).click();
    const dialog = page.getByTestId("import-dialog");
    await expect(dialog.getByRole("heading", { name: "Изменения" })).toBeVisible();
    await expect(dialog).toContainText("website");
    await expect(dialog).toContainText("technologies");
    await expect(dialog).toContainText("https://meridian.example");
    await page.getByRole("button", { name: "Сохранить ревизию" }).click();
    await expect(page.getByTestId("import-dialog")).toHaveCount(0);
    const panel = page.getByTestId("profile-panel");
    await expect(panel).toContainText("https://meridian.example");
    await expect(panel).toContainText("windows, exchange");

    await page.getByTestId("auth-switch-reviewer").click();
    const bar = page.getByTestId("approval-bar");
    await expect(bar).toBeVisible();
    await bar.locator("textarea").fill("M10-08 synthetic demo: profile checked.");
    await bar.locator('button[type="submit"]').click();
    await expect(page.getByTestId("profile-panel")).toContainText("Одобрено");
    await screenshot(page, "m10-08-profile-approved");
  });

  await runStep("Onboarding: raw log is redacted before the DOM; structure shows *** only", async () => {
    await page.goto("/onboarding");
    await expect(page.getByTestId("hunt-log-onboarding")).toBeVisible();
    await page.getByTestId("auth-switch-analyst").click();
    await page.getByTestId("hunt-log-source").fill(LOG_SOURCE_TYPE);
    const raw = page.getByTestId("hunt-log-raw");
    await raw.fill(RAW_LOG);
    const uploadResponse = page.waitForResponse(
      (response) =>
        response.url().includes("/hunting/log-onboarding/uploads") &&
        response.request().method() === "POST",
    );
    await page.getByTestId("hunt-log-upload").click();
    const uploadJson = (await (await uploadResponse).json()) as {
      uploadId: string;
      eventNames: string[];
      fields: { name: string; examples: string[] }[];
    };
    uploadId = uploadJson.uploadId;
    expect(uploadId).not.toBe("");
    expect(uploadJson.eventNames).toEqual(["event-1"]);
    expect(uploadJson.fields.every((field) => field.examples.join() === "***")).toBe(true);
    expect(uploadJson.fields.map((field) => field.name)).toContain("CommandLine");

    const structure = page.getByTestId("hunt-log-structure");
    await expect(structure).toBeVisible();
    await expect(page.getByTestId("hunt-log-event-names")).toContainText("event-1");
    await expect(page.getByTestId("hunt-log-field").first()).toContainText("***");
    await expect(raw).toHaveValue("");
    const dom = await page.evaluate(
      () =>
        document.body.innerHTML +
        Array.from(document.querySelectorAll("textarea"))
          .map((element) => `${element.value}|${element.textContent ?? ""}`)
          .join("|"),
    );
    expect(dom).not.toContain(RAW_IP);
    expect(dom).not.toContain(RAW_USER_ONE);
    expect(dom).not.toContain(RAW_USER_TWO);
    expect(await structure.innerHTML()).not.toContain("Process Creation");
    await expect(page.getByTestId("hunt-log-redaction-status")).toContainText(
      "Ожидает подтверждения",
    );
    await screenshot(page, "m10-08-log-upload");
  });

  await runStep("Onboarding: reviewer confirms redaction, steward proposes, reviewer accepts", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    const confirm = page.getByTestId("hunt-log-confirm");
    await expect(confirm).toBeEnabled();
    await confirm.click();
    await expect(page.getByTestId("hunt-log-redaction-status")).toContainText(
      "Редакция подтверждена",
    );
    await page.getByTestId("auth-switch-steward").click();
    const propose = page.getByTestId("hunt-log-propose");
    await expect(propose).toBeEnabled();
    await propose.click();
    await expect(page.getByTestId("hunt-log-suggestion")).toBeVisible();
    await expect(page.getByTestId("hunt-log-preview")).toContainText("added");
    await page.getByTestId("auth-switch-reviewer").click();
    const accept = page.getByTestId("hunt-log-accept");
    await expect(accept).toBeVisible();
    await accept.click();
    await expect(page.getByTestId("hunt-log-notice")).toContainText(/инвентар/i);
    await screenshot(page, "m10-08-log-accepted");
  });
});

test("M10-08: authorized report generates a verified card with AQL; reviewer accepts", async ({
  page,
}) => {
  watchPage(page);

  await runStep("Report: authorized feed returns the synthetic report with its summary", async () => {
    const feed = (
      await apiCall(
        analystCtx,
        "m10-08-feed",
        "GET",
        `${API}/intelligence?customer_id=${customerId}`,
      )
    ).body as FeedItem[];
    const row = feed.find((item) => item.report_id === REPORT_A);
    expect(row, "seeded synthetic demo report in the authorized MATCH feed").toBeTruthy();
    expect(row!.title).toBe(TITLE_A);
    expect(row!.summary).toBe(BODY_A);
    expect(row!.outcome).toBe("MATCH");
  });

  await runStep("Generation: additive HTTP path returns a PROPOSED card and records its author once", async () => {
    const first = await generateViaHttp(analystCtx, "m10-08-generate-a", REPORT_A);
    expect(first.status, JSON.stringify(first.card)).toBe(201);
    cardA = first.card;
    expect(cardA.status).toBe("PROPOSED");
    expect(cardA.techniqueId).toBe("T1059.001");
    expect(cardA.logSourceType).toBe(LOG_SOURCE_TYPE);
    expect(cardA.reportId).toBe(REPORT_A);
    expect(cardA.reportDigest).toBe(DIGEST_A);
    expect(cardA.evidence.length).toBeGreaterThanOrEqual(1);
    for (const quote of cardA.evidence) {
      expect(quote.verified).toBe(true);
      expect(BODY_A).toContain(quote.quote);
      expect(quote.reportDigest).toBe(DIGEST_A);
    }
    expect(cardA.evidence.map((quote) => quote.quote)).toEqual([QUOTE_A]);
    expect(cardA.admiralty).toEqual({
      sourceReliability: "A",
      informationCredibility: "2",
      confidence: "HIGH",
    });
    expect(cardA.aqlDraft.staticCheck).toBe("PASS");
    expect(cardA.aqlDraft.query).toContain("LIKE");
    expect(cardA.aqlDraft.note).toContain("No query was executed");
    expect(cardA.aqlDraft.mapping).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          sigmaField: "CommandLine",
          qradarField: "CommandLine",
          source: "DETERMINISTIC",
        }),
        expect.objectContaining({
          sigmaField: "Image",
          qradarField: "Image",
          source: "DETERMINISTIC",
        }),
      ]),
    );
    const cardText = JSON.stringify(cardA);
    expect(cardText).not.toContain(RAW_USER_ONE);
    expect(cardText).not.toContain(RAW_IP);
    expect(cardText).not.toContain("vault://");

    const repeat = await generateViaHttp(analystCtx, "m10-08-generate-a-repeat", REPORT_A);
    expect(repeat.status).toBe(200);
    expect(repeat.card.id).toBe(cardA.id);
    const sql = executeSql(
      `SELECT
         (SELECT count(*) FROM hunting.hunt_hypotheses
           WHERE customer_id = '${customerId}' AND report_id = '${REPORT_A}') AS rows_for_report,
         (SELECT count(*) FROM governance.audit_events
           WHERE customer_id = '${customerId}' AND object_id = '${cardA.id}'
             AND action = 'HUNT_HYPOTHESIS_PROPOSED' AND actor_id = '${analystId}') AS author_events,
         (SELECT count(*) FROM hunting.hunt_hypothesis_evidence
           WHERE customer_id = '${customerId}' AND hypothesis_id = '${cardA.id}'
             AND verified) AS verified_quotes`,
    );
    writeArtifact("sql/m10-demo-generation-a.txt", sql);
    expect(parseRow(sql)).toEqual([1, 1, 1]);
  });

  await runStep("Card UI: statement, Admiralty, verified quote, ATT&CK, log source, AQL and mapping", async () => {
    await page.goto(`/hunt-hypotheses/${cardA.id}`);
    const card = page.getByTestId("hunt-hypothesis-card");
    await expect(card).toBeVisible();
    await expect(card.getByTestId("hunt-card-statement")).toContainText(QUOTE_A);
    await expect(card.getByTestId("hunt-card-status")).toContainText("Предложена");
    await expect(card.getByTestId("hunt-card-technique")).toHaveText("T1059.001");
    await expect(card.getByTestId("hunt-card-log-source")).toHaveText(LOG_SOURCE_TYPE);
    const admiralty = card.getByTestId("hunt-card-admiralty");
    await expect(admiralty).toContainText(cardA.admiralty.sourceReliability ?? "");
    await expect(admiralty).toContainText(cardA.admiralty.informationCredibility ?? "");
    await expect(admiralty).toContainText(cardA.admiralty.confidence);
    const evidence = card.getByTestId("hunt-card-evidence");
    await expect(evidence).toContainText(QUOTE_A);
    await expect(card.getByTestId("hunt-evidence-verified").first()).toHaveText(
      "Проверено кодом",
    );
    await expect(card.getByTestId("hunt-aql-query")).toContainText("CommandLine");
    await expect(card.getByTestId("hunt-aql-query")).toContainText("LIKE");
    await expect(card.getByTestId("hunt-aql-static-check")).toContainText("PASS");
    const mapping = card.getByTestId("hunt-aql-mapping");
    await expect(mapping).toContainText("CommandLine");
    await expect(mapping).toContainText("DETERMINISTIC");
    await expect(mapping).toContainText("Image");
    await expect(card).toContainText("No query was executed");
    const html = await page.evaluate(() => document.body.innerHTML);
    expect(html).not.toContain("vault://");
    expect(html).not.toContain(RAW_USER_ONE);
    await screenshot(page, "m10-08-card-generated");
  });

  await runStep("Review queue: reviewer accepts with note, linked customer and asset", async () => {
    await page.goto("/hunt-reviews");
    await expect(page.getByTestId("hunt-review-queue-page")).toBeVisible();
    const item = page.getByTestId("hunt-review-item").filter({ hasText: QUOTE_A });
    await expect(item).toHaveCount(1);
    await item.click();
    await expect(page.getByTestId("hunt-review-detail")).toContainText(QUOTE_A);
    await expect(page.getByTestId("hunt-review-accept")).toBeDisabled();

    await page.getByTestId("auth-switch-reviewer").click();
    const accept = page.getByTestId("hunt-review-accept");
    await expect(accept).toBeEnabled();
    await openReviewNoteDetails(page);
    await page.getByTestId("hunt-review-note").fill("M10-08 synthetic demo: confirmed.");
    await page.getByTestId("hunt-review-linked-customer").selectOption(customerId);
    await page.getByTestId("hunt-review-asset-name").fill("dc-01");
    await page.getByTestId("hunt-review-asset-scope").fill("corp.example");
    await accept.click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/принята/i);
    await expect(
      page.getByTestId("hunt-review-item").filter({ hasText: QUOTE_A }),
    ).toHaveCount(0);
    await screenshot(page, "m10-08-review-accepted");

    await page.goto(`/hunt-hypotheses/${cardA.id}`);
    const card = page.getByTestId("hunt-hypothesis-card");
    await expect(card.getByTestId("hunt-card-status")).toContainText("Принята");
    const review = card.getByTestId("hunt-card-review");
    await expect(review).toContainText("M10-08 synthetic demo: confirmed.");
    await expect(review).toContainText("dc-01");
    await expect(review).toContainText("corp.example");
    await screenshot(page, "m10-08-card-accepted");
  });
});

test("M10-08: next generation reuses accepted few-shot; reviewer rejects with a note", async ({
  page,
}) => {
  watchPage(page);

  await runStep("Few-shot: second report of the same sector and technique carries the precedent", async () => {
    const second = await generateViaHttp(analystCtx, "m10-08-generate-b", REPORT_B);
    expect(second.status, JSON.stringify(second.card)).toBe(201);
    cardB = second.card;
    expect(cardB.id).not.toBe(cardA.id);
    expect(cardB.status).toBe("PROPOSED");
    expect(cardB.admiralty).toEqual({
      sourceReliability: null,
      informationCredibility: null,
      confidence: "LOW",
    });
    expect(cardB.statement).toContain(`Precedent: ${cardA.statement}`);
    expect(cardB.statement).toContain(QUOTE_B);
    expect(cardB.evidence.map((quote) => quote.quote)).toEqual([QUOTE_B]);
    for (const quote of cardB.evidence) {
      expect(quote.verified).toBe(true);
      expect(BODY_B).toContain(quote.quote);
    }
    expect(cardB.aqlDraft.staticCheck).toBe("PASS");
    expect(cardB.aqlDraft.mapping.length).toBeGreaterThanOrEqual(2);
  });

  await runStep("Review queue: reviewer rejects the few-shot card with a note", async () => {
    await page.goto("/hunt-reviews");
    await page.getByTestId("auth-switch-reviewer").click();
    const item = page.getByTestId("hunt-review-item").filter({ hasText: QUOTE_B });
    await expect(item).toHaveCount(1);
    await item.click();
    await openReviewNoteDetails(page);
    await page
      .getByTestId("hunt-review-note")
      .fill("M10-08 synthetic demo: rejected as duplicate.");
    await page.getByTestId("hunt-review-reject").click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/отклонена/i);
    await expect(
      page.getByTestId("hunt-review-item").filter({ hasText: QUOTE_B }),
    ).toHaveCount(0);
    await screenshot(page, "m10-08-review-rejected");
    await page.goto(`/hunt-hypotheses/${cardB.id}`);
    const card = page.getByTestId("hunt-hypothesis-card");
    await expect(card.getByTestId("hunt-card-status")).toContainText("Отклонена");
    await expect(card.getByTestId("hunt-card-review")).toContainText(
      "M10-08 synthetic demo: rejected as duplicate.",
    );
    await screenshot(page, "m10-08-card-rejected");
  });

  await runStep("SQL: feedback, audit provenance, statuses and verified quotes are persisted", async () => {
    const sql = executeSql(
      `SELECT
         (SELECT count(*) FROM hunting.hunt_hypotheses
           WHERE customer_id = '${customerId}'
             AND id IN ('${cardA.id}', '${cardB.id}')) AS cards,
         (SELECT count(*) FROM hunting.hunt_hypotheses
           WHERE customer_id = '${customerId}' AND id = '${cardA.id}'
             AND status = 'ACCEPTED') AS accepted,
         (SELECT count(*) FROM hunting.hunt_hypotheses
           WHERE customer_id = '${customerId}' AND id = '${cardB.id}'
             AND status = 'REJECTED') AS rejected,
         (SELECT count(*) FROM hunting.hunt_hypothesis_feedback
           WHERE customer_id = '${customerId}' AND kind = 'ACCEPT'
             AND accepted_statement IS NOT NULL) AS accept_feedback,
         (SELECT count(*) FROM hunting.hunt_hypothesis_feedback
           WHERE customer_id = '${customerId}' AND kind = 'REJECT'
             AND accepted_statement IS NULL) AS reject_feedback,
         (SELECT count(*) FROM governance.audit_events
           WHERE customer_id = '${customerId}' AND action = 'HUNT_HYPOTHESIS_PROPOSED'
             AND object_id IN ('${cardA.id}', '${cardB.id}')
             AND actor_id = '${analystId}') AS author_events,
         (SELECT count(*) FROM governance.audit_events
           WHERE customer_id = '${customerId}' AND action = 'HUNT_HYPOTHESIS_ACCEPTED'
             AND object_id = '${cardA.id}') AS accepted_audit,
         (SELECT count(*) FROM governance.audit_events
           WHERE customer_id = '${customerId}' AND action = 'HUNT_HYPOTHESIS_REJECTED'
             AND object_id = '${cardB.id}') AS rejected_audit,
         (SELECT count(*) FROM hunting.hunt_hypothesis_evidence
           WHERE customer_id = '${customerId}'
             AND hypothesis_id IN ('${cardA.id}', '${cardB.id}') AND verified) AS verified_quotes`,
    );
    writeArtifact("sql/m10-demo-final.txt", sql);
    expect(parseRow(sql)).toEqual([2, 1, 1, 1, 1, 2, 1, 1, 2]);
  });
});
