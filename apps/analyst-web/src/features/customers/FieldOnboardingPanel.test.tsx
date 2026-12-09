import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  FieldOnboardingView,
  type FieldOnboardingViewProps,
} from "./FieldOnboardingPanel";

const SUGGESTION = {
  id: "suggestion-1",
  sourceCategory: "firewall",
  product: "edge-firewall",
  rationale: "key=value log with addresses",
  status: "PROPOSED",
  fields: [
    {
      name: "srcip",
      type: "ip" as const,
      examples: ["192.0.2.10"],
      aliases: ["source_ip"],
      pii: false,
    },
    {
      name: "user_name",
      type: "keyword" as const,
      examples: ["alice"],
      aliases: [],
      pii: true,
    },
  ],
};

const PREVIEW = [
  { field: "srcip", op: "added" as const, before: null, after: "ip" },
];

function render(overrides: Partial<FieldOnboardingViewProps> = {}): string {
  const props: FieldOnboardingViewProps = {
    suggestion: SUGGESTION,
    preview: PREVIEW,
    canDecide: true,
    busy: false,
    notice: null,
    inputName: "srcip",
    inputExample: "192.0.2.10",
    onInputName: () => undefined,
    onInputExample: () => undefined,
    canAnalyze: true,
    onAnalyze: () => undefined,
    onDecide: () => undefined,
    ...overrides,
  };
  return renderToStaticMarkup(<FieldOnboardingView {...props} />);
}

describe("FieldOnboardingView", () => {
  it("shows the suggested fields with type, examples and PII flags", () => {
    const html = render();
    expect(html).toContain("firewall");
    expect(html).toContain("srcip");
    expect(html).toContain("192.0.2.10");
    expect(html).toContain("поле"); // table header "Поле"
  });

  it("shows the revision preview before any decision", () => {
    expect(render()).toContain("Превью ревизии");
    expect(render()).toContain("added");
  });

  it("keeps the approve action behind the reviewer gate", () => {
    expect(render({ canDecide: true })).toContain('data-testid="onboarding-accept"');
    const analystHtml = render({ canDecide: false });
    expect(analystHtml).not.toContain('data-testid="onboarding-accept"');
    expect(analystHtml).toContain("одобрение человека");
  });

  it("starts without a suggestion until the upload is analysed", () => {
    const html = render({ suggestion: null, preview: [] });
    expect(html).toContain("Предложения ещё нет");
    expect(html).not.toContain('data-testid="onboarding-field"');
  });

  it("disables the analyse action while a request is running", () => {
    const html = render({ busy: true });
    expect(html).toContain('data-testid="onboarding-analyze"');
    expect(html).toContain("disabled");
  });
});
