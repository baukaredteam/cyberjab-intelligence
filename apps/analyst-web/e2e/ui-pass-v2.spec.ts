import fs from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { artifactsDir, ensureArtifacts } from "./support/env";
import { startAll, stopAll } from "./support/servers";

/**
 * UI-pass v2 checks for Разведка (/intelligence):
 * one UI Stacks SearchInput, FilterChips with counts, dense shadcn table,
 * and lazy per-row "Почему релевантно" that calls the existing match-detail
 * endpoint only on click. Screenshots are test artifacts, never tracked docs.
 */
const SHOTS = path.join(artifactsDir, "ui-pass-v2-shots");

async function waitSettled(page: Page): Promise<void> {
  await page.waitForLoadState("networkidle");
  await expect(page.getByTestId("loading-state")).toHaveCount(0);
}

async function assertNoHorizontalOverflow(page: Page, label: string): Promise<void> {
  const metrics = await page.evaluate(() => ({
    doc: document.documentElement.scrollWidth,
    body: document.body.scrollWidth,
    client: document.documentElement.clientWidth,
  }));
  expect(metrics.doc, `${label}: ${JSON.stringify(metrics)}`).toBeLessThanOrEqual(
    metrics.client + 1,
  );
  expect(metrics.body, `${label}: ${JSON.stringify(metrics)}`).toBeLessThanOrEqual(
    metrics.client + 1,
  );
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  fs.mkdirSync(SHOTS, { recursive: true });
  ensureArtifacts();
  await startAll();
});

test.afterAll(async () => {
  await stopAll();
});

