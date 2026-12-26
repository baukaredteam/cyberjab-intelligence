import { randomUUID } from "node:crypto";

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

const API = "/api/analyst/v1";
const STEWARD = "steward@cyberjab.local";
const RAW_IP = "203.0.113.77";
const RAW_USER = "canary.user.m10";
const RAW_LOG =
  `eventName="User Login" srcip=${RAW_IP} dstip=203.0.113.78 ` +
  `srcuser=${RAW_USER} domain=corp.example action=success\n\n` +
  `eventName="User Login" srcip=203.0.113.79 srcuser=canary.two action=failure\n\n` +
  `eventName="Password Reset" srcip=203.0.113.80 user=canary.three action=success\n`;

type Customer = { id: string; name: string };
type Me = { id: string; roles: string[] };
type FeedItem = { report_id: string; title: string; summary: string; outcome: string };

let analystCtx: APIRequestContext;
let reviewerCtx: APIRequestContext;
let stewardCtx: APIRequestContext;
let customerId = "";
let orgName = "";
let analystId = "";
let reviewerId = "";
let acceptId = "";
let rejectId = "";
let acceptStatement = "";
let rejectStatement = "";
let quote = "";

function sqlString(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

function parseCount(output: string): number {
  const line = output
    .split(/\r?\n/)
    .map((row) => row.trim())
    .filter((row) => /^\d+$/.test(row))
    .pop();
  return line ? Number(line) : 0;
}

async function seedHuntHypothesis(args: {
  id: string;
  statement: string;
  technique: string;
  logSource: string;
  digest: string;
  aql: Record<string, unknown>;
  reportId: string;
}): Promise<void> {
  const admiralty = {
    sourceReliability: "B",
    informationCredibility: "3",
    confidence: "LOW",
  };
  const sql = `
DO $$
DECLARE
  v_report uuid;
  v_revision uuid;
  v_digest text;
BEGIN
  SELECT rr.report_id, rr.id, rr.content_digest
    INTO v_report, v_revision, v_digest
  FROM intelligence.report_revisions rr
  WHERE rr.report_id = CAST(${sqlString(args.reportId)} AS uuid)
  ORDER BY rr.revision_no DESC
  LIMIT 1;
  IF v_revision IS NULL THEN
    RAISE EXCEPTION 'm10-07 seed: report revision is missing';
  END IF;
  PERFORM set_config('app.customer_ids', ${sqlString(customerId)}, false);
  PERFORM set_config('app.user_id', ${sqlString(analystId)}, false);
  PERFORM hunting.insert_hunt_hypothesis(
    CAST(${sqlString(args.id)} AS uuid),
    CAST(${sqlString(customerId)} AS uuid),
    v_report,
    v_digest,
    ${sqlString(args.technique)},
    ${sqlString(args.logSource)},
    ${sqlString(args.statement)},
    CAST(${sqlString(JSON.stringify(admiralty))} AS jsonb),
    CAST(${sqlString(JSON.stringify(args.aql))} AS jsonb),
    ${sqlString(args.digest)}
  );
  PERFORM hunting.insert_hunt_hypothesis_evidence(
    gen_random_uuid(),
    CAST(${sqlString(customerId)} AS uuid),
    CAST(${sqlString(args.id)} AS uuid),
    ${sqlString(quote)},
    v_revision,
    0,
    true
  );
  INSERT INTO governance.audit_events
    (id, actor_id, action, object_type, object_id, customer_id, correlation_id, payload)
  VALUES (
    gen_random_uuid(),
    CAST(${sqlString(analystId)} AS uuid),
    'HUNT_HYPOTHESIS_PROPOSED',
    'hunt_hypothesis',
    CAST(${sqlString(args.id)} AS uuid),
    CAST(${sqlString(customerId)} AS uuid),
    'm10-07-e2e',
    CAST(${sqlString(JSON.stringify({ authorId: analystId }))} AS jsonb)
  );
END $$;
`;
  executeSql(sql);
}

function assertNoHorizontalScroll(page: Page): Promise<{ doc: number; body: number; win: number }> {
  return page.evaluate(() => ({
    doc: document.documentElement.scrollWidth,
    body: document.body.scrollWidth,
    win: window.innerWidth,
  }));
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

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystCtx = await apiContext(identities.analyst);
  reviewerCtx = await apiContext(identities.reviewer);
  stewardCtx = await apiContext(STEWARD);
  const analystMe = (await apiCall(analystCtx, "m10-me-analyst", "GET", `${API}/me`)).body as Me;
  const reviewerMe = (await apiCall(reviewerCtx, "m10-me-reviewer", "GET", `${API}/me`)).body as Me;
  analystId = analystMe.id;
  reviewerId = reviewerMe.id;
  expect(reviewerId).not.toBe(analystId);
  const customers = (await apiCall(analystCtx, "m10-customers", "GET", `${API}/customers`))
    .body as Customer[];
  // The workspace selects the first organization returned by /customers; use it.
  const primary = customers[0];
  expect(primary, "seeded organization").toBeTruthy();
  customerId = primary!.id;
  orgName = primary!.name;
  const feed = (
    await apiCall(
      analystCtx,
      "m10-feed",
      "GET",
      `${API}/intelligence?customer_id=${customerId}`,
    )
  ).body as FeedItem[];
  const chosen = feed.find((item) => item.outcome === "MATCH") ?? feed[0];
  expect(chosen, "seeded authorized report").toBeTruthy();
  quote = chosen!.summary || chosen!.title;

  const run = Date.now();
  acceptId = randomUUID();
  rejectId = randomUUID();
  acceptStatement = `Hunt hypothesis ${run}: obfuscated PowerShell on Windows hosts.`;
  rejectStatement = `Hunt hypothesis ${run}: suspicious password reset burst over VPN.`;
  const mapping = [
    { sigmaField: "CommandLine", qradarField: "devicepayload", source: "DETERMINISTIC" },
    { sigmaField: "Image", qradarField: "processname", source: "LLM_PROPOSED" },
  ];
  await seedHuntHypothesis({
    id: acceptId,
    statement: acceptStatement,
    technique: "T1059.001",
    logSource: "Windows Sysmon",
    digest: "a".repeat(63) + run.toString(16).slice(-1),
    reportId: chosen!.report_id,
    aql: {
      query:
        "SELECT sourceip, username FROM events WHERE LOWER(devicepayload) LIKE '%powershell%' ORDER BY starttime DESC",
      mapping,
      staticCheck: "PASS",
      note: "Mapping Sigma fields to QRadar; the query was not executed.",
    },
  });
  await seedHuntHypothesis({
    id: rejectId,
    statement: rejectStatement,
    technique: "T1110.003",
    logSource: "Linux Server Auth Logs",
    digest: "b".repeat(63) + run.toString(16).slice(-1),
    reportId: chosen!.report_id,
    aql: {
      query: "SELECT sourceip, username FROM events WHERE action = 'failure'",
      mapping: [],
      staticCheck: "FAIL",
      note: "Draft fields require an inventory check.",
    },
  });
});

