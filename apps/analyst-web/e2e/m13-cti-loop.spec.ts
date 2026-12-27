import { randomBytes, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { ensureArtifacts, frontendUrl, identities, repoRoot } from "./support/env";
import {
  executeSql,
  runStep,
  screenshot,
  steps,
  writeJsonArtifact,
} from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

const API = "/api/analyst/v1";
const FRONTEND_ORIGIN = new URL(frontendUrl).origin;
const ORG_NAME = "Northwind Aviation";
const REPORT_TITLE = "Endpoint hardening policy review";
const OUTSIDER_EMAIL = "m13-h08-outsider@example.test";
const FIXTURE_PATH = path.join(
  repoRoot,
  "apps",
  "analyst-web",
  "e2e",
  "fixtures",
  "m13-hunt-report.sql",
);

// Fixed UUID family seeded by e2e/fixtures/m13-hunt-report.sql (reviewer is the
// author of both HUNT_REPORT products; the analyst is the second person).
const HUNT_RUN_VALID = "00000000-0000-4000-8000-000000130701";
const HUNT_RUN_BROKEN = "00000000-0000-4000-8000-000000130702";
const HUNT_PRODUCT_VALID = "00000000-0000-4000-8000-000000130901";
const HUNT_PRODUCT_BROKEN = "00000000-0000-4000-8000-000000130903";
const HUNT_REVISION_VALID = "00000000-0000-4000-8000-000000130902";
const HUNT_REVISION_BROKEN = "00000000-0000-4000-8000-000000130904";
const HUNT_ARTIFACT_1 = "00000000-0000-4000-8000-000000130801";
const HUNT_ARTIFACT_2 = "00000000-0000-4000-8000-000000130802";
const HUNT_ARTIFACT_BROKEN = "00000000-0000-4000-8000-000000130803";
const HUNT_GATE_VALID = "00000000-0000-4000-8000-000000130a01";
const HUNT_OUTSIDER_ORG = "00000000-0000-4000-8000-0000001300f0";
const HUNT_OUTSIDER_USER = "00000000-0000-4000-8000-0000001300f1";
const HUNT_TITLE_VALID = "M13 H-08 HUNT_REPORT valid (H3 ACCEPT)";
const HUNT_TITLE_BROKEN = "M13 H-08 HUNT_REPORT without H3 ACCEPT";
const HUNT_DIGEST_6 = "6".repeat(64);
const HUNT_DIGEST_7 = "7".repeat(64);
const HUNT_DIGEST_8 = "8".repeat(64);

type ArtifactRef = { readonly artifactId: string; readonly digest: string };
const HUNT_STORED_REFS: readonly ArtifactRef[] = [
  { artifactId: HUNT_ARTIFACT_2, digest: HUNT_DIGEST_7 },
  { artifactId: HUNT_ARTIFACT_1, digest: HUNT_DIGEST_6 },
];
const HUNT_BROKEN_REFS: readonly ArtifactRef[] = [
  { artifactId: HUNT_ARTIFACT_BROKEN, digest: HUNT_DIGEST_8 },
];

const runTag = randomUUID().slice(0, 8);
const NOTIFICATION_BODY = `M13 H-08 synthetic notification body ${runTag}: plain prose only, no secrets.`;
const NOTIFICATION_TITLE_V2 = `${REPORT_TITLE} (обновлено ${runTag})`;
// Generated at runtime so no secret-shaped literal is committed.
const SK_PREFIX_TEXT = "sk" + "-";
const CANARY_TOKEN = `${SK_PREFIX_TEXT}canary-${randomBytes(16).toString("hex")}`;
const CANARY_URL = `https://m13-h08-${runTag}.canary.example.test/proof`;
const CANARY_EMAIL = `m13-h08-${runTag}@canary.example.test`;
const SK_PREFIX = new RegExp(`(?:^|[^A-Za-z])${SK_PREFIX_TEXT}[A-Za-z0-9_-]`);
const TRIAGE_NOTE = `Клиент подтвердил полезность уведомления. ${CANARY_TOKEN} ${CANARY_URL} ${CANARY_EMAIL}`;
const STORED_TRIAGE_NOTE = "Клиент подтвердил полезность уведомления. [redacted] [redacted] [redacted]";

type Me = { readonly id: string; readonly email: string };
type Customer = { readonly id: string; readonly name: string };
type SourceRef = {
  readonly entity: string;
  readonly revision_id: string;
  readonly digest: string;
};
type ProductRevision = {
  readonly id: string;
  readonly revision_no: number;
  readonly title: string;
  readonly body: string;
  readonly source_refs: SourceRef[];
  readonly content_digest: string;
  readonly created_at: string;
};
type IntelNotificationOut = {
  readonly id: string;
  readonly customer_id: string;
  readonly match_revision_id: string;
  readonly product_type: "INTEL_NOTIFICATION";
  readonly current_revision: ProductRevision;
};
type ExportOut = {
  readonly id: string;
  readonly product_id: string;
  readonly revision_id: string;
  readonly content_digest: string;
  readonly source_refs: (SourceRef | ArtifactRef)[];
  readonly format: "md" | "json";
  readonly actor_id: string;
  readonly created_at: string;
};
type FeedbackOut = {
  readonly id: string;
  readonly delivery_id: string;
  readonly status: "DRAFT" | "TRIAGED";
  readonly due_at: string;
  readonly occurred_at: string;
  readonly verdict: "USEFUL" | "NOT_USEFUL" | "NEEDS_FOLLOWUP" | null;
  readonly triaged_at: string | null;
  readonly triaged_by: string | null;
};
type DeliveryOut = {
  readonly id: string;
  readonly product_id: string;
  readonly export_id: string;
  readonly revision_id: string;
  readonly actor_id: string;
  readonly channel_code: "HUMAN_RECORDED";
  readonly occurred_at: string;
  readonly note: string | null;
  readonly feedback: FeedbackOut;
};
type DeliverableOut = {
  readonly id: string;
  readonly customer_id: string;
  readonly product_type: "ANALYSIS_BRIEF" | "HUNT_REPORT" | "INTEL_NOTIFICATION";
  readonly hypothesis_id: string | null;
  readonly match_revision_id: string | null;
  readonly harness_run_id: string | null;
  readonly current_revision: {
    readonly id: string;
    readonly revision_no: number;
    readonly title: string;
    readonly body: string;
    readonly source_refs: (SourceRef | ArtifactRef)[];
  };
};
type ErrorBody = {
  readonly code?: string;
  readonly message?: string;
  readonly correlation_id?: string;
};
type Counters = {
  readonly matches: number;
  readonly match_revisions: number;
  readonly outbox_events: number;
  readonly triage_events: number;
};

type PageGuard = {
  readonly consoleErrors: string[];
  readonly pageErrors: string[];
  readonly requestFailures: string[];
  readonly apiErrors: string[];
  readonly externalRequests: string[];
  readonly allowedAuthorForbidden: string[];
};

let analystCtx: APIRequestContext;
let reviewerCtx: APIRequestContext;
let outsiderCtx: APIRequestContext;
let customerId = "";
let analystId = "";
let reviewerId = "";
let notification: IntelNotificationOut | null = null;
let intelExportMd: ExportOut | null = null;
let delivery: DeliveryOut | null = null;

function bodyOf<T>(value: unknown): T {
  return value as T;
}

function errorBody(value: unknown): ErrorBody {
  return bodyOf<ErrorBody>(value ?? {});
}

function sqlText(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

function sqlJson<T>(pairs: string): T {
  const raw = executeSql(`SELECT json_build_object(${pairs})::text AS j`);
  const line = raw
    .split(/\r?\n/)
    .map((entry) => entry.trim())
    .find((entry) => entry.startsWith("{") && entry.endsWith("}"));
  if (!line) {
    throw new Error(`psql returned no JSON row: ${raw.slice(0, 400)}`);
  }
  return JSON.parse(line) as T;
}

function counterSnapshot(): Counters {
  return sqlJson<Counters>(
    "'matches', (SELECT count(*) FROM relevance.matches), " +
      "'match_revisions', (SELECT count(*) FROM relevance.match_revisions), " +
      "'outbox_events', (SELECT count(*) FROM operations.outbox_events), " +
      "'triage_events', (SELECT count(*) FROM governance.audit_events " +
      "WHERE action = 'product.feedback.triaged')",
  );
}

/**
 * Remove every row this spec (or e2e/fixtures/m13-hunt-report.sql) created:
 * the fixture HUNT_REPORT products + harness rows and the runtime
 * INTEL_NOTIFICATION product with its revisions/exports/delivery/feedback,
 * triage and audit trail. Immutable/guard triggers are disabled only inside
 * this one transaction and restored before it ends; baseline data is untouched.
 */
function cleanupSql(runtimeProductId: string | null): string {
  const productIds = [HUNT_PRODUCT_VALID, HUNT_PRODUCT_BROKEN];
  if (runtimeProductId) {
    productIds.push(runtimeProductId);
  }
  const productList = productIds.map(sqlText).join(", ");
  const runList = [HUNT_RUN_VALID, HUNT_RUN_BROKEN].map(sqlText).join(", ");
  return `
BEGIN;
ALTER TABLE governance.audit_events DISABLE TRIGGER USER;
ALTER TABLE harness.gate_results DISABLE TRIGGER USER;
ALTER TABLE harness.artifacts DISABLE TRIGGER USER;
ALTER TABLE harness.runs DISABLE TRIGGER USER;
ALTER TABLE harness.run_events DISABLE TRIGGER USER;
ALTER TABLE products.feedback_triage DISABLE TRIGGER USER;
ALTER TABLE products.feedback_tasks DISABLE TRIGGER USER;
ALTER TABLE products.deliveries DISABLE TRIGGER USER;
ALTER TABLE products.export_artifacts DISABLE TRIGGER USER;
ALTER TABLE products.product_revisions DISABLE TRIGGER USER;

DELETE FROM governance.audit_events WHERE object_id IN (${productList});
DELETE FROM products.feedback_triage
WHERE feedback_id IN (
  SELECT f.id FROM products.feedback_tasks f
  JOIN products.deliveries d ON d.id = f.delivery_id
  WHERE d.product_id IN (${productList})
);
DELETE FROM products.feedback_tasks
WHERE delivery_id IN (
  SELECT id FROM products.deliveries WHERE product_id IN (${productList})
);
DELETE FROM products.deliveries WHERE product_id IN (${productList});
DELETE FROM products.export_artifacts WHERE product_id IN (${productList});
UPDATE products.products SET current_revision_id = NULL
WHERE id IN (${productList});
DELETE FROM products.product_revisions WHERE product_id IN (${productList});
DELETE FROM products.products WHERE id IN (${productList});
DELETE FROM harness.gate_results WHERE run_id IN (${runList});
DELETE FROM harness.run_events WHERE run_id IN (${runList});
DELETE FROM harness.artifacts WHERE run_id IN (${runList});
DELETE FROM harness.runs WHERE id IN (${runList});
DELETE FROM identity.customer_access
WHERE user_id = ${sqlText(HUNT_OUTSIDER_USER)}
   OR customer_id = ${sqlText(HUNT_OUTSIDER_ORG)};
DELETE FROM identity.user_roles WHERE user_id = ${sqlText(HUNT_OUTSIDER_USER)};
DELETE FROM identity.users WHERE id = ${sqlText(HUNT_OUTSIDER_USER)};
DELETE FROM customers.organizations WHERE id = ${sqlText(HUNT_OUTSIDER_ORG)};
SET CONSTRAINTS ALL IMMEDIATE;

ALTER TABLE products.product_revisions ENABLE TRIGGER USER;
ALTER TABLE products.export_artifacts ENABLE TRIGGER USER;
ALTER TABLE products.deliveries ENABLE TRIGGER USER;
ALTER TABLE products.feedback_tasks ENABLE TRIGGER USER;
ALTER TABLE products.feedback_triage ENABLE TRIGGER USER;
ALTER TABLE harness.run_events ENABLE TRIGGER USER;
ALTER TABLE harness.runs ENABLE TRIGGER USER;
ALTER TABLE harness.artifacts ENABLE TRIGGER USER;
ALTER TABLE harness.gate_results ENABLE TRIGGER USER;
ALTER TABLE governance.audit_events ENABLE TRIGGER USER;
COMMIT;
`;
}

function attachGuard(page: Page): PageGuard {
  const guard: PageGuard = {
    consoleErrors: [],
    pageErrors: [],
    requestFailures: [],
    apiErrors: [],
    externalRequests: [],
    allowedAuthorForbidden: [],
  };
  const isExpectedAuthorForbidden = (method: string, pathname: string, status: number): boolean =>
    method === "POST" &&
    status === 403 &&
    /^\/api\/analyst\/v1\/products\/[0-9a-f-]{36}\/exports$/.test(pathname);
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const location = message.location().url;
    const pathname = pathnameOf(location);
    if (message.text().includes("403") && isExpectedAuthorForbidden("POST", pathname, 403)) {
      guard.allowedAuthorForbidden.push(`console: 403 @ ${pathname}`);
      return;
    }
    guard.consoleErrors.push(`${message.text()} @ ${location}`);
  });
  page.on("pageerror", (error) => {
    guard.pageErrors.push(error.message);
  });
  page.on("request", (request) => {
    let url: URL;
    try {
      url = new URL(request.url());
    } catch {
      return;
    }
    if (url.protocol !== "http:" && url.protocol !== "https:") return;
    if (url.origin !== FRONTEND_ORIGIN) {
      guard.externalRequests.push(request.url());
    }
  });
  page.on("requestfailed", (request) => {
    const pathname = pathnameOf(request.url());
    if (pathname.startsWith("/api/")) {
      guard.requestFailures.push(
        `${request.method()} ${pathname} (${request.failure()?.errorText ?? "unknown"})`,
      );
    }
  });
  page.on("response", (response) => {
    const request = response.request();
    const pathname = pathnameOf(response.url());
    if (!pathname.startsWith("/api/") || response.status() < 400) return;
    if (isExpectedAuthorForbidden(request.method(), pathname, response.status())) {
      guard.allowedAuthorForbidden.push(`response: POST ${pathname} 403`);
      return;
    }
    guard.apiErrors.push(`${request.method()} ${pathname} ${response.status()}`);
  });
  return guard;
}

