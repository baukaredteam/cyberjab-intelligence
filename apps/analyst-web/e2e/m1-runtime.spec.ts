import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { artifactsDir, ensureArtifacts, identities } from "./support/env";
import {
  drainUnexpected,
  executeSql,
  finalizeEvidence,
  runStep,
  screenshot,
  unexpectedMessages,
  watchPage,
} from "./support/evidence";
import { restartAll, startAll, stopAll } from "./support/servers";

const ORG_A = "Northwind Aviation";
const ORG_B = "Meridian Fintech";
const R1_TITLE = "Endpoint hardening policy review";
const R2_TITLE = "macOS credential stealer campaign";
const API = "/api/analyst/v1";

type Customer = { id: string; name: string };
type FeedItem = { report_id: string; title: string; outcome: string };
type MatchBody = {
  revision_id: string;
  outcome: string;
  factors: { factor: string; evidence_field: string; evidence_value: string }[];
  prepared_card: { recommended_route: string; hypothesis_brief: { statement: string; rationale: string } };
};
type AnalysisBody = {
  id: string;
  customer_id: string;
  report_id: string;
  hypothesis: {
    status: string;
    current_revision: {
      id: string;
      revision_no: number;
      statement: string;
      rationale: string;
      content_digest: string;
    };
  };
};
type ProductBody = {
  id: string;
  customer_id: string;
  current_revision: {
    id: string;
    revision_no: number;
    title: string;
    body: string;
    source_refs: { entity: string; revision_id: string; digest: string }[];
  };
};

function bodyOf<T>(value: unknown): T {
  return value as T;
}

async function waitForApi(page: Page, method: string, suffix: string) {
  return page.waitForResponse((response) => {
    const url = new URL(response.url());
    return response.request().method() === method && url.pathname.endsWith(suffix);
  });
}

function card(page: Page, title: string) {
  return page.getByTestId("intel-list").getByTestId("intel-card").filter({ hasText: title });
}

async function selectOrg(page: Page, name: string): Promise<void> {
  await page.getByTestId("org-selector").selectOption({ label: name });
}

async function openReport(page: Page, title: string): Promise<void> {
  await card(page, title).click();
  await expect(page.getByTestId("detail-drawer")).toBeVisible();
  await expect(page.getByTestId("detail-drawer").getByRole("heading", { name: title })).toBeVisible();
}

async function startAnalysis(page: Page): Promise<AnalysisBody> {
  const responsePromise = waitForApi(page, "POST", `${API}/analyses`);
  await page.getByTestId("analysis-start").click();
  const response = await responsePromise;
  expect(response.status()).toBe(200);
  return bodyOf<AnalysisBody>(await response.json());
}

test.describe.configure({ mode: "serial" });

let analystApi: APIRequestContext;
let reviewerApi: APIRequestContext;
let limitedApi: APIRequestContext;
let analystCustomerId = "";
let betaCustomerId = "";
let r1ReportId = "";
let r2ReportId = "";
let mainAnalysis: AnalysisBody | null = null;
let approvedRevisionId = "";
let editedStatement = "";
let selfAnalysis: AnalysisBody | null = null;
let selfRevisionOneId = "";
let selfRevisionTwoId = "";
let betaProductId = "";
let product: ProductBody | null = null;

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystApi = await apiContext(identities.analyst);
  reviewerApi = await apiContext(identities.reviewer);
  limitedApi = await apiContext(identities.limited);
});

