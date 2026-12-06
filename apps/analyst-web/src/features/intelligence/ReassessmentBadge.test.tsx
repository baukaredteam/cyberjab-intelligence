import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { ReassessmentBadge } from "./ReassessmentBadge";

function render(props: Parameters<typeof ReassessmentBadge>[0]): string {
  return renderToStaticMarkup(<ReassessmentBadge {...props} />);
}

describe("ReassessmentBadge", () => {
  it("shows the explicit reassessment notice and action", () => {
    const html = render({
      required: true,
      revisionNo: 3,
      canReassess: true,
      busy: false,
      onReassess: () => undefined,
    });
    expect(html).toContain("Требуется переоценка");
    expect(html).toContain("только после явного пересчёта");
    expect(html).toContain("Переоценить ревизию 3");
  });

  it("renders nothing when the context is unchanged", () => {
    const html = render({
      required: false,
      revisionNo: 3,
      canReassess: true,
      busy: false,
      onReassess: () => undefined,
    });
    expect(html).toBe("");
  });

  it("hides the action from a caller who cannot reassess", () => {
    const html = render({
      required: true,
      revisionNo: 4,
      canReassess: false,
      busy: false,
      onReassess: () => undefined,
    });
    expect(html).toContain("Требуется переоценка");
    expect(html).toContain("Пересчёт доступен аналитику, стюарду или ревьюеру");
    expect(html).not.toContain("Переоценить ревизию");
  });

  it("explains a stale human decision", () => {
    const html = render({
      required: true,
      revisionNo: 5,
      canReassess: true,
      busy: false,
      onReassess: () => undefined,
      overrideStale: true,
    });
    expect(html).toContain("человеческое решение устарело");
    expect(html).toContain("подтвердите вывод заново");
  });

  it("disables the action while a reassessment is running", () => {
    const html = render({
      required: true,
      revisionNo: 5,
      canReassess: true,
      busy: true,
      onReassess: () => undefined,
    });
    expect(html).toContain("Пересчёт…");
    expect(html).toContain("disabled");
  });
});