function pathnameOf(value: string): string {
  try {
    return new URL(value).pathname;
  } catch {
    return "";
  }
}

function expectGuardClean(guard: PageGuard, expectAuthorForbidden: boolean): void {
  expect(guard.pageErrors, guard.pageErrors.join("\n")).toEqual([]);
  expect(guard.consoleErrors, guard.consoleErrors.join("\n")).toEqual([]);
  expect(guard.requestFailures, guard.requestFailures.join("\n")).toEqual([]);
  expect(guard.apiErrors, guard.apiErrors.join("\n")).toEqual([]);
  expect(guard.externalRequests, guard.externalRequests.join("\n")).toEqual([]);
  if (expectAuthorForbidden) {
    expect(
      guard.allowedAuthorForbidden.some((entry) => entry.startsWith("response:")),
      "author export 403 was observed as the expected UI response",
    ).toBe(true);
  } else {
    expect(guard.allowedAuthorForbidden).toEqual([]);
  }
}

async function domSnapshot(page: Page): Promise<string> {
  return page.evaluate(() => {
    const fields = Array.from(document.querySelectorAll("textarea,input")).map(
      (element) => (element as HTMLInputElement).value,
    );
    return `${document.body.innerHTML}\n${document.body.innerText}\n${fields.join("\n")}`;
  });
}

