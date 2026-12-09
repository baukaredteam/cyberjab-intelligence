import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ExportPanel } from "./ExportPanel";

const PRODUCT_ID = "00000000-0000-4000-8000-000000000001";
const REVISION_ID = "00000000-0000-4000-8000-000000000002";

function render(): string {
  return renderToStaticMarkup(
    <ExportPanel productId={PRODUCT_ID} revisionId={REVISION_ID} />,
  );
}

describe("ExportPanel", () => {
  it("offers an explicit download with md and json formats", () => {
    const html = render();
    expect(html).toContain('data-testid="export-panel"');
    expect(html).toContain('data-testid="export-format"');
    expect(html).toContain('data-testid="export-create"');
    expect(html).toContain("Скачать экспорт");
    expect(html).toContain("Markdown");
    expect(html).toContain("JSON");
    expect(html).not.toContain('data-testid="export-status"');
    expect(html).not.toContain('data-testid="export-error"');
  });

  it("has no send, notify or delivery control", () => {
    const html = render();
    expect(html).not.toMatch(/отправ|send|notify|deliver/i);
  });
});