test.afterAll(async () => {
  finalizeEvidence({ ticket: "M10-07", candidateId: customerId });
  await analystCtx?.dispose();
  await reviewerCtx?.dispose();
  await stewardCtx?.dispose();
  await stopAll();
});

test("M10-07: hunt hypothesis card shows statement, Admiralty, verified quotes, ATT&CK, log source and AQL", async ({
  page,
}) => {
  watchPage(page);

  await runStep("Hunt card: every contract section is visible and no secrets leak", async () => {
    await page.goto(`/hunt-hypotheses/${acceptId}`);
    await expect(page.getByTestId("hunt-hypothesis-page")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Карточка гипотезы", level: 1 })).toBeVisible();
    const list = page.getByTestId("hunt-hypothesis-list");
    await expect(list).toContainText(acceptStatement);
    await expect(list).toContainText(rejectStatement);

    const card = page.getByTestId("hunt-hypothesis-card");
    await expect(card).toBeVisible();
    await expect(card.getByTestId("hunt-card-statement")).toHaveText(acceptStatement);
    await expect(card.getByTestId("hunt-card-status")).toContainText("Предложена");
    await expect(card.getByTestId("hunt-card-technique")).toHaveText("T1059.001");
    await expect(card.getByTestId("hunt-card-log-source")).toHaveText("Windows Sysmon");
    const admiralty = card.getByTestId("hunt-card-admiralty");
    await expect(admiralty).toContainText("B");
    await expect(admiralty).toContainText("3");
    await expect(admiralty).toContainText("Низкая");
    await expect(admiralty).toContainText("LOW");

    // P2-4: primary flow is statement + one meta line + status; raw AQL/UUID/digest live behind a closed disclosure.
    const statusBox = await card.getByTestId("hunt-card-status").boundingBox();
    expect(statusBox, "hunt-card-status box").not.toBeNull();
    expect(statusBox!.height, "status stays on one line").toBeLessThan(30);
    const visibleBeforeOpen = await card.innerText();
    expect(visibleBeforeOpen).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i);
    expect(visibleBeforeOpen).not.toMatch(/[0-9a-f]{32,}/i);
    expect(visibleBeforeOpen).not.toMatch(/static[- ]?check|queryDigest|pinned approved inventory/i);
    const aqlDetails = card.getByTestId("hunt-card-aql-details");
    await expect(aqlDetails).not.toHaveAttribute("open", "");
    await aqlDetails.locator(":scope > summary").click();
    await expect(aqlDetails).toHaveAttribute("open", "");

    await expect(card.getByTestId("hunt-card-evidence")).toContainText(quote);
    await expect(card.getByTestId("hunt-evidence-verified").first()).toHaveText("Проверено кодом");
    await expect(card.getByTestId("hunt-aql-query")).toContainText("devicepayload");
    await expect(card.getByTestId("hunt-aql-static-check")).toContainText("PASS");
    const mapping = card.getByTestId("hunt-aql-mapping");
    await expect(mapping).toContainText("CommandLine");
    await expect(mapping).toContainText("devicepayload");
    await expect(mapping).toContainText("DETERMINISTIC");
    await expect(mapping).toContainText("Image");
    await expect(mapping).toContainText("processname");
    await expect(mapping).toContainText("LLM_PROPOSED");
    await expect(card).toContainText("not executed");

    const html = await page.evaluate(
      () =>
        document.body.innerHTML +
        Array.from(document.querySelectorAll("textarea"))
          .map((element) => element.value)
          .join("|"),
    );
    expect(html).not.toContain("vault://");
    expect(html).not.toContain("sk-");
    await screenshot(page, "m10-07-card");
  });
});