// A secret prefix counts only when it starts a token; class names such as
// `copilot-ask-report` contain the letters but are not secrets.
async function assertDomHygiene(page: Page, label: string): Promise<void> {
  const dom = await domSnapshot(page);
  const forbidden: readonly (readonly [string, string])[] = [
    ["vault-scheme", "vault://"],
    ["canary-token", CANARY_TOKEN],
    ["canary-url", CANARY_URL],
    ["canary-email", CANARY_EMAIL],
    ["traceback", "Traceback (most recent call last)"],
  ];
  for (const [name, token] of forbidden) {
    expect(dom.includes(token), `${label}: forbidden ${name} present in DOM`).toBe(false);
  }
  expect(
    SK_PREFIX.test(dom),
    `${label}: secret-like ${SK_PREFIX_TEXT} prefix present in DOM`,
  ).toBe(false);
}

async function overflowMetrics(page: Page): Promise<{
  scrollWidth: number;
  innerWidth: number;
  clientWidth: number;
}> {
  return page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
}

async function assertNoHorizontalOverflow(page: Page, label: string): Promise<void> {
  const metrics = await overflowMetrics(page);
  expect(
    metrics.scrollWidth,
    `${label} horizontal overflow: ${JSON.stringify(metrics)}`,
  ).toBeLessThanOrEqual(metrics.innerWidth + 1);
}

async function assertBoxInsideViewport(
  locator: Locator,
  width: number,
  label: string,
): Promise<void> {
  const box = await locator.boundingBox();
  expect(box, `${label}: bounding box`).not.toBeNull();
  expect(box!.x, `${label}: left edge`).toBeGreaterThanOrEqual(-0.5);
  expect(box!.x + box!.width, `${label}: right edge`).toBeLessThanOrEqual(width + 0.5);
}

function intelCard(page: Page): Locator {
  return page
    .locator('[data-testid="product-card"][data-product-type="INTEL_NOTIFICATION"]')
    .first();
}

function huntCard(page: Page, title: string): Locator {
  return page
    .locator('[data-testid="product-card"][data-product-type="HUNT_REPORT"]')
    .filter({ hasText: title });
}

function refLine(ref: SourceRef): string {
  const label = ref.entity === "report" ? "Отчёт" : ref.entity === "match" ? "Матч" : ref.entity;
  return `${label} ${ref.revision_id.slice(0, 8)}… · ${ref.digest.slice(0, 12)}…`;
}

function artifactLine(ref: ArtifactRef): string {
  return `Артефакт: ${ref.artifactId} (${ref.digest.slice(0, 12)}…)`;
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystCtx = await apiContext(identities.analyst);
  reviewerCtx = await apiContext(identities.reviewer);
  outsiderCtx = await apiContext(OUTSIDER_EMAIL);

  const analystMe = await apiCall(analystCtx, "m13-me-analyst", "GET", `${API}/me`);
  expect(analystMe.status, JSON.stringify(analystMe.body)).toBe(200);
  const reviewerMe = await apiCall(reviewerCtx, "m13-me-reviewer", "GET", `${API}/me`);
  expect(reviewerMe.status, JSON.stringify(reviewerMe.body)).toBe(200);
  analystId = bodyOf<Me>(analystMe.body).id;
  reviewerId = bodyOf<Me>(reviewerMe.body).id;
  expect(analystId).not.toBe(reviewerId);

  const customers = await apiCall(analystCtx, "m13-customers", "GET", `${API}/customers`);
  expect(customers.status, JSON.stringify(customers.body)).toBe(200);
  const chosen = bodyOf<Customer[]>(customers.body).find((row) => row.name === ORG_NAME);
  expect(chosen, `seeded organization ${ORG_NAME}`).toBeTruthy();
  customerId = chosen!.id;

  executeSql(fs.readFileSync(FIXTURE_PATH, "utf8"));
  const seeded = sqlJson<{
    valid_product: string;
    valid_revision: string;
    broken_product: string;
    gate: string;
  }>(
    `'valid_product', (SELECT id::text FROM products.products WHERE id = ${sqlText(HUNT_PRODUCT_VALID)}), ` +
      `'valid_revision', (SELECT current_revision_id::text FROM products.products WHERE id = ${sqlText(HUNT_PRODUCT_VALID)}), ` +
      `'broken_product', (SELECT id::text FROM products.products WHERE id = ${sqlText(HUNT_PRODUCT_BROKEN)}), ` +
      `'gate', (SELECT id::text FROM harness.gate_results WHERE id = ${sqlText(HUNT_GATE_VALID)} AND gate = 'H3' AND outcome = 'ACCEPT')`,
  );
  expect(seeded).toEqual({
    valid_product: HUNT_PRODUCT_VALID,
    valid_revision: HUNT_REVISION_VALID,
    broken_product: HUNT_PRODUCT_BROKEN,
    gate: HUNT_GATE_VALID,
  });
});

test.afterAll(async () => {
  try {
    executeSql(cleanupSql(notification?.id ?? null));
    const cleanup = sqlJson<Record<string, unknown>>(
      `'fixture_products', (SELECT count(*) FROM products.products WHERE id IN (${sqlText(HUNT_PRODUCT_VALID)}, ${sqlText(HUNT_PRODUCT_BROKEN)})), ` +
        `'fixture_runs', (SELECT count(*) FROM harness.runs WHERE id IN (${sqlText(HUNT_RUN_VALID)}, ${sqlText(HUNT_RUN_BROKEN)})), ` +
        `'outsider_users', (SELECT count(*) FROM identity.users WHERE id = ${sqlText(HUNT_OUTSIDER_USER)}), ` +
        `'total_products', (SELECT count(*) FROM products.products), ` +
        `'total_runs', (SELECT count(*) FROM harness.runs)`,
    );
    writeJsonArtifact("m13-h08/summary.json", {
      run_tag: runTag,
      steps,
      cleanup,
      artifacts: [
        "screenshots/m13-h08-intel-notification-form.png",
        "screenshots/m13-h08-intel-notification-created.png",
        "screenshots/m13-h08-reports-author-forbidden.png",
        "screenshots/m13-h08-reports-triaged.png",
        "screenshots/m13-h08-reports-360.png",
        "screenshots/m13-h08-intelligence-form-360.png",
        "m13-h08/hygiene.json",
      ],
    });
  } finally {
    await analystCtx?.dispose();
    await reviewerCtx?.dispose();
    await outsiderCtx?.dispose();
    await stopAll();
  }
});

