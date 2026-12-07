import fs from "node:fs";
import path from "node:path";

import {
  expect,
  test,
  type APIRequestContext,
  type BrowserContext,
  type Page,
} from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { artifactsDir, ensureArtifacts, identities, repoRoot } from "./support/env";
import {
  drainUnexpected,
  finalizeEvidence,
  runStep,
  screenshot,
  unexpectedMessages,
  watchPage,
  writeJsonArtifact,
} from "./support/evidence";
import { restartAll, startAll, stopAll } from "./support/servers";

const ORG_A = "Northwind Aviation";
const ORG_B = "Meridian Fintech";
const R1_TITLE = "Endpoint hardening policy review";
const API = "/api/analyst/v1";
const STEWARD = "steward@cyberjab.local";
const FIXTURE = path.join(repoRoot, "fixtures", "organizations", "with-unknown-keys.yaml");
const UNKNOWN_KEYS = ["future_retention_days", "x-unknown-nested", "x-unknown-vendor-ref"] as const;

type Customer = { id: string; name: string };
type Me = { email: string; roles: string[]; customer_ids: string[] };
type Approval = { decision: string; approver_email: string | null; active: boolean };
type Revision = {
  id: string;
  customer_id: string;
  entity_type: string;
  revision_no: number;
  content_digest: string;
  created_at: string;
  actor_email: string | null;
  approval: Approval | null;
};
type RevisionDetail = Revision & { content: Record<string, unknown> };
type ProfileResponse = {
  customer_id: string;
  current_revision: RevisionDetail | null;
  approved_revision: RevisionDetail | null;
};
type PirResponse = {
  customer_id: string;
  current_revision: RevisionDetail | null;
  approved_revision: RevisionDetail | null;
};
type FieldCatalogEntry = {
  id: string;
  name: string;
  scope: string;
  source: string;
  status_code: string;
  gap_reason: string | null;
  last_validated_at: string | null;
};
type InventoryRevisionDetail = RevisionDetail & { field_catalog: FieldCatalogEntry[] };
type InventoryResponse = {
  customer_id: string;
  current_revision: InventoryRevisionDetail | null;
  approved_revision: InventoryRevisionDetail | null;
};
type DiffEntry = { field: string; op: string; before: string | null; after: string | null };
type ImportPreview = {
  normalized: Record<string, unknown>;
  diff: {
    from_revision_id: string | null;
    to_revision_id: string | null;
    from_digest: string | null;
    to_digest: string;
    entries: DiffEntry[];
    unknown_keys: string[];
  };
  issues: { field: string | null; code: string; message: string }[];
  accepted: boolean;
};
type MatchDetail = {
  match_id: string;
  revision_id: string;
  revision_no: number;
  rule_version: string;
  outcome: string;
  actor: string;
  reassessment_required: boolean;
  override_stale: boolean;
  head_revision_no: number;
  effective_revision_no: number;
  profile_revision_id: string | null;
  pir_revision_id: string | null;
  inventory_revision_id: string | null;
  content_digest: string;
};
type HistoryEntry = {
  kind: string;
  entity_type: string | null;
  revision_no: number | null;
  action: string | null;
  actor_email: string | null;
  approval: Approval | null;
};
type ErrorBody = { code: string; message: string };

function bodyOf<T>(value: unknown): T {
  return value as T;
}

function waitForApi(page: Page, method: string, suffix: string) {
  return page.waitForResponse((response) => {
    const url = new URL(response.url());
    return response.request().method() === method && url.pathname.endsWith(suffix);
  });
}

async function selectOrg(page: Page, name: string): Promise<void> {
  await page.getByTestId("org-selector").selectOption({ label: name });
}

async function switchIdentity(page: Page, key: "analyst" | "reviewer" | "limited"): Promise<void> {
  await page.getByTestId(`auth-switch-${key}`).click();
  const expected = key === "limited" ? 1 : 2;
  await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(expected);
}

/**
 * A fresh tab gives the reviewer an empty query cache, so the approval view is
 * fetched after the steward's commit instead of reusing a pre-commit response.
 */
async function openFreshReviewer(context: BrowserContext): Promise<Page> {
  const reviewerPage = await context.newPage();
  watchPage(reviewerPage);
  await installStewardIdentity(reviewerPage);
  await reviewerPage.goto("/organizations");
  await reviewerPage.getByTestId("auth-switch-reviewer").click();
  await expect(reviewerPage.getByTestId("org-selector").locator("option")).toHaveCount(2);
  await selectOrg(reviewerPage, ORG_A);
  await expect(
    reviewerPage.getByRole("heading", { name: "Организации", level: 1 }),
  ).toBeVisible();
  return reviewerPage;
}