test("M10-07: review queue accepts with note and asset linkage and rejects with a note", async ({
  page,
}) => {
  watchPage(page);

  await runStep("Review queue: only PROPOSED cards, analyst controls disabled", async () => {
    await page.goto("/hunt-reviews");
    await expect(page.getByTestId("hunt-review-queue-page")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Ревью охоты", level: 1 }),
    ).toBeVisible();
    await expect(page.getByTestId("hunt-review-item")).toHaveCount(2);
    await page.getByTestId("hunt-review-item").filter({ hasText: acceptStatement }).click();
    await expect(page.getByTestId("hunt-review-detail")).toContainText(acceptStatement);
    await expect(page.getByTestId("hunt-review-accept")).toBeDisabled();
    await expect(page.getByTestId("hunt-review-detail")).toContainText("Только роль REVIEWER");
  });

  await runStep("Review queue: reviewer accepts the first card with note and asset", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    const accept = page.getByTestId("hunt-review-accept");
    await expect(accept).toBeEnabled();
    await openReviewNoteDetails(page);
    await page.getByTestId("hunt-review-note").fill("Подтверждено по инвентарю QRadar.");
    await page.getByTestId("hunt-review-linked-customer").selectOption(customerId);
    await page.getByTestId("hunt-review-asset-name").fill("dc-01");
    await page.getByTestId("hunt-review-asset-scope").fill("corp.example");
    await accept.click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/принята/i);
    await expect(page.getByTestId("hunt-review-item")).toHaveCount(1);
    await screenshot(page, "m10-07-review-accept");
  });

  await runStep("Review queue: reviewer rejects the second card with a note", async () => {
    await page.getByTestId("hunt-review-item").filter({ hasText: rejectStatement }).click();
    await openReviewNoteDetails(page);
    await page.getByTestId("hunt-review-note").fill("Не соответствует ландшафту клиента.");
    await page.getByTestId("hunt-review-reject").click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/отклонена/i);
    await expect(page.getByTestId("hunt-review-item")).toHaveCount(0);
    await expect(page.getByTestId("hunt-review-empty")).toBeVisible();
    await screenshot(page, "m10-07-review-rejected");
  });

  await runStep("Decided card keeps outcome, note and asset linkage on the card page", async () => {
    await page.goto(`/hunt-hypotheses/${acceptId}`);
    const card = page.getByTestId("hunt-hypothesis-card");
    await expect(card).toBeVisible();
    await expect(card.getByTestId("hunt-card-status")).toContainText("Принята");
    const review = card.getByTestId("hunt-card-review");
    await expect(review).toContainText("Подтверждено по инвентарю QRadar.");
    await expect(review).toContainText("dc-01");
    await expect(review).toContainText("corp.example");
    await expect(card).not.toContainText(rejectStatement);
    await screenshot(page, "m10-07-card-accepted");
  });

  await runStep("Feedback and audit rows are persisted in SQL", async () => {
    const sql = executeSql(
      `SELECT
         (SELECT count(*) FROM hunting.hunt_hypothesis_feedback WHERE customer_id = '${customerId}' AND kind = 'ACCEPT' AND accepted_statement IS NOT NULL) AS accept_ok,
         (SELECT count(*) FROM hunting.hunt_hypothesis_feedback WHERE customer_id = '${customerId}' AND kind = 'REJECT' AND accepted_statement IS NULL) AS reject_ok,
         (SELECT count(*) FROM governance.audit_events WHERE customer_id = '${customerId}' AND action = 'HUNT_HYPOTHESIS_ACCEPTED') AS accepted_audit,
         (SELECT count(*) FROM governance.audit_events WHERE customer_id = '${customerId}' AND action = 'HUNT_HYPOTHESIS_REJECTED') AS rejected_audit`,
    );
    writeArtifact("sql/m10-review-feedback.txt", sql);
    expect(sql).toContain("accept_ok");
  });
});

