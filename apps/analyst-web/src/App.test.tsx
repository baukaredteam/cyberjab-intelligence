import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { App, NAV_GROUPS, NAV_ITEMS } from "./App";
import { WorkspaceProvider } from "./workspace";

function renderShell(entry = "/intelligence"): string {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderToStaticMarkup(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[entry]}>
        <WorkspaceProvider>
          <App />
        </WorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const EXPECTED_NAV: readonly (readonly [string, readonly (readonly [string, string])[]])[] = [
  [
    "Работа",
    [
      ["Copilot", "/copilot"],
      ["Разведка", "/intelligence"],
      ["Лента фидов", "/feed"],
    ],
  ],
  [
    "Расследование",
    [
      ["Гипотезы", "/hypotheses"],
      ["Ревью анализа", "/reviews"],
      ["Гипотезы охоты", "/hunt-hypotheses"],
      ["Ревью охоты", "/hunt-reviews"],
      ["Run охоты", "/run"],
    ],
  ],
  [
    "Клиенты",
    [
      ["Организации", "/organizations"],
      ["Онбординг логов", "/onboarding"],
      ["Отчёты", "/reports"],
    ],
  ],
  [
    "Агенты",
    [
      ["Agent Studio", "/agents"],
      ["Агенты", "/agents-registry"],
      ["Мультиагентная генерация", "/multiagent"],
      ["Сессии", "/sessions"],
    ],
  ],
];

describe("App shell", () => {
  it("groups the 15 navigation routes into four semantic sections", () => {
    expect(NAV_GROUPS).toHaveLength(4);
    expect(NAV_GROUPS.map((group) => group.label)).toEqual(
      EXPECTED_NAV.map(([label]) => label),
    );
    expect(NAV_ITEMS).toHaveLength(15);
    EXPECTED_NAV.forEach(([label, items], index) => {
      const group = NAV_GROUPS[index]!;
      expect(group.label).toBe(label);
      expect(group.items).toEqual(items.map(([itemLabel, path]) => ({ label: itemLabel, path })));
    });
  });

  it("hides the disabled overview item and nav badges from the DOM", () => {
    const html = renderShell();
    expect(NAV_ITEMS).toHaveLength(15);
    expect(NAV_ITEMS[0]?.label).toBe("Copilot");
    expect(NAV_ITEMS[0]?.path).toBe("/copilot");
    expect(NAV_ITEMS[1]?.path).toBe("/intelligence");
    expect(html).not.toContain("/ops");
    expect(html).not.toContain("Обзор работы");
    expect(html).not.toContain("not in M1");
    expect(html).not.toContain("nav-badge");
  });

  it("renders every group label and every route link inside the main navigation", () => {
    const html = renderShell();
    expect(html).toContain('aria-label="Основная навигация"');
    for (const [label, items] of EXPECTED_NAV) {
      expect(html).toContain(label);
      for (const [itemLabel, path] of items) {
        expect(html).toContain(itemLabel);
        expect(html).toContain(`href="${path}"`);
      }
    }
    expect(html.match(/class="nav-item/g)).toHaveLength(15);
    expect(html.match(/class="nav-group"/g)).toHaveLength(4);
    expect(html).not.toContain("nav-item--disabled");
  });

  it("renders the development identity switcher and the organization selector", () => {
    const html = renderShell();
    expect(html).toContain('data-testid="auth-switch-analyst"');
    expect(html).toContain('data-testid="auth-switch-reviewer"');
    expect(html).toContain('data-testid="auth-switch-limited"');
    expect(html).toContain('data-testid="auth-switch-steward"');
    expect(html).toContain('data-testid="org-selector"');
  });

  it.each([
    ["/copilot", "copilot-page"],
    ["/copilot/11111111-1111-1111-1111-111111111111", "copilot-page"],
    ["/feed", "feed-triage-panel"],
    ["/onboarding", "field-onboarding-panel"],
    ["/onboarding", "hunt-log-onboarding"],
    ["/agents", "agent-studio-panel"],
    ["/agents-registry", "agents-page"],
    ["/multiagent", "multiagent-page"],
    ["/sessions", "sessions-page"],
    ["/hunt-hypotheses", "hunt-hypothesis-page"],
    ["/hunt-reviews", "hunt-review-queue-page"],
    ["/run", "hunt-run-page"],
  ])("mounts the route %s", (entry, testId) => {
    expect(renderShell(entry)).toContain(`data-testid="${testId}"`);
  });
});
