import fs from "node:fs";
import path from "node:path";

import { expect, test, type Locator, type Page } from "@playwright/test";

import { artifactsDir, ensureArtifacts } from "./support/env";
import { startAll, stopAll } from "./support/servers";

/**
 * Screenshots are test artifacts, never tracked evidence: curated copies live
 * in docs/evidence/ui-pass and are refreshed explicitly from a passing run.
 */
const SHOTS = path.join(artifactsDir, "ui-pass-shots");
const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const DIGEST_RE = /[0-9a-f]{32,}/i;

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

async function assertLocatorInViewport(locator: Locator, label: string): Promise<void> {
  const box = await locator.boundingBox();
  const viewport = locator.page().viewportSize();
  expect(box, label).not.toBeNull();
  expect(viewport, label).not.toBeNull();
  expect(box!.x, `${label} left`).toBeGreaterThanOrEqual(-0.5);
  expect(box!.y, `${label} top`).toBeGreaterThanOrEqual(-0.5);
  expect(box!.x + box!.width, `${label} right`).toBeLessThanOrEqual(viewport!.width + 0.5);
  expect(box!.y + box!.height, `${label} bottom`).toBeLessThanOrEqual(viewport!.height + 0.5);
}

/** The app shell never scrolls the document; page panes scroll inside it. */
async function assertWindowLocked(page: Page, label: string): Promise<void> {
  const metrics = await page.evaluate(() => ({
    doc: document.documentElement.scrollHeight,
    body: document.body.scrollHeight,
    inner: window.innerHeight,
  }));
  expect(metrics.doc, `${label} documentElement.scrollHeight <= innerHeight`).toBeLessThanOrEqual(
    metrics.inner + 1,
  );
  expect(metrics.body, `${label} body.scrollHeight <= innerHeight`).toBeLessThanOrEqual(
    metrics.inner + 1,
  );
  const scrollY = await page.evaluate(() => {
    window.scrollTo(0, 500);
    return window.scrollY;
  });
  expect(scrollY, `${label} window.scrollY stays 0`).toBe(0);
  const topbar = await page.locator(".topbar").boundingBox();
  expect(topbar, `${label} topbar`).not.toBeNull();
  expect(Math.abs(topbar!.y), `${label} topbar stays at the top`).toBeLessThanOrEqual(1);
}