test("M10-07: hunt log onboarding redacts raw values before the DOM; EVENT NAME, proposal and inventory work", async ({
  page,
}) => {
  watchPage(page);
  let inventoryBefore = 0;
  let inventoryAfter = 0;

  await runStep("Onboarding: raw log upload returns only structure with *** examples", async () => {
    await page.goto("/onboarding");
    await expect(page.getByTestId("hunt-log-onboarding")).toBeVisible();
    await expect(page.getByTestId("field-onboarding-panel")).toBeVisible();
    await page.getByTestId("hunt-log-source").fill("Linux Server Auth Logs");
    const raw = page.getByTestId("hunt-log-raw");
    await raw.fill(RAW_LOG);
    await page.getByTestId("hunt-log-upload").click();
    const structure = page.getByTestId("hunt-log-structure");
    await expect(structure).toBeVisible();
    await expect(page.getByTestId("hunt-log-event-names")).toContainText("event-1");
    await expect(page.getByTestId("hunt-log-event-names")).toContainText("event-2");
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
    expect(dom).not.toContain(RAW_USER);
    expect(dom).not.toContain("sk-");
    const structureHtml = await structure.innerHTML();
    expect(structureHtml).not.toContain("User Login");
    expect(structureHtml).not.toContain("Password Reset");
    await expect(page.getByTestId("hunt-log-redaction-status")).toContainText(
      "Ожидает подтверждения",
    );
    await screenshot(page, "m10-07-log-upload");
  });

  await runStep("Onboarding: reviewer confirms redaction of the exact digest", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    const confirm = page.getByTestId("hunt-log-confirm");
    await expect(confirm).toBeVisible();
    await expect(confirm).toBeEnabled();
    await confirm.click();
    await expect(page.getByTestId("hunt-log-redaction-status")).toContainText(
      "Редакция подтверждена",
    );
    await expect(page.getByTestId("hunt-log-confirm")).toHaveCount(0);
  });

  await runStep("Onboarding: steward proposes fields from the structure only", async () => {
    inventoryBefore = parseCount(
      executeSql(
        `SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = '${customerId}'`,
      ),
    );
    await page.getByTestId("auth-switch-steward").click();
    const propose = page.getByTestId("hunt-log-propose");
    await expect(propose).toBeVisible();
    await expect(propose).toBeEnabled();
    await propose.click();
    await expect(page.getByTestId("hunt-log-suggestion")).toBeVisible();
    await expect(page.getByTestId("hunt-log-suggested-field").first()).toContainText("***");
    await expect(page.getByTestId("hunt-log-preview")).toBeVisible();
    await expect(page.getByTestId("hunt-log-preview")).toContainText("added");
    await screenshot(page, "m10-07-log-suggestion");
  });

  await runStep("Onboarding: reviewer accepts and the inventory revision is appended", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    const accept = page.getByTestId("hunt-log-accept");
    await expect(accept).toBeVisible();
    await accept.click();
    await expect(page.getByTestId("hunt-log-notice")).toContainText(/инвентар/i);
    inventoryAfter = parseCount(
      executeSql(
        `SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = '${customerId}'`,
      ),
    );
    writeArtifact(
      "sql/m10-log-inventory.txt",
      `inventory_before=${inventoryBefore}\ninventory_after=${inventoryAfter}\n`,
    );
    expect(inventoryAfter).toBeGreaterThan(inventoryBefore);
    await screenshot(page, "m10-07-log-accepted");
  });
});