test("M13 H-08: D-02 intel notification, two-person export, human delivery and feedback triage", async ({
  page,
}) => {
  test.setTimeout(240_000);
  const guard = attachGuard(page);
  let countersBefore: Counters | null = null;

  await runStep("D-02: analyst creates an intel notification from the overview drawer", async () => {
    await page.goto("/intelligence");
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
    await page.getByTestId("org-selector").selectOption({ label: ORG_NAME });
    const card = page
      .getByTestId("intel-list")
      .getByTestId("intel-card")
      .filter({ hasText: REPORT_TITLE });
    await expect(card).toBeVisible();
    await card.click();
    const drawer = page.getByTestId("detail-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer.getByTestId("tab-overview")).toHaveAttribute("aria-selected", "true");
    await drawer.getByTestId("tab-overview").click();
    await expect(drawer.getByRole("heading", { name: REPORT_TITLE })).toBeVisible();
    await expect(drawer.getByTestId("intel-notification-open")).toBeVisible();
    await drawer.getByTestId("intel-notification-open").click();
    const form = drawer.getByTestId("intel-notification-form");
    await expect(form).toBeVisible();
    await expect(form.getByTestId("intel-notification-outcome")).toHaveText("Итог матча: MATCH");
    await expect(form.getByTestId("intel-notification-title")).toHaveValue(REPORT_TITLE);
    await expect(form.getByTestId("intel-notification-body")).toHaveValue("");
    await expect(form.getByTestId("intel-notification-create")).toBeDisabled();
    await form.getByTestId("intel-notification-body").fill(NOTIFICATION_BODY);
    await expect(form.getByTestId("intel-notification-create")).toBeEnabled();
    await screenshot(page, "m13-h08-intel-notification-form");

    const createdPromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        response.request().method() === "POST" &&
        url.pathname === `/api/analyst/v1/customers/${customerId}/intel-notifications`
      );
    });
    await form.getByTestId("intel-notification-create").click();
    const createdResponse = await createdPromise;
    expect(createdResponse.status()).toBe(200);
    const created = bodyOf<IntelNotificationOut>(await createdResponse.json());
    notification = created;
    expect(created.product_type).toBe("INTEL_NOTIFICATION");
    expect(created.customer_id).toBe(customerId);
    expect(created.current_revision.revision_no).toBe(1);
    expect(created.current_revision.title).toBe(REPORT_TITLE);
    expect(created.current_revision.body).toBe(NOTIFICATION_BODY);
    expect(created.current_revision.source_refs.map((ref) => ref.entity)).toEqual([
      "report",
      "match",
    ]);
    expect(created.current_revision.source_refs[0]!.revision_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(created.current_revision.source_refs[1]!.revision_id).toBe(created.match_revision_id);

    const result = form.getByTestId("intel-notification-result");
    await expect(result).toBeVisible();
    await expect(result).toContainText(
      `Черновик уведомления создан/обновлён, ревизия ${created.current_revision.revision_no}`,
    );
    await expect(result.getByTestId("intel-notification-open-reports")).toHaveAttribute(
      "href",
      "/reports",
    );
    await screenshot(page, "m13-h08-intel-notification-created");
    await result.getByTestId("intel-notification-open-reports").click();
    await expect(page).toHaveURL(/\/reports$/);
  });

  await runStep("D-02: /reports card, copy and author 403 are the expected state", async () => {
    expect(notification, "notification created in the previous step").not.toBeNull();
    const created = notification!;
    const refs = created.current_revision.source_refs;
    await expect(page.getByTestId("product-list")).toBeVisible();
    const card = intelCard(page);
    await expect(card).toBeVisible();
    await expect(card).toContainText(REPORT_TITLE);
    await expect(card.getByTestId("deliverable-type-badge")).toHaveText("Из разведданных");
    await expect(card.getByTestId("deliverable-sources-summary")).toContainText(
      "Источники: отчёт · матч",
    );
    const refsList = card.getByTestId("deliverable-refs");
    await expect(card.getByTestId("deliverable-refs-details")).not.toHaveAttribute("open", "");
    const visibleReportText = await card.innerText();
    expect(visibleReportText).not.toContain(refs[0]!.digest);
    expect(visibleReportText).not.toContain(refs[0]!.revision_id);
    await card.getByTestId("deliverable-refs-details").locator(":scope > summary").click();
    await expect(refsList.locator("li")).toHaveCount(2);
    await expect(refsList.locator("li").nth(0)).toContainText("Отчёт");
    await expect(refsList.locator("li").nth(1)).toContainText("Матч");
    expect(await refsList.locator("li").nth(0).innerText()).toContain(refLine(refs[0]!));
    expect(await refsList.locator("li").nth(1).innerText()).toContain(refLine(refs[1]!));

    await expect(
      page.getByRole("heading", { name: "Отчёты и уведомления", level: 1 }),
    ).toBeVisible();
    const reportsText = await page.locator("main").innerText();
    expect(reportsText).toContain("экспорт, запись доставки человеком и триаж фидбэка");
    expect(reportsText).not.toContain("из утверждённых гипотез");
    expect(reportsText).not.toContain("Отправка и доставка в M1 отсутствуют");
    await expect(page.getByTestId("product-list")).not.toContainText("Отправить");

    const authorAttempt = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        response.request().method() === "POST" &&
        url.pathname === `/api/analyst/v1/products/${created.id}/exports`
      );
    });
    await card.getByTestId("export-create").click();
    const authorResponse = await authorAttempt;
    expect(authorResponse.status()).toBe(403);
    const exportError = card.getByTestId("export-error");
    await expect(exportError).toBeVisible();
    await expect(exportError).toContainText("FORBIDDEN");
    await expect(exportError).toContainText("второму человеку");
    await expect(card.getByTestId("export-status")).toHaveCount(0);
    await screenshot(page, "m13-h08-reports-author-forbidden");

    const authorApi = await apiCall(
      analystCtx,
      "m13-intel-author-export-forbidden",
      "POST",
      `${API}/products/${created.id}/exports`,
      {
        revision_id: created.current_revision.id,
        expected_revision_id: created.current_revision.id,
        format: "md",
      },
    );
    expect(authorApi.status, JSON.stringify(authorApi.body)).toBe(403);
    expect(errorBody(authorApi.body).code).toBe("FORBIDDEN");

    const products = await apiCall(analystCtx, "m13-products-old-list", "GET", `${API}/products`);
    expect(products.status, JSON.stringify(products.body)).toBe(200);
    const rows = bodyOf<{ id: string }[]>(products.body);
    expect(rows.some((row) => row.id === created.id)).toBe(false);
    const productDetail = await apiCall(
      analystCtx,
      "m13-products-old-detail-not-found",
      "GET",
      `${API}/products/${created.id}`,
    );
    expect(productDetail.status).toBe(404);

    const sqlCounts = sqlJson<{ artifacts: number; audits: number; revisions: number }>(
      `'artifacts', (SELECT count(*) FROM products.export_artifacts WHERE product_id = ${sqlText(created.id)}), ` +
        `'audits', (SELECT count(*) FROM governance.audit_events WHERE object_id = ${sqlText(created.id)} AND action = 'product.export.created'), ` +
        `'revisions', (SELECT count(*) FROM products.product_revisions WHERE product_id = ${sqlText(created.id)})`,
    );
    expect(sqlCounts).toEqual({ artifacts: 0, audits: 0, revisions: 1 });
  });

  await runStep("Second person exports md and json, downloads both and is idempotent", async () => {
    expect(notification).not.toBeNull();
    const created = notification!;
    const revId = created.current_revision.id;
    const exportBody = (format: "md" | "json"): Record<string, unknown> => ({
      revision_id: revId,
      expected_revision_id: revId,
      format,
    });

    const md = await apiCall(
      reviewerCtx,
      "m13-intel-reviewer-export-md",
      "POST",
      `${API}/products/${created.id}/exports`,
      exportBody("md"),
    );
    expect(md.status, JSON.stringify(md.body)).toBe(200);
    const mdOut = bodyOf<ExportOut>(md.body);
    intelExportMd = mdOut;
    expect(mdOut.format).toBe("md");
    expect(mdOut.product_id).toBe(created.id);
    expect(mdOut.revision_id).toBe(revId);
    expect(mdOut.actor_id).toBe(reviewerId);
    expect(mdOut.source_refs).toEqual(created.current_revision.source_refs);

    const json = await apiCall(
      reviewerCtx,
      "m13-intel-reviewer-export-json",
      "POST",
      `${API}/products/${created.id}/exports`,
      exportBody("json"),
    );
    expect(json.status, JSON.stringify(json.body)).toBe(200);
    const jsonOut = bodyOf<ExportOut>(json.body);
    expect(jsonOut.format).toBe("json");
    expect(jsonOut.id).not.toBe(mdOut.id);
    expect(jsonOut.source_refs).toEqual(created.current_revision.source_refs);

    const mdDownload = await apiCall(
      reviewerCtx,
      "m13-intel-download-md",
      "GET",
      `${API}/products/${created.id}/export?export_id=${mdOut.id}`,
    );
    expect(mdDownload.status, JSON.stringify(mdDownload.body)).toBe(200);
    expect(typeof mdDownload.body).toBe("string");
    const mdText = bodyOf<string>(mdDownload.body);
    const reportRef = created.current_revision.source_refs[0]!;
    const matchRef = created.current_revision.source_refs[1]!;
    expect(mdText).toContain(`# ${REPORT_TITLE}`);
    expect(mdText).toContain(NOTIFICATION_BODY);
    expect(mdText).toContain(`- report: ${reportRef.revision_id} (${reportRef.digest})`);
    expect(mdText).toContain(`- match: ${matchRef.revision_id} (${matchRef.digest})`);
    expect(mdText.indexOf("- report:")).toBeLessThan(mdText.indexOf("- match:"));

    const jsonDownload = await apiCall(
      reviewerCtx,
      "m13-intel-download-json",
      "GET",
      `${API}/products/${created.id}/export?export_id=${jsonOut.id}`,
    );
    expect(jsonDownload.status, JSON.stringify(jsonDownload.body)).toBe(200);
    const payload = bodyOf<{
      schema: string;
      format: string;
      title: string;
      body: string;
      source_refs: SourceRef[];
    }>(jsonDownload.body);
    expect(payload.schema).toBe("product-export/v1");
    expect(payload.format).toBe("json");
    expect(payload.title).toBe(REPORT_TITLE);
    expect(payload.body).toBe(NOTIFICATION_BODY);
    expect(payload.source_refs).toEqual(created.current_revision.source_refs);

    const mdAgain = await apiCall(
      reviewerCtx,
      "m13-intel-reviewer-export-md-repeat",
      "POST",
      `${API}/products/${created.id}/exports`,
      exportBody("md"),
    );
    expect(mdAgain.status, JSON.stringify(mdAgain.body)).toBe(200);
    expect(bodyOf<ExportOut>(mdAgain.body).id).toBe(mdOut.id);

    const sqlCounts = sqlJson<{ artifacts: number; audits: number; audit_payloads: unknown[] }>(
      `'artifacts', (SELECT count(*) FROM products.export_artifacts WHERE product_id = ${sqlText(created.id)}), ` +
        `'audits', (SELECT count(*) FROM governance.audit_events WHERE object_id = ${sqlText(created.id)} AND action = 'product.export.created'), ` +
        `'audit_payloads', (SELECT coalesce(json_agg(payload ORDER BY occurred_at, id), '[]'::json) FROM governance.audit_events WHERE object_id = ${sqlText(created.id)} AND action = 'product.export.created')`,
    );
    expect(sqlCounts.artifacts).toBe(2);
    expect(sqlCounts.audits).toBe(2);
    expect(sqlCounts.audit_payloads).toHaveLength(2);
  });

  await runStep("Reviewer records a human delivery and its DRAFT feedback task", async () => {
    expect(notification).not.toBeNull();
    expect(intelExportMd).not.toBeNull();
    const created = notification!;
    const exportMd = intelExportMd!;
    const recorded = await apiCall(
      reviewerCtx,
      "m13-intel-delivery-record",
      "POST",
      `${API}/products/${created.id}/deliveries`,
      {
        revision_id: created.current_revision.id,
        export_id: exportMd.id,
        actor_id: reviewerId,
        expected_revision_id: created.current_revision.id,
        note: null,
      },
    );
    expect(recorded.status, JSON.stringify(recorded.body)).toBe(201);
    const recordedDelivery = bodyOf<DeliveryOut>(recorded.body);
    delivery = recordedDelivery;
    expect(recordedDelivery.product_id).toBe(created.id);
    expect(recordedDelivery.export_id).toBe(exportMd.id);
    expect(recordedDelivery.revision_id).toBe(created.current_revision.id);
    expect(recordedDelivery.actor_id).toBe(reviewerId);
    expect(recordedDelivery.channel_code).toBe("HUMAN_RECORDED");
    expect(recordedDelivery.feedback.status).toBe("DRAFT");
    expect(recordedDelivery.feedback.verdict).toBeNull();
    expect(recordedDelivery.feedback.triaged_at).toBeNull();
    expect(recordedDelivery.feedback.triaged_by).toBeNull();

    const history = await apiCall(
      analystCtx,
      "m13-intel-deliveries-draft",
      "GET",
      `${API}/products/${created.id}/deliveries`,
    );
    expect(history.status, JSON.stringify(history.body)).toBe(200);
    const historyRows = bodyOf<DeliveryOut[]>(history.body);
    expect(historyRows).toHaveLength(1);
    expect(historyRows[0]!.id).toBe(recordedDelivery.id);
    expect(historyRows[0]!.feedback.status).toBe("DRAFT");
    countersBefore = counterSnapshot();
    expect(countersBefore.triage_events).toBe(0);
  });

  await runStep("Analyst triages the DRAFT feedback in the Reports UI", async () => {
    expect(notification).not.toBeNull();
    expect(delivery).not.toBeNull();
    const recorded = delivery!;
    await page.goto("/reports");
    const card = intelCard(page);
    await expect(card).toBeVisible();
    await expect(card).toContainText(REPORT_TITLE);
    await card.getByTestId("delivery-load").click();
    const row = card.getByTestId("delivery-row");
    await expect(row).toBeVisible();
    await expect(row).toContainText("DRAFT");
    const triageForm = row.getByTestId("triage-form");
    await expect(triageForm).toBeVisible();
    await expect(row.getByTestId("triage-status")).toHaveCount(0);
    await expect(triageForm.getByTestId("triage-verdict")).toHaveValue("USEFUL");
    await triageForm.getByTestId("triage-verdict").selectOption("USEFUL");
    await triageForm.getByTestId("triage-note").fill(TRIAGE_NOTE);

    const triageResponsePromise = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return (
        response.request().method() === "POST" &&
        url.pathname === `/api/analyst/v1/feedback/${recorded.feedback.id}/triage`
      );
    });
    await triageForm.getByTestId("triage-submit").click();
    const triageResponse = await triageResponsePromise;
    expect(triageResponse.status()).toBe(200);
    const triaged = bodyOf<FeedbackOut>(await triageResponse.json());
    expect(triaged.id).toBe(recorded.feedback.id);
    expect(triaged.delivery_id).toBe(recorded.id);
    expect(triaged.status).toBe("TRIAGED");
    expect(triaged.verdict).toBe("USEFUL");
    expect(triaged.triaged_by).toBe(analystId);
    expect(triaged.triaged_at).not.toBeNull();
    expect(triaged.due_at).toBe(recorded.feedback.due_at);
    expect(triaged.occurred_at).toBe(recorded.feedback.occurred_at);

    await expect(row.getByTestId("triage-status")).toBeVisible();
    await expect(row.getByTestId("triage-status")).toContainText("TRIAGED");
    await expect(row.getByTestId("triage-status")).toContainText("Полезно");
    await expect(row.getByTestId("triage-form")).toHaveCount(0);
    await expect(row.getByTestId("triage-error")).toHaveCount(0);
    await expect(card).not.toContainText(CANARY_TOKEN);
    await expect(card).not.toContainText(CANARY_URL);
    await expect(card).not.toContainText(SK_PREFIX_TEXT);
    await screenshot(page, "m13-h08-reports-triaged");
  });

  await runStep("Repeat triage is 409, SQL state is exact and DOM/audit carry no canary", async () => {
    expect(notification).not.toBeNull();
    expect(delivery).not.toBeNull();
    expect(countersBefore).not.toBeNull();
    const created = notification!;
    const recorded = delivery!;
    const before = countersBefore!;

    const repeat = await apiCall(
      analystCtx,
      "m13-feedback-repeat-triage-conflict",
      "POST",
      `${API}/feedback/${recorded.feedback.id}/triage`,
      { verdict: "NOT_USEFUL", note: "повтор" },
    );
    expect(repeat.status, JSON.stringify(repeat.body)).toBe(409);
    expect(errorBody(repeat.body).message).toBe("FEEDBACK_ALREADY_TRIAGED");

    const after = counterSnapshot();
    expect(after.matches).toBe(before.matches);
    expect(after.match_revisions).toBe(before.match_revisions);
    expect(after.outbox_events).toBe(before.outbox_events);
    expect(after.triage_events).toBe(1);

    type SqlState = {
      triage_rows: number;
      triage_verdict: string | null;
      triage_note: string | null;
      triage_actor: string | null;
      task_status: string | null;
      audit_rows: number;
      audit_exact_payload: boolean | null;
      audit_keys: string[] | null;
      audit_actor: string | null;
      audit_object_type: string | null;
      audit_object_id: string | null;
      audit_revision_id: string | null;
      audit_has_canary: boolean;
      note_has_canary: boolean;
    };
    const state = sqlJson<SqlState>(
      `'triage_rows', (SELECT count(*) FROM products.feedback_triage WHERE feedback_id = ${sqlText(recorded.feedback.id)}), ` +
        `'triage_verdict', (SELECT verdict FROM products.feedback_triage WHERE feedback_id = ${sqlText(recorded.feedback.id)}), ` +
        `'triage_note', (SELECT note FROM products.feedback_triage WHERE feedback_id = ${sqlText(recorded.feedback.id)}), ` +
        `'triage_actor', (SELECT actor_id::text FROM products.feedback_triage WHERE feedback_id = ${sqlText(recorded.feedback.id)}), ` +
        `'task_status', (SELECT status FROM products.feedback_tasks WHERE id = ${sqlText(recorded.feedback.id)}), ` +
        `'audit_rows', (SELECT count(*) FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}), ` +
        `'audit_exact_payload', (SELECT payload = jsonb_build_object('feedback_id', ${sqlText(recorded.feedback.id)}, 'delivery_id', ${sqlText(recorded.id)}, 'verdict', 'USEFUL') FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}), ` +
        `'audit_keys', (SELECT json_agg(k ORDER BY k) FROM (SELECT jsonb_object_keys(payload) AS k FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}) keys), ` +
        `'audit_actor', (SELECT actor_id::text FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}), ` +
        `'audit_object_type', (SELECT object_type FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}), ` +
        `'audit_object_id', (SELECT object_id::text FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}), ` +
        `'audit_revision_id', (SELECT revision_id::text FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}), ` +
        `'audit_has_canary', (SELECT coalesce(bool_or(payload::text LIKE '%' || ${sqlText(CANARY_TOKEN)} || '%' OR payload::text LIKE '%' || ${sqlText(SK_PREFIX_TEXT)} || '%' OR payload::text LIKE '%https://%'), false) FROM governance.audit_events WHERE action = 'product.feedback.triaged' AND payload ->> 'feedback_id' = ${sqlText(recorded.feedback.id)}), ` +
        `'note_has_canary', (SELECT coalesce(bool_or(note LIKE '%' || ${sqlText(CANARY_TOKEN)} || '%' OR note LIKE '%' || ${sqlText(SK_PREFIX_TEXT)} || '%' OR note LIKE '%https://%' OR note LIKE '%@canary%'), false) FROM products.feedback_triage WHERE feedback_id = ${sqlText(recorded.feedback.id)})`,
    );
    expect(state.triage_rows).toBe(1);
    expect(state.triage_verdict).toBe("USEFUL");
    expect(state.triage_actor).toBe(analystId);
    expect(state.triage_note).toBe(STORED_TRIAGE_NOTE);
    expect(state.task_status).toBe("DRAFT");
    expect(state.audit_rows).toBe(1);
    expect(state.audit_exact_payload).toBe(true);
    expect(state.audit_keys).toEqual(["delivery_id", "feedback_id", "verdict"]);
    expect(state.audit_actor).toBe(analystId);
    expect(state.audit_object_type).toBe("product");
    expect(state.audit_object_id).toBe(created.id);
    expect(state.audit_revision_id).toBe(created.current_revision.id);
    expect(state.audit_has_canary).toBe(false);
    expect(state.note_has_canary).toBe(false);

    await assertDomHygiene(page, "/reports after triage");
    const dom = await page.evaluate(
      () => document.body.innerHTML + "|" + document.body.innerText,
    );
    expect(dom).not.toContain(CANARY_TOKEN);
    expect(dom).not.toContain(CANARY_URL);
    expect(SK_PREFIX.test(dom)).toBe(false);
    expect(dom).not.toContain("vault://");
  });

  await runStep("D-02 API idempotency and new revision keep the audit trail exact", async () => {
    expect(notification).not.toBeNull();
    const created = notification!;
    const baseBody = {
      match_revision_id: created.match_revision_id,
      title: REPORT_TITLE,
      body: NOTIFICATION_BODY,
    };
    const repeated = await apiCall(
      analystCtx,
      "m13-intel-notification-idempotent",
      "POST",
      `${API}/customers/${customerId}/intel-notifications`,
      baseBody,
    );
    expect(repeated.status, JSON.stringify(repeated.body)).toBe(200);
    const same = bodyOf<IntelNotificationOut>(repeated.body);
    expect(same.id).toBe(created.id);
    expect(same.current_revision.id).toBe(created.current_revision.id);
    expect(same.current_revision.revision_no).toBe(1);

    const afterRepeat = sqlJson<{ revisions: number; draft_audits: number }>(
      `'revisions', (SELECT count(*) FROM products.product_revisions WHERE product_id = ${sqlText(created.id)}), ` +
        `'draft_audits', (SELECT count(*) FROM governance.audit_events WHERE object_id = ${sqlText(created.id)} AND action = 'product.intel_notification.draft_created')`,
    );
    expect(afterRepeat).toEqual({ revisions: 1, draft_audits: 1 });

    const revised = await apiCall(
      analystCtx,
      "m13-intel-notification-revised",
      "POST",
      `${API}/customers/${customerId}/intel-notifications`,
      { ...baseBody, title: NOTIFICATION_TITLE_V2 },
    );
    expect(revised.status, JSON.stringify(revised.body)).toBe(200);
    const next = bodyOf<IntelNotificationOut>(revised.body);
    expect(next.id).toBe(created.id);
    expect(next.current_revision.revision_no).toBe(2);
    expect(next.current_revision.id).not.toBe(created.current_revision.id);
    expect(next.current_revision.title).toBe(NOTIFICATION_TITLE_V2);
    expect(next.current_revision.source_refs).toEqual(created.current_revision.source_refs);

    const afterRevise = sqlJson<{ revisions: number; draft_audits: number; payload2: unknown }>(
      `'revisions', (SELECT count(*) FROM products.product_revisions WHERE product_id = ${sqlText(created.id)}), ` +
        `'draft_audits', (SELECT count(*) FROM governance.audit_events WHERE object_id = ${sqlText(created.id)} AND action = 'product.intel_notification.draft_created'), ` +
        `'payload2', (SELECT payload FROM governance.audit_events WHERE object_id = ${sqlText(created.id)} AND action = 'product.intel_notification.draft_created' AND payload ->> 'revision_no' = '2')`,
    );
    expect(afterRevise.revisions).toBe(2);
    expect(afterRevise.draft_audits).toBe(2);
    expect(afterRevise.payload2).toEqual({
      match_revision_id: created.match_revision_id,
      revision_no: 2,
      product_type: "INTEL_NOTIFICATION",
    });
  });

  expectGuardClean(guard, true);
  test.info().annotations.push({ type: "artifacts", description: "m13-h08" });
});

