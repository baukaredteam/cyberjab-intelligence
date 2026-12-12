import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { AgentSession } from "../features/agent-studio/agents-api";
import { SessionRow } from "./SessionsPage";

const SESSION: AgentSession = {
  id: "11111111-1111-1111-1111-111111111111",
  customerId: "22222222-2222-2222-2222-222222222222",
  agentId: "33333333-3333-3333-3333-333333333333",
  definitionVersion: 2,
  workerId: "44444444-4444-4444-4444-444444444444",
  runId: "55555555-5555-5555-5555-555555555555",
  userId: "66666666-6666-6666-6666-666666666666",
  apiKeyRefPresent: true,
  inputDigest: "a".repeat(64),
  outputDigest: "b".repeat(64),
  status: "completed",
  costTokens: 120,
  createdAt: "2026-12-11T10:00:00Z",
};

function render(session: AgentSession = SESSION): string {
  return renderToStaticMarkup(
    <SessionRow
      session={session}
      names={new Map([[SESSION.agentId, "Feed triager v2"]])}
    />,
  );
}

describe("SessionRow", () => {
  it("renders agent, user, tokens, key presence, status, output digest and date", () => {
    const html = render();
    expect(html).toContain("Feed triager v2");
    expect(html).toContain("пользователь");
    expect(html).toContain("токены: 120");
    expect(html).toContain("ссылка ключа: есть");
    expect(html).toContain("completed");
    expect(html).toContain(`output: ${"b".repeat(12)}…`);
    expect(html).toContain("создано:");
  });

  it("shows a missing key reference and a missing output digest without a value", () => {
    const html = render({
      ...SESSION,
      apiKeyRefPresent: false,
      outputDigest: null,
    });
    expect(html).toContain("ссылка ключа: нет");
    expect(html).toContain("output: нет");
    expect(html).not.toContain("sk-");
  });
});
