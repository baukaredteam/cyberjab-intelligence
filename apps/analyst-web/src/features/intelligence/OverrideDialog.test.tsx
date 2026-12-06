import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { canSubmitOverride, OverrideDialog } from "./OverrideDialog";

function render(props: Parameters<typeof OverrideDialog>[0]): string {
  return renderToStaticMarkup(<OverrideDialog {...props} />);
}

describe("OverrideDialog", () => {
  it("renders nothing while closed", () => {
    const html = render({
      open: false,
      currentOutcome: "MATCH",
      stale: false,
      busy: false,
      onCancel: () => undefined,
      onSubmit: () => undefined,
    });
    expect(html).toBe("");
  });

  it("offers the three outcomes and a required rationale", () => {
    const html = render({
      open: true,
      currentOutcome: "NO_MATCH",
      stale: false,
      busy: false,
      onCancel: () => undefined,
      onSubmit: () => undefined,
    });
    expect(html).toContain("Решение человека");
    expect(html).toContain("Соответствие");
    expect(html).toContain("Не соответствует");
    expect(html).toContain("Неизвестно");
    expect(html).toContain("override-rationale");
    expect(html).toContain("disabled");
  });

  it("asks for a new confirmation when the context changed", () => {
    const html = render({
      open: true,
      currentOutcome: "MATCH",
      stale: true,
      busy: false,
      onCancel: () => undefined,
      onSubmit: () => undefined,
    });
    expect(html).toContain("Подтвердите решение заново");
    expect(html).toContain("override-stale");
  });

  it("keeps the action disabled while a decision is being saved", () => {
    const html = render({
      open: true,
      currentOutcome: "MATCH",
      stale: false,
      busy: true,
      onCancel: () => undefined,
      onSubmit: () => undefined,
    });
    expect(html).toContain("Сохранение…");
    expect(html).toContain("disabled");
  });
});

describe("canSubmitOverride", () => {
  it("rejects a blank rationale", () => {
    expect(canSubmitOverride("")).toBe(false);
    expect(canSubmitOverride("   ")).toBe(false);
    expect(canSubmitOverride("\n\t ")).toBe(false);
  });

  it("accepts a visible rationale", () => {
    expect(canSubmitOverride("Customer confirmed the platform is retired.")).toBe(true);
  });
});