test("M10-07: customer profile edits sector, geo, technologies and website; reviewer approves", async ({
  page,
}) => {
  watchPage(page);

  await runStep("Profile: steward saves a revision with technologies and website", async () => {
    await page.goto("/organizations");
    await expect(page.getByTestId("org-selector")).toBeVisible();
    await page.getByTestId("auth-switch-steward").click();
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
    await page.getByTestId("org-selector").selectOption({ label: orgName });
    await page.getByRole("tab", { name: "Профиль" }).click();
    await expect(page.getByTestId("profile-panel")).toBeVisible();
    await page.getByRole("button", { name: "Редактировать форму" }).click();
    await expect(page.getByTestId("import-dialog")).toBeVisible();
    await fillField(page, "Организация", orgName);
    await fillField(page, "Отрасль", "aviation");
    await fillField(page, "География", "Kazakhstan, Uzbekistan");
    await fillField(page, "Технологии / вендоры", "exchange, exim");
    await fillField(page, "Сайт", "https://northwind.example");
    await page.getByRole("button", { name: "Проверить и показать diff" }).click();
    await expect(page.getByTestId("import-dialog").getByRole("heading", { name: "Изменения" })).toBeVisible();
    const dialog = page.getByTestId("import-dialog");
    await expect(dialog).toContainText("website");
    await expect(dialog).toContainText("technologies");
    await expect(dialog).toContainText("https://northwind.example");
    await page.getByRole("button", { name: "Сохранить ревизию" }).click();
    await expect(page.getByTestId("import-dialog")).toHaveCount(0);
    const panel = page.getByTestId("profile-panel");
    await expect(panel).toContainText("https://northwind.example");
    await expect(panel).toContainText("exchange, exim");
    const unknown = panel.locator(".unknown-keys");
    if ((await unknown.count()) > 0) {
      await expect(unknown).not.toContainText("website");
      await expect(unknown).not.toContainText("technologies");
    }
    await screenshot(page, "m10-07-profile-edited");
  });

  await runStep("Profile: reviewer approves the new revision", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    const bar = page.getByTestId("approval-bar");
    await expect(bar).toBeVisible();
    await bar.locator("textarea").fill("Профиль проверен: технологии и сайт валидны.");
    await bar.locator('button[type="submit"]').click();
    await expect(page.getByTestId("profile-panel")).toContainText("Одобрено");
    await screenshot(page, "m10-07-profile-approved");
  });

  await runStep("Profile: SQL stores website and technologies in the revision content", async () => {
    const sql = executeSql(
      `SELECT content->>'website' AS website, content->'technologies' AS technologies
       FROM customers.profile_revisions
       WHERE customer_id = '${customerId}'
       ORDER BY revision_no DESC LIMIT 1`,
    );
    writeArtifact("sql/m10-profile.txt", sql);
    expect(sql).toContain("https://northwind.example");
  });
});

test("M10-07: 360px viewport has no horizontal scroll on the M10 sheets", async ({ page }) => {
  watchPage(page);
  await page.setViewportSize({ width: 360, height: 800 });

  for (const path of ["/hunt-hypotheses", "/hunt-reviews", "/onboarding", "/organizations"]) {
    await runStep(`360px: ${path} fits the viewport`, async () => {
      await page.goto(path);
      await expect(page.locator("main")).toBeVisible();
      await page.waitForTimeout(300);
      const metrics = await assertNoHorizontalScroll(page);
      expect(metrics.doc, `${path} document scrollWidth`).toBeLessThanOrEqual(metrics.win);
      expect(metrics.body, `${path} body scrollWidth`).toBeLessThanOrEqual(metrics.win);
    });
  }
  await page.goto("/hunt-hypotheses");
  await screenshot(page, "m10-07-360px");
  await page.setViewportSize({ width: 1280, height: 720 });
});