/**
 * The DEV identity switcher predates M2 and has no CUSTOMER_STEWARD key.
 * This adapter maps only the browser's analyst identity to the seeded steward;
 * every request still passes the real API role checks, and API contexts below
 * use the real identities directly.
 */
async function installStewardIdentity(page: Page): Promise<void> {
  await page.route("**/api/analyst/v1/**", async (route) => {
    const headers = await route.request().allHeaders();
    if (headers["x-dev-user"] === identities.analyst) {
      await route.continue({ headers: { ...headers, "x-dev-user": STEWARD } });
      return;
    }
    await route.continue();
  });
}

function fixtureDocument(marker: string): string {
  return fs
    .readFileSync(FIXTURE, "utf8")
    .replace(/^ {2}company:.*$/m, `  company: ${ORG_A}`)
    .replace(/^ {2}updated:.*$/m, `  updated: "${marker}"`);
}

async function openOrganization(page: Page, name: string): Promise<void> {
  await page.goto("/organizations");
  await expect(page.getByRole("heading", { name: "Организации", level: 1 })).toBeVisible();
  await selectOrg(page, name);
}

test.describe.configure({ mode: "serial" });

let analystApi: APIRequestContext;
let reviewerApi: APIRequestContext;
let stewardApi: APIRequestContext;
let limitedApi: APIRequestContext;
let orgAId = "";
let orgBId = "";
let r1ReportId = "";
let baselineProfileRevisionId = "";
let importedProfile: Revision | null = null;
let pirRevision: Revision | null = null;
let inventoryRevision: Revision | null = null;
let reassessedMatch: MatchDetail | null = null;
let overriddenMatch: MatchDetail | null = null;

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystApi = await apiContext(identities.analyst);
  reviewerApi = await apiContext(identities.reviewer);
  stewardApi = await apiContext(STEWARD);
  limitedApi = await apiContext(identities.limited);
});

test.afterAll(async () => {
  try {
    for (const context of [analystApi, reviewerApi, stewardApi, limitedApi]) {
      if (context) {
        await context.dispose();
      }
    }
    const { path: summaryPath, summary } = finalizeEvidence();
    if (summary.verdict !== "PASS") {
      throw new Error(
        `Evidence gate FAIL: ${summary.gate_failures.join("; ")} (${summaryPath})`,
      );
    }
  } finally {
    await stopAll();
  }
});

