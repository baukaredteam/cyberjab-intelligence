import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { App, NAV_ITEMS } from "./App";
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

describe("App shell", () => {
  it("shows the reference navigation and marks the single non-M7 item", () => {
    const html = renderShell();
    expect(NAV_ITEMS).toHaveLength(14);
    for (const item of NAV_ITEMS) {
      expect(html).toContain(item.label);
    }
    expect(html.match(/nav-badge/g)).toHaveLength(1);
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
    ["/feed", "feed-triage-panel"],
    ["/onboarding", "field-onboarding-panel"],
    ["/onboarding", "hunt-log-onboarding"],
    ["/agents", "agent-studio-panel"],
    ["/agents-registry", "agents-page"],
    ["/sessions", "sessions-page"],
    ["/hunt-hypotheses", "hunt-hypothesis-page"],
    ["/hunt-reviews", "hunt-review-queue-page"],
    ["/run", "hunt-run-page"],
  ])("mounts the route %s", (entry, testId) => {
    expect(renderShell(entry)).toContain(`data-testid="${testId}"`);
  });
});
