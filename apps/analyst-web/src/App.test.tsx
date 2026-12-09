import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { App, NAV_ITEMS } from "./App";
import { WorkspaceProvider } from "./workspace";

function renderShell(): string {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderToStaticMarkup(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/intelligence"]}>
        <WorkspaceProvider>
          <App />
        </WorkspaceProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("App shell", () => {
  it("shows all seven reference navigation items and marks the non-M1 ones", () => {
    const html = renderShell();
    expect(NAV_ITEMS).toHaveLength(7);
    for (const item of NAV_ITEMS) {
      expect(html).toContain(item.label);
    }
    expect(html.match(/nav-badge/g)).toHaveLength(2);
  });

  it("renders the development identity switcher and the organization selector", () => {
    const html = renderShell();
    expect(html).toContain('data-testid="auth-switch-analyst"');
    expect(html).toContain('data-testid="auth-switch-reviewer"');
    expect(html).toContain('data-testid="auth-switch-limited"');
    expect(html).toContain('data-testid="org-selector"');
  });
});