async function waitSettled(page: Page): Promise<void> {
  await page.waitForLoadState("networkidle");
  await expect(page.getByTestId("loading-state")).toHaveCount(0);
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

test("UI-pass: sidebar, compact empty states, hidden identifiers and copy-on-click", async ({
  page,
  context,
}) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(`pageerror: ${error.message}`));
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(`console.error: ${message.text()}`);
    }
  });
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.setViewportSize({ width: 1440, height: 900 });

  await test.step("Sidebar has four groups and 14 links; phones use an accessible off-canvas menu", async () => {
    await page.goto("/run");
    const nav = page.getByRole("navigation", { name: "Основная навигация" });
    await expect(nav).toBeVisible();
    await expect(nav.locator("section.nav-group")).toHaveCount(4);
    await expect(nav.locator("a.nav-item")).toHaveCount(14);
    for (const group of ["Работа", "Расследование", "Клиенты", "Агенты"]) {
      await expect(
        nav.getByRole("heading", { name: group, level: 2 }),
      ).toBeVisible();
    }
    await expect(nav).not.toContainText("Обзор работы");
    await expect(nav).not.toContainText("not in M1");
    await expect(page.locator('[href="/ops"]')).toHaveCount(0);
    await expect(page.locator(".nav-badge")).toHaveCount(0);
    await expect(nav.getByRole("link", { name: "Ревью анализа" })).toHaveAttribute(
      "href",
      "/reviews",
    );
    await expect(nav.getByRole("link", { name: "Ревью охоты" })).toHaveAttribute(
      "href",
      "/hunt-reviews",
    );
    await expect(page.getByTestId("mobile-nav-toggle")).toBeHidden();
    await page.screenshot({ path: path.join(SHOTS, "after-sidebar-1440.png") });

    await page.setViewportSize({ width: 360, height: 800 });
    await page.goto("/run");
    await waitSettled(page);
    const menu = page.getByTestId("mobile-nav-toggle");
    await expect(menu).toBeVisible();
    await expect(menu).toHaveAttribute("aria-expanded", "false");
    await expect(menu).toHaveAttribute("aria-controls", "mobile-nav");
    await expect(menu).toHaveAttribute("aria-label", "Открыть меню");
    await expect(nav).toBeHidden();
    await assertNoHorizontalOverflow(page, "mobile shell closed");
    await assertWindowLocked(page, "mobile run default");

    await menu.click();
    await expect(menu).toHaveAttribute("aria-expanded", "true");
    await expect(menu).toHaveAttribute("aria-label", "Закрыть меню");
    await expect(nav).toBeVisible();
    await expect(nav.locator("section.nav-group")).toHaveCount(4);
    await expect(nav.locator("a.nav-item")).toHaveCount(14);
    await assertNoHorizontalOverflow(page, "mobile nav open");
    await page.screenshot({ path: path.join(SHOTS, "after-sidebar-360.png") });

    await page.keyboard.press("Escape");
    await expect(menu).toHaveAttribute("aria-expanded", "false");
    await expect(nav).toBeHidden();

    await menu.click();
    await expect(nav).toBeVisible();
    await nav.getByRole("link", { name: "Отчёты" }).click();
    await expect(page).toHaveURL(/\/reports$/);
    await expect(nav).toBeHidden();
    await expect(menu).toHaveAttribute("aria-expanded", "false");
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  await test.step("Desktop shell never scrolls the window; only inner panes scroll (P2-1)", async () => {
    for (const route of [
      "/copilot",
      "/intelligence",
      "/run",
      "/hunt-reviews",
      "/agents",
      "/agents-registry",
      "/organizations",
      "/sessions",
      "/reports",
    ]) {
      await page.goto(route);
      await expect(page.locator(".topbar")).toBeVisible();
      await page.waitForLoadState("networkidle");
      await assertWindowLocked(page, `desktop ${route}`);
      await expect(page.locator(".sidebar")).toBeVisible();
      const sidebar = await page.locator(".sidebar").boundingBox();
      expect(sidebar, `desktop ${route} sidebar`).not.toBeNull();
      expect(sidebar!.y, `desktop ${route} sidebar top`).toBeGreaterThanOrEqual(-0.5);
    }
  });

  await test.step("Light is the default; the topbar toggle switches to dark, persists, and returns to light", async () => {
    await page.goto("/intelligence");
    const html = page.locator("html");
    const toggle = page.getByTestId("theme-toggle");
    await expect(toggle).toBeVisible();
    await expect(html).not.toHaveAttribute("data-theme", "dark");
    await expect(toggle).toHaveAttribute("aria-pressed", "false");
    await expect(toggle).toHaveAttribute("aria-label", "Тёмная тема");
    const lightBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(lightBg).toBe("rgb(247, 247, 248)");
    await toggle.click();
    await expect(html).toHaveAttribute("data-theme", "dark");
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expect(toggle).toHaveAttribute("aria-label", "Светлая тема");
    expect(await page.evaluate(() => localStorage.getItem("cyberjab.theme"))).toBe("dark");
    const darkBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(darkBg).toBe("rgb(16, 17, 20)");
    await page.reload();
    await expect(html).toHaveAttribute("data-theme", "dark");
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expect(toggle).toHaveAttribute("aria-label", "Светлая тема");
    await waitSettled(page);
    await page.screenshot({ path: path.join(SHOTS, "after-theme-dark-1440.png") });
    await toggle.click();
    await expect(html).not.toHaveAttribute("data-theme", "dark");
    await expect(toggle).toHaveAttribute("aria-pressed", "false");
    await expect(toggle).toHaveAttribute("aria-label", "Тёмная тема");
    expect(await page.evaluate(() => localStorage.getItem("cyberjab.theme"))).toBe("light");
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe(
      "rgb(247, 247, 248)",
    );
  });

  await test.step("Home redirects to /intelligence and shows calm light report cards at 1440/360", async () => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/intelligence$/);
    const heading = page.getByRole("heading", { name: "Разведка", level: 1 });
    await expect(heading).toBeVisible();
    const list = page.getByTestId("intel-list");
    await expect(list).toBeVisible();
    const cards = list.getByTestId("intel-card");
    await expect(cards.first()).toBeVisible();
    const firstCard = cards.first();
    // UI-pass v2: a dense table row with an installed UI Stacks Badge + StatusIcon,
    // not the old hand-built .pill card chip.
    await expect(firstCard.locator(".pill")).toHaveCount(0);
    const statusBadge = firstCard.locator("span.rounded-full").first();
    await expect(statusBadge).toBeVisible();
    await expect(statusBadge).toContainText(/Соответствие|Неизвестно|Не соответствует/);
    const badgeStyle = await statusBadge.evaluate((element) => {
      const style = getComputedStyle(element);
      return { radius: style.borderRadius };
    });
    expect(badgeStyle.radius).toBe("9999px");
    await expect(firstCard.locator("svg").first()).toBeVisible();
    await waitSettled(page);
    await assertWindowLocked(page, "home 1440");
    await page.screenshot({ path: path.join(SHOTS, "after-home-1440.png") });

    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(heading).toBeVisible();
    await expect(list).toBeVisible();
    await expect(cards.first()).toBeVisible();
    await waitSettled(page);
    await assertWindowLocked(page, "home 360");
    await assertNoHorizontalOverflow(page, "intelligence home 360");
    const headingBox = await heading.boundingBox();
    expect(headingBox, "home h1").not.toBeNull();
    expect(headingBox!.y, "home h1 top <= 200").toBeLessThanOrEqual(200);
    const cardBox = await firstCard.boundingBox();
    expect(cardBox, "home first card in first screen").not.toBeNull();
    expect(cardBox!.y, "home first card top <= 360").toBeLessThanOrEqual(360);
    await expect(page.getByTestId("mobile-nav-toggle")).toBeVisible();
    await page.screenshot({ path: path.join(SHOTS, "after-home-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  await test.step("Run and Copilot empty states are short with chips; Hunt review and Reports render their lists", async () => {
    await page.goto("/run");
    // The selected organization already has runs from earlier specs, so the page
    // renders the "no run selected" empty state, not the runs-list one.
    const runEmpty = page
      .getByTestId("hunt-run-page")
      .getByTestId("empty-state")
      .filter({ hasText: "Выберите run или запустите новый" });
    await expect(runEmpty).toContainText("выберите run · запустите run");
    await expect(page.locator(".state__chips button, .state__chips [role=button]")).toHaveCount(0);
    await waitSettled(page);
    await page.screenshot({ path: path.join(SHOTS, "after-run-empty-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(runEmpty).toBeVisible();
    await waitSettled(page);
    await assertWindowLocked(page, "run empty 360");
    await assertNoHorizontalOverflow(page, "run empty 360");
    await assertLocatorInViewport(runEmpty, "run empty state 360");
    await assertLocatorInViewport(page.getByTestId("harness-start-run"), "run start button 360");
    const runH1 = await page.getByRole("heading", { name: "Run охоты", level: 1 }).boundingBox();
    expect(runH1!.y, "run h1 top <= 200").toBeLessThanOrEqual(200);
    await page.screenshot({ path: path.join(SHOTS, "after-run-empty-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/copilot");
    const copilotEmpty = page.getByTestId("copilot-empty").getByTestId("empty-state");
    await expect(copilotEmpty).toContainText("Начните диалог");
    await expect(copilotEmpty.locator(".state__chips li")).toHaveText([
      "relevance",
      "поля",
      "AQL",
    ]);
    await expect(page.getByTestId("copilot-composer-hint").locator("li")).toHaveText([
      "relevance",
      "поля",
      "AQL",
      "гипотеза",
      "статус run",
    ]);
    await waitSettled(page);
    await page.screenshot({ path: path.join(SHOTS, "after-copilot-empty-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(copilotEmpty).toBeVisible();
    await waitSettled(page);
    await assertWindowLocked(page, "copilot empty 360");
    await assertNoHorizontalOverflow(page, "copilot empty 360");
    await assertLocatorInViewport(copilotEmpty, "copilot empty state 360");
    await assertLocatorInViewport(page.getByTestId("copilot-composer"), "copilot composer 360");
    const copilotH1 = await page.getByRole("heading", { name: "Copilot", level: 1 }).boundingBox();
    expect(copilotH1!.y, "copilot h1 top <= 200").toBeLessThanOrEqual(200);
    await page.screenshot({ path: path.join(SHOTS, "after-copilot-empty-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/hunt-reviews");
    await expect(page.getByRole("heading", { name: "Ревью охоты", level: 1 })).toBeVisible();
    // Earlier harness specs leave PROPOSED cards in this tenant, so the queue
    // renders its list rather than the empty state.
    await expect(page.getByTestId("hunt-review-queue")).toBeVisible();
    await expect(page.getByTestId("hunt-review-item").first()).toBeVisible();
    await expect(page.getByTestId("loading-state")).toHaveCount(0);
    await waitSettled(page);
    await page.screenshot({ path: path.join(SHOTS, "after-hunt-review-queue-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(page.getByTestId("hunt-review-item").first()).toBeVisible();
    await expect(page.getByTestId("loading-state")).toHaveCount(0);
    await assertWindowLocked(page, "hunt review queue 360");
    await assertNoHorizontalOverflow(page, "hunt review queue 360");
    await assertLocatorInViewport(
      page.getByTestId("hunt-review-item").first(),
      "hunt review item 360",
    );
    const huntH1 = await page
      .getByRole("heading", { name: "Ревью охоты", level: 1 })
      .boundingBox();
    expect(huntH1!.y, "hunt review h1 top <= 200").toBeLessThanOrEqual(200);
    await page.screenshot({ path: path.join(SHOTS, "after-hunt-review-queue-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/reports");
    // Deliverables from earlier specs are in tenant scope, so the page renders
    // the product list rather than the empty state.
    await expect(page.getByTestId("product-list")).toBeVisible();
    await expect(page.getByTestId("product-card").first()).toBeVisible();
    await waitSettled(page);
    await page.screenshot({ path: path.join(SHOTS, "after-reports-list-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(page.getByTestId("product-card").first()).toBeVisible();
    await waitSettled(page);
    await assertWindowLocked(page, "reports list 360");
    await assertNoHorizontalOverflow(page, "reports list 360");
    const reportsCardBox = await page.getByTestId("product-card").first().boundingBox();
    expect(reportsCardBox, "reports first card").not.toBeNull();
    expect(reportsCardBox!.y, "reports first card top").toBeGreaterThanOrEqual(-0.5);
    expect(reportsCardBox!.y, "reports first card top in view").toBeLessThanOrEqual(800);
    await page.screenshot({ path: path.join(SHOTS, "after-reports-list-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  await test.step("Organizations and Sessions hide UUIDs; ID opens by keyboard and copies on click", async () => {
    await page.goto("/organizations");
    await expect(
      page.getByRole("heading", { name: "Организации", level: 1 }),
    ).toBeVisible();
    const orgId = await page.getByTestId("org-selector").inputValue();
    expect(orgId).toMatch(UUID_RE);
    const orgMainText = await page.locator("main").innerText();
    expect(orgMainText).not.toMatch(UUID_RE);
    expect(orgMainText).not.toMatch(DIGEST_RE);
    const orgDetails = page.locator(".org-detail .tech-details").first();
    await expect(orgDetails).not.toHaveAttribute("open", "");
    await expect(orgDetails).not.toContainText(orgId);
    await orgDetails.locator(":scope > summary").focus();
    await page.keyboard.press("Enter");
    await expect(orgDetails).toHaveAttribute("open", "");
    await expect(orgDetails.getByText(`ID ${orgId.slice(0, 8)}…`)).toBeVisible();
    await expect(orgDetails.locator(`[title="${orgId}"]`)).toHaveCount(1);
    await orgDetails.getByRole("button", { name: "Скопировать ID организации" }).click();
    await expect(orgDetails.getByRole("status")).toContainText("Скопировано");
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(orgId);
    await page.screenshot({ path: path.join(SHOTS, "after-organizations-id-open-1440.png") });

    await page.goto("/sessions");
    await expect(page.getByTestId("sessions-page")).toBeVisible();
    const sessionsMainText = await page.locator("main").innerText();
    expect(sessionsMainText).not.toMatch(UUID_RE);
    expect(sessionsMainText).not.toMatch(DIGEST_RE);
    const sessionsEmpty = page.getByTestId("sessions-page").getByTestId("empty-state");
    if ((await sessionsEmpty.count()) > 0) {
      await expect(sessionsEmpty).toContainText("Сессий пока нет");
      await expect(sessionsEmpty.locator(".state__chips li")).toHaveText([
        "агенты",
        "тестовый запуск",
      ]);
    }
  });

  expect(errors).toEqual([]);
});
