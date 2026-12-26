import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { ExportPanel, exportErrorMessage, ExportPanelView } from "./ExportPanel";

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

  it("shows export errors with readable text and keeps the code", () => {
    const html = renderToStaticMarkup(
      <ExportPanelView
        productId={PRODUCT_ID}
        format="md"
        state={{
          status: "error",
          message: exportErrorMessage(409, {
            code: "CONFLICT",
            message: "PROVENANCE_MISMATCH",
          }),
        }}
        onFormatChange={vi.fn()}
        onCreate={vi.fn()}
      />,
    );
    expect(html).toContain('data-testid="export-error"');
    expect(html).toContain("Провенанс не подтверждён (PROVENANCE_MISMATCH)");
  });
});

describe("exportErrorMessage", () => {
  it.each([
    [
      403,
      { code: "FORBIDDEN", message: "Forbidden" },
      "Экспорт доступен только второму человеку (FORBIDDEN)",
    ],
    [
      404,
      { code: "NOT_FOUND", message: "Product not found" },
      "Продукт, ревизия или экспорт не найдены (NOT_FOUND)",
    ],
    [
      409,
      { code: "CONFLICT", message: "PROVENANCE_MISMATCH" },
      "Провенанс не подтверждён (PROVENANCE_MISMATCH)",
    ],
    [
      409,
      { code: "CONFLICT", message: "NOT_APPROVED" },
      "Экспорт не одобрен (NOT_APPROVED)",
    ],
    [
      409,
      { code: "CONFLICT", message: "STALE_REVISION" },
      "Ревизия устарела (STALE_REVISION)",
    ],
  ])("formats %i %j", (status, body, expected) => {
    expect(exportErrorMessage(status, body)).toBe(expected);
  });

  it("maps 403 and 404 even without a server body", () => {
    expect(exportErrorMessage(403, null)).toBe(
      "Экспорт доступен только второму человеку (FORBIDDEN)",
    );
    expect(exportErrorMessage(404, null)).toBe(
      "Продукт, ревизия или экспорт не найдены (NOT_FOUND)",
    );
  });

  it("appends correlation ids and falls back to a generic export error", () => {
    expect(
      exportErrorMessage(409, {
        code: "CONFLICT",
        message: "STALE_REVISION",
        correlation_id: "cid-x",
      }),
    ).toBe("Ревизия устарела (STALE_REVISION) · cid-x");
    expect(
      exportErrorMessage(403, {
        code: "FORBIDDEN",
        message: "Forbidden",
        correlation_id: "cid-403",
      }),
    ).toBe("Экспорт доступен только второму человеку (FORBIDDEN) · cid-403");
    expect(exportErrorMessage(500, null)).toBe("Ошибка экспорта");
    expect(exportErrorMessage(500, { code: "INTERNAL", message: "Internal server error" })).toBe(
      "Internal server error (INTERNAL)",
    );
  });
});
