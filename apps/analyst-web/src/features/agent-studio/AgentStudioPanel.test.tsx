import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import {
  AgentStudioView,
  summarizeVersionDiff,
  type AgentStudioViewProps,
  type AgentVersionView,
} from "./AgentStudioPanel";

const VERSIONS: AgentVersionView[] = [
  {
    id: "definition-1",
    version: 1,
    name: "Feed triager",
    role: "intel_ingest_triager",
    model: "neutral-analyst-model",
    status: "APPROVED",
    systemPrompt: "Read the item.\nScore it.",
    toolAllowlist: ["read_feed_item"],
  },
  {
    id: "definition-1",
    version: 2,
    name: "Feed triager",
    role: "intel_ingest_triager",
    model: "neutral-analyst-model",
    status: "PROPOSED",
    systemPrompt: "Read the item.\nScore it.\nNever write.",
    toolAllowlist: ["read_feed_item"],
  },
];

const WORKERS = [
  {
    id: "worker-1",
    trigger: "manual",
    status: "ACTIVE",
    definitionId: "definition-1",
    definitionVersion: 1,
  },
];

const RUNS = [
  {
    id: "run-1",
    status: "SUCCEEDED",
    model: "neutral-analyst-model",
    tokens: 120,
    cost: 0,
    inputDigest: "b".repeat(64),
    reason: "proposal only",
  },
];

function render(overrides: Partial<AgentStudioViewProps> = {}): string {
  const props: AgentStudioViewProps = {
    versions: VERSIONS,
    workers: WORKERS,
    runs: RUNS,
    canDecide: true,
    busyId: null,
    notice: null,
    draft: null,
    onDraft: () => undefined,
    onCreateVersion: () => undefined,
    onSubmitDraft: () => undefined,
    onDecide: () => undefined,
    onTestRun: () => undefined,
    ...overrides,
  };
  return renderToStaticMarkup(<AgentStudioView {...props} />);
}

describe("AgentStudioView", () => {
  it("lists immutable versions and the prompt diff summary", () => {
    const html = render();
    expect(html).toContain("Feed triager");
    expect(html).toContain("версии: v1, v2");
    expect(html).toContain("diff +1/-0");
  });

  it("offers approval only on a proposed version and only to a reviewer", () => {
    expect(render()).toContain('data-testid="agent-accept-definition-1"');
    const analystHtml = render({ canDecide: false });
    expect(analystHtml).not.toContain('data-testid="agent-accept-definition-1"');
    expect(analystHtml).toContain('data-testid="agent-new-version-definition-1"');
  });

  it("shows the run journal with digest, model and budget", () => {
    const html = render();
    expect(html).toContain("Журнал запусков");
    expect(html).toContain("120 токенов");
    expect(html).toContain("input bbbbbbbbbbbb");
  });

  it("renders the version editor only when a draft exists", () => {
    expect(render()).not.toContain('data-testid="agent-draft"');
    const drafting = render({
      draft: {
        name: "Feed triager",
        role: "intel_ingest_triager",
        systemPrompt: "Read the item.",
        model: "neutral-analyst-model",
        toolAllowlist: ["read_feed_item"],
        customerScope: "00000000-0000-4000-8000-000000000001",
        guardrails: {},
        outputSchema: {},
      },
    });
    expect(drafting).toContain('data-testid="agent-draft"');
    expect(drafting).toContain('data-testid="agent-submit-version"');
  });

  it("counts prompt lines in the diff helper", () => {
    expect(summarizeVersionDiff("a\nb", "a\nc")).toEqual({ added: 1, removed: 1 });
  });
});
