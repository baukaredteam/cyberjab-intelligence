import { expect, test, type APIRequestContext } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { ensureArtifacts, identities } from "./support/env";
import { finalizeEvidence, runStep, screenshot } from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

const API = "/api/analyst/v1";

type Customer = { id: string; name: string };
type Definition = { id: string; name: string; status: string };

let analystCtx: APIRequestContext;
let customerId = "";
let definitionName = "";

async function json<T>(result: { status: number; body: unknown }): Promise<T> {
  expect(result.status, JSON.stringify(result.body)).toBeLessThan(400);
  return result.body as T;
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystCtx = await apiContext(identities.analyst);
  const customers = await json<Customer[]>(
    await apiCall(analystCtx, "m9-06-customers", "GET", `${API}/customers`),
  );
  customerId = customers[0]?.id ?? "";
  expect(customerId).not.toBe("");
  definitionName = `M9 UI agent ${Date.now()}`;
  const definition = await json<Definition>(
    await apiCall(analystCtx, "m9-06-definition", "POST", `${API}/customers/${customerId}/agents/definitions`, {
      name: definitionName,
      role: "intel_ingest_triager",
      systemPrompt: "Read the feed item and propose nothing on its own.",
      model: "neutral-analyst-model",
      toolAllowlist: ["read_feed_item"],
      customerScope: customerId,
      guardrails: {},
      outputSchema: { type: "object", additionalProperties: false, properties: {} },
    }),
  );
  expect(definition.status).toBe("PROPOSED");
});

test.afterAll(async () => {
  finalizeEvidence({ ticket: "M9-06", candidateId: customerId });
  await analystCtx?.dispose();
  await stopAll();
});

test("M9-06: Agents and Sessions sheets work; the raw key never appears", async ({
  page,
}) => {
  await runStep("Agents sheet shows role, enabled, model, tools and approval", async () => {
    await page.goto("/agents-registry");
    await expect(page.getByTestId("agents-page")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Агенты", level: 1 })).toBeVisible();
    await expect(page.getByTestId("analyst-key-card")).toBeVisible();
    const row = page
      .getByTestId("agent-registry-row")
      .filter({ hasText: definitionName });
    await expect(row).toBeVisible();
    await expect(row).toContainText("PROPOSED");
    await expect(row).toContainText("Триаж фидов");
    await expect(row).toContainText("модель neutral-analyst-model");
    await expect(row).toContainText("tools: read_feed_item");
    await expect(row.getByText(/включён|выключен/)).toBeVisible();
    await screenshot(page, "m9-06-agents");
  });

  await runStep("Enable/disable persists through the published toggle endpoint", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    const row = page
      .getByTestId("agent-registry-row")
      .filter({ hasText: definitionName });
    await expect(row).toBeVisible();
    const enable = row.getByRole("button", { name: "Включить" });
    const disable = row.getByRole("button", { name: "Выключить" });
    if ((await enable.count()) > 0) {
      await enable.click();
      await expect(row).toContainText("включён");
      await disable.click();
      await expect(row).toContainText("выключен");
      await enable.click();
      await expect(row).toContainText("включён");
    } else {
      await disable.click();
      await expect(row).toContainText("выключен");
      await enable.click();
      await expect(row).toContainText("включён");
    }
    await expect(page.getByTestId("agent-registry-notice")).toContainText("Агент");
    await screenshot(page, "m9-06-agents-enabled");
  });

  await runStep("Sessions sheet shows the analyst key state and a session list", async () => {
    await page.goto("/sessions");
    await expect(page.getByTestId("sessions-page")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Сессии", level: 1 })).toBeVisible();
    await expect(page.getByTestId("sessions-key")).toContainText("Ключ аналитика");
    const list = page.getByTestId("sessions-list");
    const empty = page.getByTestId("empty-state");
    await expect(list.or(empty)).toBeVisible();
    await screenshot(page, "m9-06-sessions");
  });

  await runStep("Secure card posts once and clears the raw key from the DOM", async () => {
    const raw = "sk-m9-UI-CANARY-123456";
    let requestBody = "";
    await page.route("**/api/analyst/v1/customers/*/analyst-keys", async (route) => {
      const request = route.request();
      if (request.method() !== "POST") {
        await route.continue();
        return;
      }
      requestBody = request.postData() ?? "";
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          apiKeyRef: "vault://cyberjab/customers/test/analysts/test/cloud-model-key",
          keyMask: "************",
        }),
      });
    });
    await page.goto("/agents-registry");
    const input = page.getByTestId("analyst-key-input");
    await input.fill(raw);
    await page.getByTestId("analyst-key-save").click();
    await expect(page.getByTestId("analyst-key-notice")).toContainText(
      "Значение не отображается",
    );
    await expect(input).toHaveValue("");
    await expect(page.locator("body")).not.toContainText(raw);
    expect(requestBody).toContain(raw);
    await screenshot(page, "m9-06-secure-card");
  });
});
