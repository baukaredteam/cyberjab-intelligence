import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { AgentDefinition, AgentDefinitionIn } from "../features/agent-studio/agents-api";
import { AgentRegistryCard, type AgentRegistryGroup } from "./AgentsPage";

function definition(
  overrides: Partial<AgentDefinition> = {},
): AgentDefinition {
  const role: AgentDefinitionIn["role"] = "hypothesis_generator";
  return {
    id: "11111111-1111-4111-8111-111111111111",
    version: 1,
    name: "Generator",
    role,
    systemPrompt: "prompt",
    model: "neutral-analyst-model",
    skills: [],
    toolAllowlist: ["read_feed_item"],
    customerScope: "22222222-2222-4222-8222-222222222222",
    guardrails: {},
    outputSchema: {},
    status: "APPROVED",
    approvedBy: "33333333-3333-4333-8333-333333333333",
    createdAt: "2026-12-25T10:00:00Z",
    ...overrides,
  };
}

function group(latest: Partial<AgentDefinition> = {}): AgentRegistryGroup {
  const row = definition(latest);
  return { id: row.id, latest: row, versions: [row] };
}

function render(
  rowGroup: AgentRegistryGroup,
  options: { enabled?: boolean; busy?: boolean } = {},
): string {
  return renderToStaticMarkup(
    <AgentRegistryCard
      group={rowGroup}
      isEnabled={options.enabled ?? true}
      busy={options.busy ?? false}
      canToggle
      onToggle={vi.fn()}
      onVersion={vi.fn()}
    />,
  );
}

describe("AgentRegistryCard Copilot badge", () => {
  it.each([
    "hypothesis_generator",
    "hunt_planner",
    "field_onboarding",
    "field_mapper",
  ] as const)("shows the badge for APPROVED+enabled %s", (role) => {
    const row = group({ role });
    const html = render(row);
    expect(html).toContain(`data-testid="agent-copilot-badge-${row.id}"`);
    expect(html).toContain("Доступен в Copilot");
  });

  it.each(["intel_ingest_triager", "log_parser"] as const)(
    "never shows the badge for %s even when APPROVED+enabled",
    (role) => {
      const row = group({ role });
      expect(render(row)).not.toContain(`agent-copilot-badge-${row.id}`);
    },
  );

  it("hides the badge for PROPOSED and disabled definitions", () => {
    const proposed = group({ status: "PROPOSED" });
    expect(render(proposed)).not.toContain(`agent-copilot-badge-${proposed.id}`);
    const disabled = group();
    expect(render(disabled, { enabled: false })).not.toContain(
      `agent-copilot-badge-${disabled.id}`,
    );
  });

  it("keeps the existing enabled pill and toggle controls", () => {
    const row = group();
    const html = render(row);
    expect(html).toContain(`data-testid="agent-enabled-${row.id}"`);
    expect(html).toContain(`data-testid="agent-toggle-${row.id}"`);
    expect(html).toContain(`data-testid="agent-new-version-${row.id}"`);
    expect(html).toContain("включён");
  });
});