test("M13 H-08: HUNT_REPORT H3 ACCEPT export, refusals and 360px/DOM hygiene", async ({
  page,
}) => {
  test.setTimeout(240_000);
  const guard = attachGuard(page);
  let validMdExport: ExportOut | null = null;
  let validJsonExport: ExportOut | null = null;

  await runStep("G-2: /reports shows both HUNT_REPORT cards with badge and artifact refs", async () => {
    await page.goto("/reports");
    await expect(page.getByTestId("product-list")).toBeVisible();
    const huntCards = page.locator('[data-testid="product-card"][data-product-type="HUNT_REPORT"]');
    // Earlier specs in the full Playwright run may leave their own HUNT_REPORT
    // cards in the shared database; ours must both be present among them.
    await expect.poll(async () => huntCards.count()).toBeGreaterThanOrEqual(2);
    const valid = huntCard(page, HUNT_TITLE_VALID);
    const broken = huntCard(page, HUNT_TITLE_BROKEN);
    await expect(valid).toBeVisible();
    await expect(broken).toBeVisible();
    await expect(valid.getByTestId("deliverable-type-badge")).toHaveText("Отчёт ханта");
    await expect(broken.getByTestId("deliverable-type-badge")).toHaveText("Отчёт ханта");
    await expect(valid.getByTestId("deliverable-sources-summary")).toContainText(
      "Источники: артефакт · артефакт",
    );
    expect(await valid.innerText()).not.toContain(HUNT_STORED_REFS[0]!.artifactId);
    await valid.getByTestId("deliverable-refs-details").locator(":scope > summary").click();
    const validRefs = valid.getByTestId("deliverable-refs").locator("li");
    await expect(validRefs).toHaveCount(2);
    expect((await validRefs.nth(0).innerText()).trim()).toBe(artifactLine(HUNT_STORED_REFS[0]!));
    expect((await validRefs.nth(1).innerText()).trim()).toBe(artifactLine(HUNT_STORED_REFS[1]!));
    await broken.getByTestId("deliverable-refs-details").locator(":scope > summary").click();
    const brokenRefs = broken.getByTestId("deliverable-refs").locator("li");
    await expect(brokenRefs).toHaveCount(1);
    expect((await brokenRefs.nth(0).innerText()).trim()).toBe(artifactLine(HUNT_BROKEN_REFS[0]!));
  });

  await runStep("G-2: analyst exports the valid HUNT_REPORT as md and json; stored refs are preserved", async () => {
    const md = await apiCall(
      analystCtx,
      "m13-hunt-export-md",
      "POST",
      `${API}/products/${HUNT_PRODUCT_VALID}/exports`,
      {
        revision_id: HUNT_REVISION_VALID,
        expected_revision_id: HUNT_REVISION_VALID,
        format: "md",
      },
    );
    expect(md.status, JSON.stringify(md.body)).toBe(200);
    const mdOut = bodyOf<ExportOut>(md.body);
    validMdExport = mdOut;
    expect(mdOut.product_id).toBe(HUNT_PRODUCT_VALID);
    expect(mdOut.revision_id).toBe(HUNT_REVISION_VALID);
    expect(mdOut.format).toBe("md");
    expect(mdOut.actor_id).toBe(analystId);
    expect(mdOut.source_refs).toEqual(HUNT_STORED_REFS);

    const mdDownload = await apiCall(
      analystCtx,
      "m13-hunt-download-md",
      "GET",
      `${API}/products/${HUNT_PRODUCT_VALID}/export?export_id=${mdOut.id}`,
    );
    expect(mdDownload.status, JSON.stringify(mdDownload.body)).toBe(200);
    expect(typeof mdDownload.body).toBe("string");
    const mdText = bodyOf<string>(mdDownload.body);
    const firstLine = `- artifact: ${HUNT_ARTIFACT_2} (${HUNT_DIGEST_7})`;
    const secondLine = `- artifact: ${HUNT_ARTIFACT_1} (${HUNT_DIGEST_6})`;
    expect(mdText).toContain(`# ${HUNT_TITLE_VALID}`);
    expect(mdText).toContain(firstLine);
    expect(mdText).toContain(secondLine);
    expect(mdText.indexOf(firstLine)).toBeLessThan(mdText.indexOf(secondLine));

    const json = await apiCall(
      analystCtx,
      "m13-hunt-export-json",
      "POST",
      `${API}/products/${HUNT_PRODUCT_VALID}/exports`,
      {
        revision_id: HUNT_REVISION_VALID,
        expected_revision_id: HUNT_REVISION_VALID,
        format: "json",
      },
    );
    expect(json.status, JSON.stringify(json.body)).toBe(200);
    const jsonOut = bodyOf<ExportOut>(json.body);
    validJsonExport = jsonOut;
    expect(jsonOut.format).toBe("json");
    expect(jsonOut.id).not.toBe(mdOut.id);
    expect(jsonOut.source_refs).toEqual(HUNT_STORED_REFS);

    const jsonDownload = await apiCall(
      analystCtx,
      "m13-hunt-download-json",
      "GET",
      `${API}/products/${HUNT_PRODUCT_VALID}/export?export_id=${jsonOut.id}`,
    );
    expect(jsonDownload.status, JSON.stringify(jsonDownload.body)).toBe(200);
    const payload = bodyOf<{
      schema: string;
      format: string;
      source_refs: ArtifactRef[];
    }>(jsonDownload.body);
    expect(payload.schema).toBe("product-export/v1");
    expect(payload.format).toBe("json");
    expect(payload.source_refs).toEqual(HUNT_STORED_REFS);

    const mdAgain = await apiCall(
      analystCtx,
      "m13-hunt-export-md-repeat",
      "POST",
      `${API}/products/${HUNT_PRODUCT_VALID}/exports`,
      {
        revision_id: HUNT_REVISION_VALID,
        expected_revision_id: HUNT_REVISION_VALID,
        format: "md",
      },
    );
    expect(mdAgain.status, JSON.stringify(mdAgain.body)).toBe(200);
    expect(bodyOf<ExportOut>(mdAgain.body).id).toBe(mdOut.id);

    const sqlCounts = sqlJson<{ artifacts: number; audits: number }>(
      `'artifacts', (SELECT count(*) FROM products.export_artifacts WHERE product_id = ${sqlText(HUNT_PRODUCT_VALID)}), ` +
        `'audits', (SELECT count(*) FROM governance.audit_events WHERE object_id = ${sqlText(HUNT_PRODUCT_VALID)} AND action = 'product.export.created')`,
    );
    expect(sqlCounts).toEqual({ artifacts: 2, audits: 2 });
  });

  await runStep("G-2: broken 409, author 403, foreign tenant 404, zero stray artifacts, /products excludes HUNT", async () => {
    expect(validMdExport).not.toBeNull();
    expect(validJsonExport).not.toBeNull();

    const broken = await apiCall(
      analystCtx,
      "m13-hunt-broken-export-409",
      "POST",
      `${API}/products/${HUNT_PRODUCT_BROKEN}/exports`,
      {
        revision_id: HUNT_REVISION_BROKEN,
        expected_revision_id: HUNT_REVISION_BROKEN,
        format: "md",
      },
    );
    expect(broken.status, JSON.stringify(broken.body)).toBe(409);
    expect(errorBody(broken.body).code).toBe("CONFLICT");
    expect(errorBody(broken.body).message).toBe("PROVENANCE_MISMATCH");
    expect(errorBody(broken.body).correlation_id).toBeTruthy();

    const author = await apiCall(
      reviewerCtx,
      "m13-hunt-author-export-403",
      "POST",
      `${API}/products/${HUNT_PRODUCT_VALID}/exports`,
      {
        revision_id: HUNT_REVISION_VALID,
        expected_revision_id: HUNT_REVISION_VALID,
        format: "md",
      },
    );
    expect(author.status, JSON.stringify(author.body)).toBe(403);
    expect(errorBody(author.body).code).toBe("FORBIDDEN");

    const foreign = await apiCall(
      outsiderCtx,
      "m13-hunt-foreign-tenant-export-404",
      "POST",
      `${API}/products/${HUNT_PRODUCT_VALID}/exports`,
      {
        revision_id: HUNT_REVISION_VALID,
        expected_revision_id: HUNT_REVISION_VALID,
        format: "md",
      },
    );
    expect(foreign.status, JSON.stringify(foreign.body)).toBe(404);
    expect(errorBody(foreign.body).code).toBe("NOT_FOUND");
    const foreignHistory = await apiCall(
      outsiderCtx,
      "m13-hunt-foreign-tenant-exports-404",
      "GET",
      `${API}/products/${HUNT_PRODUCT_VALID}/exports`,
    );
    expect(foreignHistory.status).toBe(404);
    const foreignDeliverables = await apiCall(
      outsiderCtx,
      "m13-foreign-tenant-deliverables",
      "GET",
      `${API}/deliverables`,
    );
    expect(foreignDeliverables.status, JSON.stringify(foreignDeliverables.body)).toBe(200);
    expect(bodyOf<DeliverableOut[]>(foreignDeliverables.body)).toEqual([]);

    const sqlCounts = sqlJson<{
      broken_artifacts: number;
      broken_audits: number;
      valid_artifacts: number;
      valid_audits: number;
    }>(
      `'broken_artifacts', (SELECT count(*) FROM products.export_artifacts WHERE product_id = ${sqlText(HUNT_PRODUCT_BROKEN)}), ` +
        `'broken_audits', (SELECT count(*) FROM governance.audit_events WHERE object_id = ${sqlText(HUNT_PRODUCT_BROKEN)}), ` +
        `'valid_artifacts', (SELECT count(*) FROM products.export_artifacts WHERE product_id = ${sqlText(HUNT_PRODUCT_VALID)}), ` +
        `'valid_audits', (SELECT count(*) FROM governance.audit_events WHERE object_id = ${sqlText(HUNT_PRODUCT_VALID)})`,
    );
    expect(sqlCounts).toEqual({
      broken_artifacts: 0,
      broken_audits: 0,
      valid_artifacts: 2,
      valid_audits: 2,
    });

    const products = await apiCall(analystCtx, "m13-hunt-products-old-list", "GET", `${API}/products`);
    expect(products.status, JSON.stringify(products.body)).toBe(200);
    const productIds = bodyOf<{ id: string }[]>(products.body).map((row) => row.id);
    expect(productIds).not.toContain(HUNT_PRODUCT_VALID);
    expect(productIds).not.toContain(HUNT_PRODUCT_BROKEN);

    const deliverables = await apiCall(
      analystCtx,
      "m13-deliverables-m13-types",
      "GET",
      `${API}/deliverables`,
    );
    expect(deliverables.status, JSON.stringify(deliverables.body)).toBe(200);
    const rows = bodyOf<DeliverableOut[]>(deliverables.body);
    const validRow = rows.find((row) => row.id === HUNT_PRODUCT_VALID);
    expect(validRow, "valid HUNT_REPORT in /deliverables").toBeTruthy();
    expect(validRow!.product_type).toBe("HUNT_REPORT");
    expect(validRow!.hypothesis_id).toBeNull();
    expect(validRow!.match_revision_id).toBeNull();
    expect(validRow!.harness_run_id).toBe(HUNT_RUN_VALID);
    expect(validRow!.current_revision.source_refs).toEqual(HUNT_STORED_REFS);
    const brokenRow = rows.find((row) => row.id === HUNT_PRODUCT_BROKEN);
    expect(brokenRow, "broken HUNT_REPORT in /deliverables").toBeTruthy();
    expect(brokenRow!.current_revision.source_refs).toEqual(HUNT_BROKEN_REFS);
    if (notification) {
      const intelRow = rows.find((row) => row.id === notification!.id);
      expect(intelRow, "INTEL_NOTIFICATION in /deliverables").toBeTruthy();
      expect(intelRow!.product_type).toBe("INTEL_NOTIFICATION");
      expect(intelRow!.hypothesis_id).toBeNull();
      expect(intelRow!.harness_run_id).toBeNull();
      expect(intelRow!.match_revision_id).toBe(notification!.match_revision_id);
      expect(intelRow!.current_revision.source_refs).toEqual(
        notification!.current_revision.source_refs,
      );
    }
  });

  await runStep("Hygiene: 360px /reports and /intelligence form have no overflow and a clean DOM", async () => {
    const width = 360;
    const height = 800;
    const types: string[] = [];
    const badgeForType: Record<string, string> = {
      ANALYSIS_BRIEF: "По гипотезе",
      INTEL_NOTIFICATION: "Из разведданных",
      HUNT_REPORT: "Отчёт ханта",
    };

    await page.setViewportSize({ width, height });
    await page.goto("/reports");
    await expect(page.getByTestId("product-list")).toBeVisible();
    await expect(huntCard(page, HUNT_TITLE_VALID)).toBeVisible();
    await expect(huntCard(page, HUNT_TITLE_BROKEN)).toBeVisible();
    await expect(intelCard(page)).toBeVisible();

    const cards = page.getByTestId("product-card");
    const cardCount = await cards.count();
    expect(cardCount).toBeGreaterThanOrEqual(3);
    for (let index = 0; index < cardCount; index += 1) {
      const card = cards.nth(index);
      const type = await card.getAttribute("data-product-type");
      expect(type, `card ${index} product type`).toBeTruthy();
      types.push(type!);
      await expect(card.getByTestId("deliverable-type-badge")).toHaveText(badgeForType[type!] ?? "");
      await assertBoxInsideViewport(card, width, `product card ${index} (${type}) at 360px`);
    }
    expect(types).toContain("INTEL_NOTIFICATION");
    expect(types).toContain("HUNT_REPORT");

    // The triage-status row (long actor UUID) must not overflow at 360px either.
    const intel = intelCard(page);
    await intel.getByTestId("delivery-load").click();
    await expect(intel.getByTestId("delivery-row")).toBeVisible();
    await expect(intel.getByTestId("triage-status")).toContainText("TRIAGED");
    await assertBoxInsideViewport(intel, width, "INTEL card with triage status at 360px");
    const reportsMetrics = await overflowMetrics(page);
    await assertNoHorizontalOverflow(page, "/reports at 360px");
    await assertDomHygiene(page, "/reports at 360px");
    const reportsText = await page.locator("main").innerText();
    expect(reportsText).not.toContain("из утверждённых гипотез");
    expect(reportsText).not.toContain("Отправка и доставка в M1 отсутствуют");
    await expect(page.getByTestId("product-list")).not.toContainText("Отправить");
    await screenshot(page, "m13-h08-reports-360");

    await page.goto("/intelligence");
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
    await page.getByTestId("org-selector").selectOption({ label: ORG_NAME });
    const intelCardItem = page
      .getByTestId("intel-list")
      .getByTestId("intel-card")
      .filter({ hasText: REPORT_TITLE });
    await expect(intelCardItem).toBeVisible();
    await intelCardItem.click();
    const drawer = page.getByTestId("detail-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer.getByTestId("tab-overview")).toHaveAttribute("aria-selected", "true");
    await drawer.getByTestId("intel-notification-open").click();
    const form = drawer.getByTestId("intel-notification-form");
    await expect(form).toBeVisible();
    await expect(form.getByTestId("intel-notification-outcome")).toHaveText("Итог матча: MATCH");
    await expect(form.getByTestId("intel-notification-title")).toHaveValue(REPORT_TITLE);
    await expect(form.getByTestId("intel-notification-body")).toHaveValue("");
    await assertBoxInsideViewport(form, width, "intel notification form at 360px");
    await assertBoxInsideViewport(
      form.getByTestId("intel-notification-create"),
      width,
      "intel notification create button at 360px",
    );
    const intelligenceMetrics = await overflowMetrics(page);
    await assertNoHorizontalOverflow(page, "/intelligence notification form at 360px");
    await assertDomHygiene(page, "/intelligence notification form at 360px");
    await screenshot(page, "m13-h08-intelligence-form-360");
    await page.setViewportSize({ width: 1280, height: 900 });

    writeJsonArtifact("m13-h08/hygiene.json", {
      run_tag: runTag,
      viewport: { width, height },
      reports: {
        metrics: reportsMetrics,
        card_count: cardCount,
        product_types: types,
        three_types_visible:
          types.includes("ANALYSIS_BRIEF") &&
          types.includes("INTEL_NOTIFICATION") &&
          types.includes("HUNT_REPORT"),
      },
      intelligence: {
        metrics: intelligenceMetrics,
        outcome: "MATCH",
        title_prefill: REPORT_TITLE,
      },
      screenshots: [
        "screenshots/m13-h08-reports-360.png",
        "screenshots/m13-h08-intelligence-form-360.png",
      ],
    });
  });

  expectGuardClean(guard, false);
  test.info().annotations.push({ type: "artifacts", description: "m13-h08" });
});