test("M2-07 customer knowledge runtime release gate", async ({ page }) => {
  test.setTimeout(300_000);
  watchPage(page);
  await installStewardIdentity(page);

  await runStep("step 1: clean start, roles and scope, baseline profile is proposed", async () => {
    const health = await apiCall(analystApi, "m2-health", "GET", "/health");
    expect(health.status).toBe(200);
    expect(bodyOf<{ status: string }>(health.body).status).toBe("ok");
    const ready = await apiCall(analystApi, "m2-ready", "GET", "/ready");
    expect(ready.status).toBe(200);

    const stewardMe = await apiCall(stewardApi, "m2-me-steward", "GET", `${API}/me`);
    expect(stewardMe.status).toBe(200);
    expect(bodyOf<Me>(stewardMe.body).roles).toEqual(["CUSTOMER_STEWARD"]);

    const customers = await apiCall(analystApi, "m2-customers", "GET", `${API}/customers`);
    expect(customers.status).toBe(200);
    const rows = bodyOf<Customer[]>(customers.body);
    orgAId = rows.find((row) => row.name === ORG_A)?.id ?? "";
    orgBId = rows.find((row) => row.name === ORG_B)?.id ?? "";
    expect(orgAId).not.toBe("");
    expect(orgBId).not.toBe("");

    const feed = await apiCall(
      analystApi,
      "m2-feed-a",
      "GET",
      `${API}/intelligence?customer_id=${orgAId}`,
    );
    expect(feed.status).toBe(200);
    const feedRows = bodyOf<{ report_id: string; title: string; outcome: string }[]>(feed.body);
    const r1 = feedRows.find((row) => row.title === R1_TITLE);
    expect(r1).toBeDefined();
    r1ReportId = r1?.report_id ?? "";
    expect(r1ReportId).not.toBe("");

    const profile = await apiCall(
      analystApi,
      "m2-profile-baseline",
      "GET",
      `${API}/customers/${orgAId}/profile`,
    );
    expect(profile.status).toBe(200);
    const profileBody = bodyOf<ProfileResponse>(profile.body);
    expect(profileBody.current_revision).not.toBeNull();
    expect(profileBody.approved_revision).toBeNull();
    baselineProfileRevisionId = profileBody.current_revision?.id ?? "";
    expect(baselineProfileRevisionId).not.toBe("");

    const pir = await apiCall(
      analystApi,
      "m2-pir-baseline",
      "GET",
      `${API}/customers/${orgAId}/pir`,
    );
    expect(pir.status).toBe(200);
    expect(bodyOf<PirResponse>(pir.body).current_revision).toBeNull();

    const inventory = await apiCall(
      analystApi,
      "m2-inventory-baseline",
      "GET",
      `${API}/customers/${orgAId}/inventory`,
    );
    expect(inventory.status).toBe(200);
    expect(bodyOf<InventoryResponse>(inventory.body).current_revision).toBeNull();
  });

  await runStep("step 2: YAML preview shows the diff and preserves unknown keys without a write", async () => {
    const marker = `2026-12-06T${Date.now()}Z`;
    await openOrganization(page, ORG_A);
    await page.locator("#org-tab-profile").click();
    await expect(page.getByTestId("profile-panel")).toBeVisible();
    await page.getByRole("button", { name: "Импорт YAML" }).click();
    await expect(page.getByTestId("import-dialog")).toBeVisible();
    await page.getByTestId("import-dialog").locator("textarea").fill(fixtureDocument(marker));

    const previewResponsePromise = waitForApi(page, "POST", "/profile-imports:preview");
    await page.getByRole("button", { name: "Проверить и показать diff" }).click();
    const previewResponse = await previewResponsePromise;
    expect(previewResponse.status()).toBe(200);
    const preview = bodyOf<ImportPreview>(await previewResponse.json());
    expect(preview.accepted).toBe(true);
    expect(preview.issues).toEqual([]);
    expect(preview.normalized["company"]).toBe(ORG_A);
    expect(preview.diff.entries).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ field: "updated", op: "changed" }),
      ]),
    );
    for (const key of UNKNOWN_KEYS) {
      expect(preview.diff.unknown_keys).toContain(key);
    }

    const review = page.getByTestId("import-dialog");
    await expect(review).toContainText("updated");
    for (const key of UNKNOWN_KEYS) {
      await expect(review).toContainText(key);
    }
    await expect(review).toContainText("изменено");

    const current = await apiCall(
      analystApi,
      "m2-profile-after-preview",
      "GET",
      `${API}/customers/${orgAId}/profile`,
    );
    expect(bodyOf<ProfileResponse>(current.body).current_revision?.id).toBe(
      baselineProfileRevisionId,
    );
    await screenshot(page, "01-import-preview-diff");
  });

  await runStep("step 3: steward commits the import as an immutable revision", async () => {
    const commitPromise = waitForApi(page, "POST", "/profile-imports");
    await page.getByRole("button", { name: "Подтвердить импорт" }).click();
    const commitResponse = await commitPromise;
    expect(commitResponse.status()).toBe(200);
    importedProfile = bodyOf<Revision>(await commitResponse.json());
    expect(importedProfile.revision_no).toBeGreaterThan(1);
    expect(importedProfile.actor_email).toBe(STEWARD);
    expect(importedProfile.approval).toBeNull();
    await expect(page.getByTestId("import-dialog")).toHaveCount(0);
    await expect(page.getByTestId("profile-panel")).toContainText(
      `Текущая ревизия №${importedProfile.revision_no}`,
    );
    for (const key of UNKNOWN_KEYS) {
      await expect(page.getByTestId("profile-panel")).toContainText(key);
    }
    await screenshot(page, "02-profile-committed-unknown-keys");
  });

  await runStep("step 4: reviewer approves the exact imported profile revision", async () => {
    const reviewerPage = await openFreshReviewer(page.context());
    try {
      await reviewerPage.locator("#org-tab-profile").click();
      const bar = reviewerPage.getByTestId("approval-bar");
      await expect(bar).toBeVisible();
      await bar
        .locator("textarea")
        .fill("M2-07 runtime: profile revision scoped and diff verified.");
      const approvePromise = waitForApi(reviewerPage, "POST", "/revisions/profile:approve");
      await bar.getByRole("button", { name: "Одобрить ревизию" }).click();
      const approveResponse = await approvePromise;
      expect(approveResponse.status()).toBe(200);
      const approved = bodyOf<Revision>(await approveResponse.json());
      expect(approved.id).toBe(importedProfile?.id);
      expect(approved.approval?.active).toBe(true);
      expect(approved.approval?.approver_email).toBe(identities.reviewer);
      await expect(reviewerPage.getByTestId("profile-panel")).toContainText("Одобрено");
      await screenshot(reviewerPage, "03-profile-approved");
    } finally {
      await reviewerPage.close();
    }
  });

  await runStep("step 5: steward commits PIR and inventory revisions", async () => {
    await switchIdentity(page, "analyst");
    await selectOrg(page, ORG_A);

    await page.locator("#org-tab-pir").click();
    await expect(page.getByTestId("pir-panel")).toBeVisible();
    await page.getByRole("button", { name: "Создать PIR" }).click();
    await page.getByLabel("Ключ требования 1").fill("M2-07-PIR");
    await page.getByLabel("Вопрос требования 1").fill(
      `Which endpoint telemetry covers the reviewed policy? ${Date.now()}`,
    );
    await page.getByLabel("Приоритет требования 1").selectOption("P1");
    await page.getByLabel("Статус требования 1").selectOption("OPEN");
    const pirPromise = waitForApi(page, "POST", "/pir");
    await page.getByRole("button", { name: "Сохранить PIR" }).click();
    const pirResponse = await pirPromise;
    expect(pirResponse.status()).toBe(200);
    pirRevision = bodyOf<Revision>(await pirResponse.json());
    expect(pirRevision.revision_no).toBe(1);
    expect(pirRevision.actor_email).toBe(STEWARD);

    await page.locator("#org-tab-sources").click();
    await expect(page.getByTestId("inventory-panel")).toBeVisible();
    await page.getByRole("button", { name: "Создать инвентарь" }).click();
    await page.getByRole("button", { name: "Добавить: SIEM" }).click();
    await page.getByLabel("SIEM 1: имя").fill("m2-07-siem");
    await page.getByLabel("SIEM 1: scope").fill("perimeter");
    await page.getByLabel("SIEM 1: источник").fill("synthetic");
    await page.getByLabel("SIEM 1: provenance").selectOption("source_sampled");
    await page.getByRole("button", { name: "Добавить: Источники логов" }).click();
    await page.getByLabel("Источники логов 1: имя").fill("m2-07-edr");
    await page.getByLabel("Источники логов 1: scope").fill("endpoints");
    await page.getByLabel("Источники логов 1: источник").fill("synthetic");
    await page.getByLabel("Источники логов 1: provenance").selectOption("declared");
    await page.getByRole("button", { name: "Добавить поле" }).click();
    await page.getByLabel("Поле 1: имя").fill("process.command_line");
    await page.getByLabel("Поле 1: scope").fill("endpoints");
    await page.getByLabel("Поле 1: источник").fill("synthetic");
    await page.getByLabel("Поле 1: provenance").selectOption("verified");
    await page.getByLabel("Поле 1: валидация").fill("2026-12-06T10:00:00+00:00");
    const inventoryPromise = waitForApi(page, "POST", "/inventory");
    await page.getByRole("button", { name: "Сохранить инвентарь" }).click();
    const inventoryResponse = await inventoryPromise;
    expect(inventoryResponse.status()).toBe(200);
    inventoryRevision = bodyOf<Revision>(await inventoryResponse.json());
    expect(inventoryRevision.revision_no).toBe(1);
    expect(inventoryRevision.actor_email).toBe(STEWARD);
    await screenshot(page, "04-pir-and-inventory-committed");
  });

  await runStep("step 6: reviewer approves PIR and inventory revisions", async () => {
    const reviewerPage = await openFreshReviewer(page.context());
    try {
      await reviewerPage.locator("#org-tab-pir").click();
      const pirBar = reviewerPage.getByTestId("approval-bar");
      await expect(pirBar).toBeVisible();
      await pirBar.locator("textarea").fill("M2-07 runtime: PIR revision verified.");
      const pirApprovePromise = waitForApi(reviewerPage, "POST", "/revisions/pir:approve");
      await pirBar.getByRole("button", { name: "Одобрить ревизию" }).click();
      const pirApprove = await pirApprovePromise;
      expect(pirApprove.status()).toBe(200);
      const approvedPir = bodyOf<Revision>(await pirApprove.json());
      expect(approvedPir.id).toBe(pirRevision?.id);
      expect(approvedPir.approval?.active).toBe(true);

      await reviewerPage.locator("#org-tab-sources").click();
      const inventoryBar = reviewerPage.getByTestId("approval-bar");
      await expect(inventoryBar).toBeVisible();
      await inventoryBar
        .locator("textarea")
        .fill("M2-07 runtime: inventory provenance verified.");
      const inventoryApprovePromise = waitForApi(
        reviewerPage,
        "POST",
        "/revisions/inventory:approve",
      );
      await inventoryBar.getByRole("button", { name: "Одобрить ревизию" }).click();
      const inventoryApprove = await inventoryApprovePromise;
      expect(inventoryApprove.status()).toBe(200);
      const approvedInventory = bodyOf<Revision>(await inventoryApprove.json());
      expect(approvedInventory.id).toBe(inventoryRevision?.id);
      expect(approvedInventory.approval?.active).toBe(true);
      await screenshot(reviewerPage, "05-pir-inventory-approved");
    } finally {
      await reviewerPage.close();
    }
  });

  await runStep("step 7: explicit reassessment binds the match to the approved context", async () => {
    await page.goto("/intelligence");
    await selectOrg(page, ORG_A);
    const card = page.getByTestId("intel-list").getByTestId("intel-card").filter({ hasText: R1_TITLE });
    await expect(card).toBeVisible();
    await card.click();
    await expect(page.getByTestId("detail-drawer")).toBeVisible();
    await expect(page.getByTestId("reassessment-badge")).toBeVisible();

    const reassessPromise = waitForApi(page, "POST", "/reassess");
    await page.getByTestId("reassessment-run").click();
    const reassessResponse = await reassessPromise;
    expect(reassessResponse.status()).toBe(200);
    reassessedMatch = bodyOf<MatchDetail>(await reassessResponse.json());
    expect(reassessedMatch.rule_version).toBe("relevance-v2");
    expect(reassessedMatch.outcome).toBe("MATCH");
    expect(reassessedMatch.actor).toBe("system");
    expect(reassessedMatch.profile_revision_id).toBe(importedProfile?.id);
    expect(reassessedMatch.pir_revision_id).toBe(pirRevision?.id);
    expect(reassessedMatch.inventory_revision_id).toBe(inventoryRevision?.id);
    expect(reassessedMatch.reassessment_required).toBe(false);
    await expect(page.getByTestId("reassessment-badge")).toHaveCount(0);
    await screenshot(page, "06-reassessed-v2");
  });

  await runStep("step 8: human override is an immutable decision bound to the current context", async () => {
    await page.getByTestId("override-open").click();
    await expect(page.getByTestId("override-dialog")).toBeVisible();
    await page
      .getByTestId("override-dialog")
      .getByRole("radio", { name: "Не соответствует" })
      .check();
    await page
      .getByTestId("override-rationale")
      .fill("M2-07 runtime: analyst decision after reviewing the approved context.");
    const overridePromise = waitForApi(page, "POST", "/override");
    await page.getByTestId("override-submit").click();
    const overrideResponse = await overridePromise;
    expect(overrideResponse.status()).toBe(200);
    overriddenMatch = bodyOf<MatchDetail>(await overrideResponse.json());
    expect(overriddenMatch.actor).toBe("human");
    expect(overriddenMatch.outcome).toBe("NO_MATCH");
    expect(overriddenMatch.override_stale).toBe(false);
    expect(overriddenMatch.reassessment_required).toBe(false);
    expect(overriddenMatch.effective_revision_no).toBe(overriddenMatch.revision_no);
    await expect(page.getByTestId("override-dialog")).toHaveCount(0);
    await expect(page.getByTestId("override-open")).toHaveText("Подтвердить решение заново");
    await screenshot(page, "07-human-override");
  });

  await runStep("step 9: same-context reassessment is a no-op and keeps the human revision", async () => {
    expect(overriddenMatch).not.toBeNull();
    const noop = await apiCall(
      stewardApi,
      "m2-reassess-noop",
      "POST",
      `${API}/matches/${overriddenMatch?.match_id ?? ""}/reassess`,
      { expected_revision: overriddenMatch?.head_revision_no ?? 0 },
    );
    expect(noop.status).toBe(200);
    const noopBody = bodyOf<MatchDetail>(noop.body);
    expect(noopBody.revision_id).toBe(overriddenMatch?.revision_id);
    expect(noopBody.actor).toBe("human");
    expect(noopBody.outcome).toBe("NO_MATCH");
    expect(noopBody.override_stale).toBe(false);
  });

  await runStep("step 10: restart keeps the decision, revisions and unknown keys", async () => {
    await page.waitForLoadState("networkidle");
    await page.goto("about:blank");
    await restartAll();
    await page.goto("/intelligence");
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
    const transitionNoise = drainUnexpected("deliberate restart");
    for (const message of transitionNoise) {
      expect(message).toContain("ERR_ABORTED");
    }
    expect(await page.evaluate(() => localStorage.length)).toBe(0);

    const persisted = await apiCall(
      analystApi,
      "m2-match-after-restart",
      "GET",
      `${API}/intelligence/${r1ReportId}/matches/${orgAId}`,
    );
    expect(persisted.status).toBe(200);
    const persistedBody = bodyOf<MatchDetail>(persisted.body);
    expect(persistedBody.revision_id).toBe(overriddenMatch?.revision_id);
    expect(persistedBody.actor).toBe("human");
    expect(persistedBody.outcome).toBe("NO_MATCH");
    expect(persistedBody.reassessment_required).toBe(false);
    expect(persistedBody.override_stale).toBe(false);
    expect(persistedBody.profile_revision_id).toBe(importedProfile?.id);
    expect(persistedBody.pir_revision_id).toBe(pirRevision?.id);
    expect(persistedBody.inventory_revision_id).toBe(inventoryRevision?.id);

    const profile = await apiCall(
      analystApi,
      "m2-profile-after-restart",
      "GET",
      `${API}/customers/${orgAId}/profile`,
    );
    const profileBody = bodyOf<ProfileResponse>(profile.body);
    expect(profileBody.current_revision?.id).toBe(importedProfile?.id);
    expect(profileBody.approved_revision?.id).toBe(importedProfile?.id);
    expect(profileBody.approved_revision?.approval?.active).toBe(true);
    for (const key of UNKNOWN_KEYS) {
      expect(profileBody.current_revision?.content).toHaveProperty(key);
    }

    const pir = await apiCall(
      analystApi,
      "m2-pir-after-restart",
      "GET",
      `${API}/customers/${orgAId}/pir`,
    );
    expect(bodyOf<PirResponse>(pir.body).approved_revision?.id).toBe(pirRevision?.id);
    const inventory = await apiCall(
      analystApi,
      "m2-inventory-after-restart",
      "GET",
      `${API}/customers/${orgAId}/inventory`,
    );
    const inventoryBody = bodyOf<InventoryResponse>(inventory.body);
    expect(inventoryBody.approved_revision?.id).toBe(inventoryRevision?.id);
    expect(inventoryBody.approved_revision?.field_catalog.map((entry) => entry.name)).toContain(
      "process.command_line",
    );

    const history = await apiCall(
      analystApi,
      "m2-history-after-restart",
      "GET",
      `${API}/customers/${orgAId}/history`,
    );
    expect(history.status).toBe(200);
    const actions = bodyOf<HistoryEntry[]>(history.body)
      .map((entry) => entry.action)
      .filter((action): action is string => action !== null);
    for (const action of [
      "PROFILE_IMPORT_COMMIT",
      "PIR_COMMIT",
      "INVENTORY_COMMIT",
      "REVISION_APPROVE",
      "MATCH_REASSESS",
      "MATCH_OVERRIDE",
    ]) {
      expect(actions).toContain(action);
    }

    await page.goto(`/intelligence/${r1ReportId}`);
    await selectOrg(page, ORG_A);
    await expect(page.getByTestId("detail-drawer")).toBeVisible();
    await expect(
      page.getByTestId("detail-drawer").getByRole("heading", { name: R1_TITLE }),
    ).toBeVisible();
    await expect(page.getByTestId("override-open")).toHaveText("Подтвердить решение заново");
    await screenshot(page, "08-after-restart");
  });

  await runStep("step 11: scope and role negatives stay closed", async () => {
    const limitedCustomers = await apiCall(
      limitedApi,
      "m2-limited-customers",
      "GET",
      `${API}/customers`,
    );
    expect(limitedCustomers.status).toBe(200);
    expect(bodyOf<Customer[]>(limitedCustomers.body).map((row) => row.name)).toEqual([ORG_A]);

    const denied = [
      ["m2-limited-feed-b", `${API}/intelligence?customer_id=${orgBId}`],
      ["m2-limited-detail-b", `${API}/intelligence/${r1ReportId}?customer_id=${orgBId}`],
      ["m2-limited-match-b", `${API}/intelligence/${r1ReportId}/matches/${orgBId}`],
      ["m2-limited-profile-b", `${API}/customers/${orgBId}/profile`],
    ] as const;
    for (const [label, requestPath] of denied) {
      const response = await apiCall(limitedApi, label, "GET", requestPath);
      expect(response.status, label).toBe(404);
    }

    const analystPreview = await apiCall(
      analystApi,
      "m2-analyst-preview-forbidden",
      "POST",
      `${API}/customers/${orgAId}/profile-imports:preview`,
      { yaml: fixtureDocument("forbidden") },
    );
    expect(analystPreview.status).toBe(403);
    expect(bodyOf<ErrorBody>(analystPreview.body).code).toBe("FORBIDDEN");

    const analystPir = await apiCall(
      analystApi,
      "m2-analyst-pir-forbidden",
      "POST",
      `${API}/customers/${orgAId}/pir`,
      { content: { requirements: [] }, expected_revision: 0 },
    );
    expect(analystPir.status).toBe(403);
    expect(bodyOf<ErrorBody>(analystPir.body).code).toBe("FORBIDDEN");

    const reviewerPreview = await apiCall(
      reviewerApi,
      "m2-reviewer-preview-forbidden",
      "POST",
      `${API}/customers/${orgAId}/profile-imports:preview`,
      { yaml: fixtureDocument("forbidden") },
    );
    expect(reviewerPreview.status).toBe(403);

    const stewardApprove = await apiCall(
      stewardApi,
      "m2-steward-approve-forbidden",
      "POST",
      `${API}/customers/${orgAId}/revisions/profile:approve`,
      { revision_id: importedProfile?.id ?? "", rationale: "Steward cannot approve." },
    );
    expect(stewardApprove.status).toBe(403);
    expect(bodyOf<ErrorBody>(stewardApprove.body).code).toBe("FORBIDDEN");

    const staleApproval = await apiCall(
      reviewerApi,
      "m2-stale-approval-conflict",
      "POST",
      `${API}/customers/${orgAId}/revisions/profile:approve`,
      {
        revision_id: baselineProfileRevisionId,
        rationale: "Approval bound to an older profile revision.",
      },
    );
    expect(staleApproval.status).toBe(409);
    expect(bodyOf<ErrorBody>(staleApproval.body).code).toBe("CONFLICT");

    await page.goto("/organizations");
    await switchIdentity(page, "limited");
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(1);
    await expect(page.getByRole("main")).toContainText(ORG_A);
    await expect(page.getByRole("main")).not.toContainText(ORG_B);
    await screenshot(page, "09-limited-scope");
  });

  await runStep("step 12: console and page network are clean", async () => {
    const sites = [
      ["m2-final-customers", `${API}/customers`],
      ["m2-final-profile", `${API}/customers/${orgAId}/profile`],
      ["m2-final-history", `${API}/customers/${orgAId}/history`],
      ["m2-final-match", `${API}/intelligence/${r1ReportId}/matches/${orgAId}`],
    ] as const;
    for (const [label, requestPath] of sites) {
      const response = await apiCall(stewardApi, label, "GET", requestPath);
      expect(response.status, label).toBe(200);
    }
    const failures = unexpectedMessages();
    expect(failures, failures.join("\n")).toEqual([]);
    writeJsonArtifact("m2-summary.json", {
      organization_a: orgAId,
      organization_b: orgBId,
      report_r1: r1ReportId,
      baseline_profile_revision: baselineProfileRevisionId,
      imported_profile_revision: importedProfile,
      pir_revision: pirRevision,
      inventory_revision: inventoryRevision,
      reassessed_match: reassessedMatch,
      overridden_match: overriddenMatch,
      unknown_keys: [...UNKNOWN_KEYS],
    });
    await screenshot(page, "10-final");
  });

  test.info().annotations.push({
    type: "artifacts",
    description: artifactsDir,
  });
});