test("UI-pass v2: Разведка single search, filter chips, table and lazy why-relevant", async ({
  page,
}) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(`console.error: ${message.text()}`);
    }
  });
  const detailRequests: string[] = [];
  const feedQueries: string[] = [];
  let matchDetailResponse: { status: number; url: string } | null = null;
  page.on("request", (request) => {
    const url = new URL(request.url());
    if (/^\/api\/analyst\/v1\/intelligence\/[^/]+\/matches\/[^/]+$/.test(url.pathname)) {
      detailRequests.push(url.pathname);
    }
    if (url.pathname === "/api/analyst/v1/intelligence") {
      feedQueries.push(url.searchParams.get("q") ?? "");
    }
  });
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (/^\/api\/analyst\/v1\/intelligence\/[^/]+\/matches\/[^/]+$/.test(url.pathname)) {
      matchDetailResponse = { status: response.status(), url: url.pathname };
    }
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/intelligence");
  await expect(page.getByTestId("intel-list")).toBeVisible();
  await waitSettled(page);

  const search = page.getByTestId("intel-search").getByRole("searchbox");
  const list = page.getByTestId("intel-list");
  const rows = list.getByTestId("intel-card");

  await test.step("load: one search, table rows, no per-report detail requests and no debounced q request", async () => {
    await expect(page.getByRole("searchbox")).toHaveCount(1);
    await expect(search).toBeVisible();
    await expect(rows.first()).toBeVisible();
    expect(feedQueries).toEqual([""]);
    expect(detailRequests).toEqual([]);
    const first = rows.first();
    await expect(first.getByTestId("intel-why-toggle")).toBeVisible();
    await expect(first.getByRole("button", { name: "Разобрать" })).toBeVisible();
    await expect(first.locator("span.rounded-full").first()).toContainText(
      /Соответствие|Неизвестно/,
    );
    await page.waitForTimeout(450);
    expect(feedQueries).toEqual([""]);
  });

  await test.step("typing filters locally; Enter sends the existing /intelligence?q=; clear restores scope", async () => {
    await search.fill("zzz-no-such-report");
    await page.waitForTimeout(450);
    await expect(rows).toHaveCount(0);
    await expect(page.getByTestId("empty-state")).toContainText("Ничего не найдено");
    expect(feedQueries).toEqual([""]);

    await search.fill("macOS");
    await expect(rows.first()).toBeVisible();
    const [searchRequest] = await Promise.all([
      page.waitForRequest((request) => {
        const url = new URL(request.url());
        return (
          url.pathname === "/api/analyst/v1/intelligence" &&
          url.searchParams.get("q") === "macOS"
        );
      }),
      search.press("Enter"),
    ]);
    expect(searchRequest.url()).toContain("q=macOS");
    await expect(rows.first()).toBeVisible();
    await waitSettled(page);

    // Clearing returns to the organization scope; it may be served from the query cache.
    await search.fill("");
    await expect(search).toHaveValue("");
    await expect(rows.first()).toBeVisible();
    await waitSettled(page);
  });

  await test.step("FilterChips Все/Соответствие/Требует контекста keep counts and swap the same tables", async () => {
    const filters = page.getByTestId("intel-filters");
    await expect(filters).toContainText("Все");
    await expect(filters).toContainText("Соответствие");
    await expect(filters).toContainText("Требует контекста");
    const matchChip = filters.getByRole("radio", { name: /Соответствие/ });
    const contextChip = filters.getByRole("radio", { name: /Требует контекста/ });
    const allChip = filters.getByRole("radio", { name: /Все/ });
    await expect(allChip).toContainText(/\d+/);
    await expect(matchChip).toContainText(/\d+/);
    await expect(contextChip).toContainText(/\d+/);

    await contextChip.click();
    const needsContext = page.getByTestId("needs-context");
    await expect(needsContext).toBeVisible();
    await expect(needsContext).toHaveAttribute("open", "");
    await expect(page.getByTestId("intel-list")).toHaveCount(0);
    const contextRows = page.getByTestId("needs-context-list").getByTestId("intel-card");
    if ((await contextRows.count()) > 0) {
      await expect(contextRows.first()).toContainText("Неизвестно");
    }

    await matchChip.click();
    await expect(page.getByTestId("intel-list")).toBeVisible();
    await expect(needsContext).toHaveCount(0);

    await allChip.click();
    await expect(page.getByTestId("intel-list")).toBeVisible();
    await expect(needsContext).toBeVisible();
    await expect(needsContext).not.toHaveAttribute("open", "");
    expect(detailRequests).toEqual([]);
  });

  await test.step("lazy why-relevant: one detail request per click, 2–3 factors, toggle closes", async () => {
    const first = page.getByTestId("intel-list").getByTestId("intel-card").first();
    const before = detailRequests.length;
    await Promise.all([
      page.waitForResponse((response) => {
        const url = new URL(response.url());
        return /^\/api\/analyst\/v1\/intelligence\/[^/]+\/matches\/[^/]+$/.test(url.pathname);
      }),
      first.getByTestId("intel-why-toggle").click(),
    ]);
    await expect(first.getByTestId("intel-why-toggle")).toHaveAttribute("aria-expanded", "true");
    const whyRow = page.getByTestId("intel-why-row");
    await expect(whyRow).toBeVisible();
    await expect(whyRow.getByTestId("relevance-reason-inline").locator("li").first()).toBeVisible();
    const factorCount = await whyRow.getByTestId("relevance-reason-inline").locator("li").count();
    expect(factorCount).toBeGreaterThanOrEqual(1);
    expect(factorCount).toBeLessThanOrEqual(3);
    expect(detailRequests.length).toBe(before + 1);
    expect(matchDetailResponse?.status).toBe(200);
    await expect(page.getByTestId("detail-drawer")).toHaveCount(0);

    await first.getByTestId("intel-why-toggle").click();
    await expect(page.getByTestId("intel-why-row")).toHaveCount(0);
    expect(detailRequests.length).toBe(before + 1);
  });

  await test.step("Разобрaть / row opens the existing detail drawer and keeps all four tabs", async () => {
    const first = page.getByTestId("intel-list").getByTestId("intel-card").first();
    await first.getByRole("button", { name: "Разобрать" }).click();
    const drawer = page.getByTestId("detail-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer.getByRole("tab")).toHaveCount(4);
    await expect(drawer.getByTestId("relevance-reason")).toBeVisible();
    await expect(drawer).toContainText("Маршрут:");
    await page.getByRole("button", { name: "Закрыть разбор" }).click();
    await expect(drawer).toHaveCount(0);
  });

  await test.step("1440/360 light/dark screenshots and 360 has no horizontal overflow", async () => {
    await page.goto("/intelligence");
    await waitSettled(page);
    await page.waitForTimeout(400);
    await page.screenshot({ path: path.join(SHOTS, "intel-1440-light.png") });
    await page.getByTestId("theme-toggle").click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(SHOTS, "intel-1440-dark.png") });
    await page.getByTestId("theme-toggle").click();

    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(page.getByTestId("intel-search").getByRole("searchbox")).toHaveCount(1);
    await expect(page.getByTestId("intel-list").getByTestId("intel-card").first()).toBeVisible();
    await waitSettled(page);
    await assertNoHorizontalOverflow(page, "intelligence 360 light");
    await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(SHOTS, "intel-360-light.png") });
    await page.getByTestId("theme-toggle").click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.waitForTimeout(300);
    await assertNoHorizontalOverflow(page, "intelligence 360 dark");
    await page.screenshot({ path: path.join(SHOTS, "intel-360-dark.png") });
    await page.getByTestId("theme-toggle").click();
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  expect(errors).toEqual([]);
});