test.afterAll(async () => {
  try {
    if (analystApi) {
      await analystApi.dispose();
    }
    if (reviewerApi) {
      await reviewerApi.dispose();
    }
    if (limitedApi) {
      await limitedApi.dispose();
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

test("M1-07 runtime release gate", async ({ page }) => {
  test.setTimeout(300_000);
  watchPage(page);

  await runStep("step 1: clean start, /health and /ready, seeded scope", async () => {
    const health = await apiCall(analystApi, "health", "GET", "/health");
    expect(health.status).toBe(200);
    expect(bodyOf<{ status: string }>(health.body).status).toBe("ok");
    const ready = await apiCall(analystApi, "ready", "GET", "/ready");
    expect(ready.status).toBe(200);
    expect(bodyOf<{ status: string }>(ready.body).status).toBe("ready");

    const me = await apiCall(analystApi, "me-analyst", "GET", `${API}/me`);
    expect(me.status).toBe(200);
    const meBody = bodyOf<{ email: string; roles: string[]; customer_ids: string[] }>(me.body);
    expect(meBody.email).toBe(identities.analyst);
    expect(meBody.roles).toContain("ANALYST");
    expect(meBody.customer_ids).toHaveLength(2);

    const customers = await apiCall(analystApi, "customers-analyst", "GET", `${API}/customers`);
    expect(customers.status).toBe(200);
    const rows = bodyOf<Customer[]>(customers.body);
    expect(rows).toHaveLength(2);
    analystCustomerId = rows.find((row) => row.name === ORG_A)?.id ?? "";
    betaCustomerId = rows.find((row) => row.name === ORG_B)?.id ?? "";
    expect(analystCustomerId).not.toBe("");
    expect(betaCustomerId).not.toBe("");

    const feedA = await apiCall(
      analystApi,
      "feed-a",
      "GET",
      `${API}/intelligence?customer_id=${analystCustomerId}`,
    );
    const feedARows = bodyOf<FeedItem[]>(feedA.body);
    expect(feedARows.map((row) => row.title)).toContain(R1_TITLE);
    expect(feedARows.map((row) => row.title)).not.toContain(R2_TITLE);
    r1ReportId = feedARows.find((row) => row.title === R1_TITLE)?.report_id ?? "";
    expect(r1ReportId).not.toBe("");

    const feedB = await apiCall(
      analystApi,
      "feed-b",
      "GET",
      `${API}/intelligence?customer_id=${betaCustomerId}`,
    );
    const feedBRows = bodyOf<FeedItem[]>(feedB.body);
    expect(feedBRows.map((row) => row.title)).toContain(R2_TITLE);
    expect(feedBRows.map((row) => row.title)).not.toContain(R1_TITLE);
    r2ReportId = feedBRows.find((row) => row.title === R2_TITLE)?.report_id ?? "";
    expect(r2ReportId).not.toBe("");

    const needsB = await apiCall(
      analystApi,
      "needs-context-b",
      "GET",
      `${API}/intelligence/needs-context?customer_id=${betaCustomerId}`,
    );
    const needsRows = bodyOf<FeedItem[]>(needsB.body);
    expect(needsRows).toHaveLength(1);
    expect(needsRows[0]?.title).toBe(R1_TITLE);
    expect(needsRows[0]?.outcome).toBe("UNKNOWN");

    await page.goto("/intelligence");
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
  });

  await runStep("step 2: library A shows R1 and not R2", async () => {
    await selectOrg(page, ORG_A);
    await expect(card(page, R1_TITLE)).toBeVisible();
    await expect(card(page, R2_TITLE)).toHaveCount(0);
    await expect(page.getByTestId("intel-list").getByTestId("intel-card")).toHaveCount(1);
    await screenshot(page, "01-library-a");
  });

  await runStep("step 3: switch to B, R2 in feed, R1 only in needs-context as UNKNOWN", async () => {
    await selectOrg(page, ORG_B);
    await expect(card(page, R2_TITLE)).toBeVisible();
    await expect(card(page, R1_TITLE)).toHaveCount(0);

    const needsContext = page.getByTestId("needs-context");
    await expect(needsContext).toBeVisible();
    await expect(needsContext.getByText("Требует контекста (1)")).toBeVisible();
    await needsContext.locator("summary").click();
    await expect(needsContext.locator("summary")).toContainText("Требует контекста (1)");
    await expect(needsContext.getByTestId("intel-card").filter({ hasText: R1_TITLE })).toBeVisible();
    await expect(needsContext.getByTestId("intel-card").filter({ hasText: R1_TITLE })).toContainText(
      "Неизвестно",
    );
    await screenshot(page, "02-library-b-needs-context");
  });

  await runStep("step 4: detail drawer shows four tabs and cited relevance reasons", async () => {
    await selectOrg(page, ORG_A);
    await openReport(page, R1_TITLE);

    const drawer = page.getByTestId("detail-drawer");
    await expect(drawer.getByRole("tab")).toHaveCount(4);
    for (const tab of ["overview", "analysis", "evidence", "history"]) {
      await expect(drawer.getByTestId(`tab-${tab}`)).toBeVisible();
    }
    await expect(drawer.getByTestId("tab-overview")).toHaveAttribute("aria-selected", "true");

    const reasons = drawer.getByTestId("relevance-reason");
    await expect(reasons).toContainText("platforms");
    await expect(reasons).toContainText("windows");
    await expect(reasons).toContainText("sector");
    await expect(reasons).toContainText("aviation");
    await expect(drawer).toContainText("Declared inventory is not verified.");
    await expect(drawer).toContainText("Маршрут: Начать анализ");
    await screenshot(page, "03-detail-overview");

    await drawer.getByTestId("tab-overview").focus();
    await page.keyboard.press("ArrowRight");
    await expect(drawer.getByTestId("tab-analysis")).toHaveAttribute("aria-selected", "true");
  });

  await runStep("step 5: edit hypothesis creates a new revision (CAS)", async () => {
    await page.getByTestId("tab-overview").click();
    await page.getByTestId("tab-analysis").click();
    mainAnalysis = await startAnalysis(page);

    await expect(page.getByTestId("hypothesis-editor")).toBeVisible();
    await expect(page.getByTestId("hypothesis-status")).toHaveText("DRAFT");
    await expect(page.getByTestId("hypothesis-revision")).toHaveText("ревизия 1");
    expect(mainAnalysis.hypothesis.current_revision.revision_no).toBe(1);

    editedStatement = `Endpoint hardening hypothesis ${Date.now()} — verified by runtime E2E`;
    await page.getByTestId("hypothesis-editor").fill(editedStatement);
    const savePromise = waitForApi(page, "PATCH", `/hypothesis`);
    await page.getByTestId("hypothesis-save").click();
    const saveResponse = await savePromise;
    expect(saveResponse.status()).toBe(200);
    const saved = bodyOf<AnalysisBody>(await saveResponse.json());
    expect(saved.hypothesis.current_revision.revision_no).toBe(2);
    expect(saved.hypothesis.current_revision.statement).toBe(editedStatement);
    await expect(page.getByTestId("hypothesis-revision")).toHaveText("ревизия 2");
    await screenshot(page, "04-hypothesis-revision-2");

    const stale = await apiCall(
      analystApi,
      "cas-stale-revision",
      "PATCH",
      `${API}/analyses/${mainAnalysis.id}/hypothesis`,
      {
        expected_revision: 1,
        statement: editedStatement,
        rationale: mainAnalysis.hypothesis.current_revision.rationale,
        alternatives: "",
        criteria: "",
      },
    );
    expect(stale.status).toBe(409);
    expect(bodyOf<{ code: string }>(stale.body).code).toBe("CONFLICT");
  });

  await runStep("step 6: submit sends the exact revision to review", async () => {
    if (!mainAnalysis) {
      throw new Error("analysis was not started");
    }
    const submitPromise = waitForApi(page, "POST", `/submit`);
    await page.getByTestId("hypothesis-submit").click();
    const submitResponse = await submitPromise;
    expect(submitResponse.status()).toBe(200);
    const submitted = bodyOf<AnalysisBody>(await submitResponse.json());
    expect(submitted.hypothesis.status).toBe("UNDER_REVIEW");
    expect(submitted.hypothesis.current_revision.revision_no).toBe(2);
    approvedRevisionId = submitted.hypothesis.current_revision.id;
    mainAnalysis = submitted;
    await expect(page.getByTestId("hypothesis-status")).toHaveText("UNDER_REVIEW");
    await screenshot(page, "05-under-review");
  });

  await runStep("step 7: reviewer approves the exact revision", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    await page.getByRole("link", { name: "Ревью анализа" }).click();
    await expect(page.getByTestId("review-queue")).toBeVisible();

    const queue = page.getByTestId("review-queue").getByTestId("review-queue-item");
    await expect(queue).toHaveCount(1);
    await expect(queue).toContainText(editedStatement);
    await queue.click();
    await expect(page.getByTestId("review-drawer")).toBeVisible();
    await expect(page.getByTestId("review-drawer")).toContainText("Ревизия 2");
    const commentDetails = page.getByTestId("review-comment-details");
    await expect(commentDetails).not.toHaveAttribute("open", "");
    await commentDetails.locator(":scope > summary").click();
    await expect(commentDetails).toHaveAttribute("open", "");

    await page.getByTestId("review-rationale").fill("Independent runtime review: scope and revision verified.");
    const decisionPromise = waitForApi(page, "POST", `/review-decisions`);
    await page.getByTestId("review-approve").click();
    const decisionResponse = await decisionPromise;
    expect(decisionResponse.status()).toBe(200);
    await expect(page.getByTestId("review-queue-item")).toHaveCount(0);
    await expect(page.getByTestId("empty-state")).toContainText("Очередь пуста");
    await screenshot(page, "06-review-approved");
  });

  await runStep("step 8: analyst sees APPROVED and review history", async () => {
    await page.getByRole("link", { name: "Разведка" }).click();
    await page.getByTestId("auth-switch-analyst").click();
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
    await selectOrg(page, ORG_A);
    await openReport(page, R1_TITLE);
    await page.getByTestId("tab-analysis").click();
    const reopened = await startAnalysis(page);
    expect(reopened.hypothesis.status).toBe("APPROVED");
    expect(reopened.hypothesis.current_revision.revision_no).toBe(2);
    expect(reopened.hypothesis.current_revision.id).toBe(approvedRevisionId);
    expect(reopened.hypothesis.current_revision.statement).toBe(editedStatement);
    mainAnalysis = reopened;
    await expect(page.getByTestId("hypothesis-status")).toHaveText("APPROVED");
    await expect(page.getByTestId("hypothesis-revision")).toHaveText("ревизия 2");

    await page.getByTestId("tab-history").click();
    await expect(page.getByText("hypothesis.review.approve")).toBeVisible();
    await expect(page.getByText("hypothesis.submitted")).toBeVisible();
    await screenshot(page, "07-approved-history");
  });

  await runStep("step 9: product draft references the approved revision; no send control", async () => {
    await page.getByTestId("tab-analysis").click();
    await expect(page.getByTestId("product-draft-title")).toBeVisible();
    const title = `Runtime notification ${Date.now()}`;
    await page.getByTestId("product-draft-title").fill(title);
    await page.getByTestId("product-draft-body").fill("Synthetic notification draft for the approved hypothesis.");
    const productPromise = waitForApi(page, "POST", `${API}/products`);
    await page.getByTestId("product-draft-create").click();
    const productResponse = await productPromise;
    expect(productResponse.status()).toBe(200);
    product = bodyOf<ProductBody>(await productResponse.json());
    expect(product.current_revision.title).toBe(title);
    const hypothesisRef = product.current_revision.source_refs.find(
      (ref) => ref.entity === "hypothesis",
    );
    expect(hypothesisRef?.revision_id).toBe(approvedRevisionId);
    await expect(page.getByTestId("product-draft-result")).toContainText("Отправка недоступна.");
    await expect(page.getByRole("button", { name: /^(Отправить|Send)$/i })).toHaveCount(0);
    await screenshot(page, "08-product-draft");
  });

  await runStep("step 10: negative - stale approval and author self-approval", async () => {
    const feed = await apiCall(
      reviewerApi,
      "reviewer-feed-b",
      "GET",
      `${API}/intelligence?customer_id=${betaCustomerId}`,
    );
    const rows = bodyOf<FeedItem[]>(feed.body);
    const betaReport = rows.find((row) => row.title === R2_TITLE);
    if (!betaReport) {
      throw new Error("R2 is not in the reviewer feed");
    }
    const match = await apiCall(
      reviewerApi,
      "reviewer-match-b-r2",
      "GET",
      `${API}/intelligence/${betaReport.report_id}/matches/${betaCustomerId}`,
    );
    const matchBody = bodyOf<MatchBody>(match.body);
    expect(matchBody.outcome).toBe("MATCH");

    const start = await apiCall(reviewerApi, "negative-analysis-start", "POST", `${API}/analyses`, {
      match_revision_id: matchBody.revision_id,
      title: "Reviewer-authored analysis",
      statement: "Reviewer-authored statement for the self-approval guard.",
      rationale: "The author is the reviewer in this negative case.",
    });
    expect(start.status).toBe(200);
    selfAnalysis = bodyOf<AnalysisBody>(start.body);
    selfRevisionOneId = selfAnalysis.hypothesis.current_revision.id;

    const edit = await apiCall(
      reviewerApi,
      "negative-analysis-edit",
      "PATCH",
      `${API}/analyses/${selfAnalysis.id}/hypothesis`,
      {
        expected_revision: 1,
        statement: "Reviewer-authored statement, second revision.",
        rationale: "Second revision for the stale-decision negative.",
        alternatives: "",
        criteria: "",
      },
    );
    expect(edit.status).toBe(200);
    const edited = bodyOf<AnalysisBody>(edit.body);
    selfRevisionTwoId = edited.hypothesis.current_revision.id;
    expect(edited.hypothesis.current_revision.revision_no).toBe(2);

    const submit = await apiCall(
      reviewerApi,
      "negative-analysis-submit",
      "POST",
      `${API}/analyses/${selfAnalysis.id}/submit`,
      { expected_revision: 2 },
    );
    expect(submit.status).toBe(200);

    const selfApproval = await apiCall(
      reviewerApi,
      "negative-self-approval",
      "POST",
      `${API}/analyses/${selfAnalysis.id}/review-decisions`,
      {
        revision_id: selfRevisionTwoId,
        decision: "APPROVE",
        rationale: "Author attempts self-approval.",
      },
    );
    expect(selfApproval.status).toBe(403);
    expect(bodyOf<{ code: string }>(selfApproval.body).code).toBe("FORBIDDEN");

    executeSql(
      "INSERT INTO identity.user_roles (user_id, role_name) " +
        "SELECT id, 'REVIEWER' FROM identity.users WHERE email = 'analyst@cyberjab.local' " +
        "ON CONFLICT DO NOTHING",
    );
    try {
      const stale = await apiCall(
        analystApi,
        "negative-stale-approval",
        "POST",
        `${API}/analyses/${selfAnalysis.id}/review-decisions`,
        {
          revision_id: selfRevisionOneId,
          decision: "APPROVE",
          rationale: "Approval bound to an older revision.",
        },
      );
      expect(stale.status).toBe(409);
      expect(bodyOf<{ code: string }>(stale.body).code).toBe("CONFLICT");

      const current = await apiCall(
        analystApi,
        "negative-current-approval",
        "POST",
        `${API}/analyses/${selfAnalysis.id}/review-decisions`,
        {
          revision_id: selfRevisionTwoId,
          decision: "APPROVE",
          rationale: "Independent approval of the current revision.",
        },
      );
      expect(current.status).toBe(200);

      const betaProduct = await apiCall(
        analystApi,
        "beta-product-draft",
        "POST",
        `${API}/products`,
        {
          analysis_id: selfAnalysis.id,
          title: "Beta-scope product draft",
          body: "Draft in Organization B for isolation checks.",
        },
      );
      expect(betaProduct.status).toBe(200);
      betaProductId = bodyOf<ProductBody>(betaProduct.body).id;
    } finally {
      executeSql(
        "DELETE FROM identity.user_roles WHERE role_name = 'REVIEWER' " +
          "AND user_id = (SELECT id FROM identity.users WHERE email = 'analyst@cyberjab.local')",
      );
    }
    await screenshot(page, "09-negative-checks");
  });

  await runStep("step 11: isolation - limited identity gets no Organization B data", async () => {
    const customers = await apiCall(limitedApi, "limited-customers", "GET", `${API}/customers`);
    const limitedRows = bodyOf<Customer[]>(customers.body);
    expect(limitedRows.map((row) => row.name)).toEqual([ORG_A]);

    const denied = [
      ["limited-feed-b", `${API}/intelligence?customer_id=${betaCustomerId}`],
      ["limited-needs-context-b", `${API}/intelligence/needs-context?customer_id=${betaCustomerId}`],
      ["limited-detail-b", `${API}/intelligence/${r2ReportId}?customer_id=${betaCustomerId}`],
      ["limited-match-b", `${API}/intelligence/${r2ReportId}/matches/${betaCustomerId}`],
      ["limited-analysis-b", `${API}/analyses/${selfAnalysis?.id ?? ""}`],
      ["limited-history-b", `${API}/analyses/${selfAnalysis?.id ?? ""}/history`],
      ["limited-product-b", `${API}/products/${betaProductId}`],
    ] as const;
    for (const [label, path] of denied) {
      const response = await apiCall(limitedApi, label, "GET", path);
      expect(response.status, label).toBe(404);
      const body = bodyOf<{ code?: string; message?: string }>(response.body);
      expect(body.message ?? "").not.toContain(ORG_B);
    }

    const products = await apiCall(limitedApi, "limited-products", "GET", `${API}/products`);
    const productRows = bodyOf<ProductBody[]>(products.body);
    expect(productRows.map((row) => row.id)).not.toContain(betaProductId);

    const feedA = await apiCall(
      limitedApi,
      "limited-feed-a",
      "GET",
      `${API}/intelligence?customer_id=${analystCustomerId}`,
    );
    expect(feedA.status).toBe(200);
    const limitedFeed = bodyOf<FeedItem[]>(feedA.body);
    expect(limitedFeed.map((row) => row.title)).toContain(R1_TITLE);

    const pooledA = await apiCall(
      limitedApi,
      "pool-check-limited-1",
      "GET",
      `${API}/intelligence?customer_id=${analystCustomerId}`,
    );
    const pooledB = await apiCall(
      analystApi,
      "pool-check-analyst",
      "GET",
      `${API}/intelligence?customer_id=${betaCustomerId}`,
    );
    const pooledAgain = await apiCall(
      limitedApi,
      "pool-check-limited-2",
      "GET",
      `${API}/intelligence?customer_id=${analystCustomerId}`,
    );
    expect(pooledA.status).toBe(200);
    expect(pooledB.status).toBe(200);
    expect(pooledAgain.status).toBe(200);
    expect(bodyOf<FeedItem[]>(pooledAgain.body).map((row) => row.title)).not.toContain(R2_TITLE);

    await selectOrg(page, ORG_A);
    await page.getByTestId("auth-switch-limited").click();
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(1);
    await expect(page.getByTestId("org-selector").locator("option").first()).toHaveText(ORG_A);
    await page.getByRole("link", { name: "Организации" }).click();
    await expect(page.getByRole("heading", { name: "Организации", level: 1 })).toBeVisible();
    await expect(page.getByRole("main")).toContainText(ORG_A);
    await expect(page.getByRole("main")).not.toContainText(ORG_B);
    await screenshot(page, "10-isolation-limited");
    await page.getByRole("link", { name: "Разведка" }).click();
    await page.getByTestId("auth-switch-analyst").click();
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
  });

  await runStep("step 12: restart persistence with cleared localStorage (AC-10/AC-11)", async () => {
    await page.waitForLoadState("networkidle");
    await page.goto("about:blank");
    await restartAll();
    await page.goto("/intelligence");
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await expect(page.getByTestId("org-selector").locator("option")).toHaveCount(2);
    const transitionNoise = drainUnexpected("deliberate restart");
    for (const message of transitionNoise) {
      expect(message).toContain("ERR_ABORTED");
    }
    expect(await page.evaluate(() => localStorage.length)).toBe(0);

    await selectOrg(page, ORG_A);
    await expect(card(page, R1_TITLE)).toBeVisible();
    await expect(card(page, R2_TITLE)).toHaveCount(0);
    await openReport(page, R1_TITLE);
    const reasons = page.getByTestId("detail-drawer").getByTestId("relevance-reason");
    await expect(reasons).toContainText("platforms");
    await expect(reasons).toContainText("windows");

    await page.getByTestId("tab-analysis").click();
    const restored = await startAnalysis(page);
    expect(restored.hypothesis.status).toBe("APPROVED");
    expect(restored.hypothesis.current_revision.revision_no).toBe(2);
    expect(restored.hypothesis.current_revision.id).toBe(approvedRevisionId);
    expect(restored.hypothesis.current_revision.statement).toBe(editedStatement);
    mainAnalysis = restored;
    await expect(page.getByTestId("hypothesis-status")).toHaveText("APPROVED");
    await expect(page.getByTestId("hypothesis-revision")).toHaveText("ревизия 2");

    await page.getByTestId("tab-history").click();
    await expect(page.getByText("hypothesis.review.approve")).toBeVisible();

    const products = await apiCall(analystApi, "products-after-restart", "GET", `${API}/products`);
    const rows = bodyOf<ProductBody[]>(products.body);
    const restoredProduct = rows.find((row) => row.id === product?.id);
    expect(restoredProduct?.current_revision.title).toBe(product?.current_revision.title);
    expect(restoredProduct?.current_revision.body).toBe(product?.current_revision.body);
    const hypothesisRef = restoredProduct?.current_revision.source_refs.find(
      (ref) => ref.entity === "hypothesis",
    );
    expect(hypothesisRef?.revision_id).toBe(approvedRevisionId);

    await page.getByRole("link", { name: "Отчёты" }).click();
    await expect(
      page.getByTestId("product-list").getByTestId("product-card").filter({
        hasText: product?.current_revision.title ?? "",
      }),
    ).toBeVisible();
    await expect(page.getByTestId("product-list")).not.toContainText("Отправить");
    await screenshot(page, "11-after-restart");
  });

  await runStep("step 13: console and network are clean", async () => {
    const openapi = await apiCall(analystApi, "openapi", "GET", "/openapi.json");
    expect(openapi.status).toBe(200);
    await apiCall(
      analystApi,
      "detail-a-final",
      "GET",
      `${API}/intelligence/${r1ReportId}?customer_id=${analystCustomerId}`,
    );
    await apiCall(
      analystApi,
      "analysis-history-final",
      "GET",
      `${API}/analyses/${mainAnalysis?.id ?? ""}/history`,
    );
    const failures = unexpectedMessages();
    expect(failures, failures.join("\n")).toEqual([]);
    await screenshot(page, "12-final");
  });

  // Keep the artifact path visible in the Playwright output for the evidence document.
  test.info().annotations.push({
    type: "artifacts",
    description: artifactsDir,
  });
});
