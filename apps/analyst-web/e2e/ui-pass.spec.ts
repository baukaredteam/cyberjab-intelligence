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

async function assertLocatorInViewport(page: Page, locator: Locator, label: string): Promise<void> {
  await locator.scrollIntoViewIfNeeded();
  const box = await locator.boundingBox();
  const viewport = page.viewportSize();
  expect(box, label).not.toBeNull();
  expect(viewport, label).not.toBeNull();
  expect(box!.x, `${label} left`).toBeGreaterThanOrEqual(-0.5);
  expect(box!.y, `${label} top`).toBeGreaterThanOrEqual(-0.5);
  expect(box!.x + box!.width, `${label} right`).toBeLessThanOrEqual(viewport!.width + 0.5);
  expect(box!.y + box!.height, `${label} bottom`).toBeLessThanOrEqual(viewport!.height + 0.5);
}

async function hideSidebarForMobileFold(page: Page): Promise<void> {
  // On 360px the navigation stacks above the sheet; collapse it for the
  // evidence frame so the empty state fills the 360x800 viewport.
  await page.locator(".sidebar").evaluate((element) => {
    (element as HTMLElement).style.display = "none";
  });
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

  await test.step("Sidebar has four groups, 14 links and no ops item at 1440/360", async () => {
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
    await page.screenshot({ path: path.join(SHOTS, "after-sidebar-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(nav).toBeVisible();
    await assertNoHorizontalOverflow(page, "sidebar 360");
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: path.join(SHOTS, "after-sidebar-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });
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
    expect(await page.evaluate(() => localStorage.getItem("cyberjab.theme"))).toBe("dark");
    const darkBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(darkBg).toBe("rgb(16, 17, 20)");
    await page.reload();
    await expect(html).toHaveAttribute("data-theme", "dark");
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await page.waitForLoadState("networkidle");
    await expect(page.getByTestId("loading-state")).toHaveCount(0);
    await page.screenshot({ path: path.join(SHOTS, "after-theme-dark-1440.png") });
    await toggle.click();
    await expect(html).not.toHaveAttribute("data-theme", "dark");
    await expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(await page.evaluate(() => localStorage.getItem("cyberjab.theme"))).toBe("light");
    expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).toBe(
      "rgb(247, 247, 248)",
    );
  });

  await test.step("Home redirects to /intelligence and shows calm light report cards at 1440/360", async () => {
    await page.goto("/");
    await expect(page).toHaveURL(/\/intelligence$/);
    const list = page.getByTestId("intel-list");
    await expect(list).toBeVisible();
    const cards = list.getByTestId("intel-card");
    await expect(cards.first()).toBeVisible();
    const firstCard = cards.first();
    await expect(firstCard.locator(".pill")).toHaveCount(1);
    const pillStyle = await firstCard.locator(".pill").evaluate((element) => {
      const style = getComputedStyle(element);
      return { bg: style.backgroundColor, radius: style.borderRadius };
    });
    expect(pillStyle.bg).toBe("rgba(0, 0, 0, 0)");
    expect(pillStyle.radius).toBe("0px");
    await expect(page.locator(".pill .status-dot, .pill")).not.toHaveCount(0);
    await page.screenshot({ path: path.join(SHOTS, "after-home-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(list).toBeVisible();
    await expect(cards.first()).toBeVisible();
    await assertNoHorizontalOverflow(page, "intelligence home 360");
    await hideSidebarForMobileFold(page);
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: path.join(SHOTS, "after-home-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  await test.step("Run, Copilot, Hunt review and Reports empty states are short with chips", async () => {
    await page.goto("/run");
    const runEmpty = page.getByTestId("hunt-run-page").getByTestId("empty-state").first();
    await expect(runEmpty).toContainText("Запусков пока нет");
    await expect(runEmpty.locator(".state__chips li")).toHaveText([
      "выберите отчёт",
      "запустите run",
      "ревью H1",
    ]);
    await expect(page.locator(".state__chips button, .state__chips [role=button]")).toHaveCount(0);
    await page.screenshot({ path: path.join(SHOTS, "after-run-empty-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(runEmpty).toBeVisible();
    await assertNoHorizontalOverflow(page, "run empty 360");
    await hideSidebarForMobileFold(page);
    await assertLocatorInViewport(page, runEmpty, "run empty state 360");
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
    await page.screenshot({ path: path.join(SHOTS, "after-copilot-empty-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(copilotEmpty).toBeVisible();
    await assertNoHorizontalOverflow(page, "copilot empty 360");
    await hideSidebarForMobileFold(page);
    await assertLocatorInViewport(page, copilotEmpty, "copilot empty state 360");
    await page.screenshot({ path: path.join(SHOTS, "after-copilot-empty-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/hunt-reviews");
    await expect(page.getByRole("heading", { name: "Ревью охоты", level: 1 })).toBeVisible();
    const huntEmpty = page.getByTestId("hunt-review-empty").getByTestId("empty-state");
    await expect(huntEmpty).toContainText("Очередь пуста");
    await expect(page.getByTestId("hunt-review-empty").getByTestId("loading-state")).toHaveCount(0);
    await expect(huntEmpty.locator(".state__chips li")).toHaveText([
      "проверка цитат",
      "ревью H1",
    ]);
    await page.screenshot({ path: path.join(SHOTS, "after-hunt-review-empty-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(huntEmpty).toContainText("Очередь пуста");
    await expect(huntEmpty).toBeVisible();
    await expect(page.getByTestId("loading-state")).toHaveCount(0);
    await assertNoHorizontalOverflow(page, "hunt review empty 360");
    await hideSidebarForMobileFold(page);
    await assertLocatorInViewport(page, huntEmpty, "hunt review empty state 360");
    await page.screenshot({ path: path.join(SHOTS, "after-hunt-review-empty-360.png") });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/reports");
    const reportsEmpty = page.getByTestId("empty-state");
    await expect(reportsEmpty).toContainText("Отчётов пока нет");
    await expect(reportsEmpty.locator(".state__chips li")).toHaveText([
      "гипотеза",
      "уведомление",
      "HUNT_REPORT",
    ]);
    await page.screenshot({ path: path.join(SHOTS, "after-reports-empty-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await expect(reportsEmpty).toContainText("Отчётов пока нет");
    await assertNoHorizontalOverflow(page, "reports empty 360");
    await hideSidebarForMobileFold(page);
    await assertLocatorInViewport(page, reportsEmpty, "reports empty state 360");
    await page.screenshot({ path: path.join(SHOTS, "after-reports-empty-360.png") });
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
