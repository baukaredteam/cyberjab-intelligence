import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { AnalystKeyCard } from "./AnalystKeyCard";

function render(): string {
  return renderToStaticMarkup(
    <AnalystKeyCard
      customerId="11111111-1111-1111-1111-111111111111"
      devEmail="analyst@cyberjab.local"
    />,
  );
}

describe("AnalystKeyCard", () => {
  it("renders a hidden input and never a key value", () => {
    const html = render();
    expect(html).toContain('data-testid="analyst-key-card"');
    expect(html).toContain('type="password"');
    expect(html).toContain('autoComplete="off"');
    expect(html).toContain('data-testid="analyst-key-save"');
    expect(html).not.toContain("vault://");
    expect(html).not.toMatch(/sk-[A-Za-z0-9]/);
  });
});
