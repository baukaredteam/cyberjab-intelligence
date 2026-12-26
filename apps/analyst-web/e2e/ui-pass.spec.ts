import fs from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { ensureArtifacts, repoRoot } from "./support/env";
import { startAll, stopAll } from "./support/servers";

const SHOTS = path.join(repoRoot, "docs", "evidence", "ui-pass");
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
    await page.screenshot({ path: path.join(SHOTS, "after-sidebar-360.png"), fullPage: true });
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
    await assertNoHorizontalOverflow(page, "run empty 360");
    await page.screenshot({
      path: path.join(SHOTS, "after-run-empty-360.png"),
      fullPage: true,
    });
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto("/copilot");
    const copilotEmpty = page.getByTestId("copilot-empty").getByTestId("empty-state");
    await expect(copilotEmpty).toContainText("Начните диалог");
    await expect(copilotEmpty.locator(".state__chips li")).toHaveText([
      "relevance",
      "поля",
      "AQL",
      "гипотеза",
    ]);
    await expect(page.getByTestId("copilot-composer-hint").locator("li")).toHaveText([
      "relevance",
      "поля",
      "AQL",
      "гипотеза",
      "статус run",
    ]);
    await page.screenshot({ path: path.join(SHOTS, "after-copilot-empty-1440.png") });

    await page.goto("/hunt-reviews");
    await expect(page.getByRole("heading", { name: "Ревью охоты", level: 1 })).toBeVisible();
    const huntEmpty = page.getByTestId("hunt-review-empty").getByTestId("empty-state");
    await expect(huntEmpty).toContainText("Очередь пуста");
    await expect(huntEmpty.locator(".state__chips li")).toHaveText([
      "проверка цитат",
      "ревью H1",
    ]);
    await page.screenshot({ path: path.join(SHOTS, "after-hunt-review-empty-1440.png") });
    await page.setViewportSize({ width: 360, height: 800 });
    await page.reload();
    await assertNoHorizontalOverflow(page, "hunt review empty 360");
    await page.screenshot({
      path: path.join(SHOTS, "after-hunt-review-empty-360.png"),
      fullPage: true,
    });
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
    await assertNoHorizontalOverflow(page, "reports empty 360");
    await page.screenshot({
      path: path.join(SHOTS, "after-reports-empty-360.png"),
      fullPage: true,
    });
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
