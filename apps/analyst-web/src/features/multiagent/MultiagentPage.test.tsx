import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { WorkspaceProvider } from "../../workspace";
import { AgentCard } from "./AgentsTab";
import { AgentProfileDecideBar } from "./AgentProfileDecideBar";
import { CandidateCard } from "./CandidatesTab";
import type { AgentProfileOut, CandidateOut, ExecutionEvent } from "./contracts";
import { MultiagentPage } from "./MultiagentPage";
import { RunStream } from "./RunsTab";

const PROFILE_ID = "11111111-1111-4111-8111-111111111111";
const DEFINITION_ID = "22222222-2222-4222-8222-222222222222";
const AUTHOR_ID = "33333333-3333-4333-8333-333333333333";
const REVIEWER_ID = "44444444-4444-4444-8444-444444444444";
const CANDIDATE_ID = "55555555-5555-4555-8555-555555555555";
const ARTIFACT_ID = "66666666-6666-4666-8666-666666666666";
const RUN_ID = "77777777-7777-4777-8777-777777777777";

function profile(overrides: Partial<AgentProfileOut> = {}): AgentProfileOut {
  return {
    id: PROFILE_ID,
    version: 1,
    name: "Профиль CTI",
    definitionId: DEFINITION_ID,
    definitionVersion: 1,
    roleSpecialty: "cti_analyst",
    providerAlias: "in_contour",
    status: "PROPOSED",
    approvedBy: null,
    routingPolicy: {},
    memoryPolicy: {},
    createdAt: "2027-01-02T10:00:00Z",
    ...overrides,
  };
}

function candidate(overrides: Partial<CandidateOut> = {}): CandidateOut {
  return {
    id: CANDIDATE_ID,
    techniqueId: "T1059.001",
    hypothesisClass: "FLAMES",
    statement: "Подозрительная активность PowerShell.",
    quoteSpans: ["фрагмент отчёта"],
    validationStatus: "PENDING",
    reasonCodes: [],
    assessmentDigest: null,
    promotedArtifactId: null,
    ...overrides,
  };
}

function executionEvent(overrides: Partial<ExecutionEvent> = {}): ExecutionEvent {
  return {
    id: "88888888-8888-4888-8888-888888888888",
    candidateRunId: RUN_ID,
    eventType: "TASK",
    status: "COMPLETED",
    reasonCode: null,
    digest: null,
    createdAt: "2027-01-02T10:00:00Z",
    ...overrides,
  };
}

function render(node: ReactNode): string {
  return renderToStaticMarkup(<MemoryRouter>{node}</MemoryRouter>);
}

describe("MultiagentPage shell", () => {
  it("renders the page, five tabs, the Russian heading and no forbidden actions", () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const html = renderToStaticMarkup(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/multiagent"]}>
          <WorkspaceProvider>
            <MultiagentPage />
          </WorkspaceProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(html).toContain('data-testid="multiagent-page"');
    for (const tab of ["agents", "runs", "candidates", "memory", "audit"]) {
      expect(html).toContain(`data-testid="multiagent-tab-${tab}"`);
    }
    expect(html).toContain("Мультиагентная генерация");
    expect(html).not.toContain("Execute");
    expect(html).not.toContain("Approve hypothesis");
    expect(html).not.toContain("Publish");
    expect(html).not.toContain("Delete");
  });
});

describe("CandidateCard showcase", () => {
  it("shows reason codes for a FAIL candidate and never links to the H1 queue", () => {
    const html = render(
      <CandidateCard
        candidate={candidate({
          validationStatus: "FAIL",
          reasonCodes: ["QUOTE_NOT_FOUND"],
          promotedArtifactId: null,
        })}
        selected={false}
        onToggle={vi.fn()}
      />,
    );
    expect(html).toContain(`data-testid="multiagent-candidate-reasons-${CANDIDATE_ID}"`);
    expect(html).toContain("QUOTE_NOT_FOUND");
    expect(html).not.toContain(`multiagent-candidate-promoted-${CANDIDATE_ID}`);
    expect(html).not.toContain('href="/hunt-reviews"');
  });

  it("links a PASS candidate to its promoted artifact and the H1 queue", () => {
    const html = render(
      <CandidateCard
        candidate={candidate({
          validationStatus: "PASS",
          reasonCodes: [],
          promotedArtifactId: ARTIFACT_ID,
        })}
        selected
        onToggle={vi.fn()}
      />,
    );
    expect(html).toContain(`data-testid="multiagent-candidate-promoted-${CANDIDATE_ID}"`);
    expect(html).toContain('href="/hunt-reviews"');
  });

  it("renders attacker-controlled text as text, never as markup", () => {
    const html = render(
      <CandidateCard
        candidate={candidate({
          statement: "<script>alert(1)</script>",
          quoteSpans: ["<img src=x onerror=alert(2)>"],
          reasonCodes: ["SUSPECT"],
        })}
        selected={false}
        onToggle={vi.fn()}
      />,
    );
    expect(html).not.toContain("<script");
    expect(html).not.toContain("<img src=x");
    expect(html).toContain("&lt;script&gt;");
  });
});

describe("AgentProfileDecideBar approval gating", () => {
  it("renders for a reviewer who is not the author", () => {
    const html = render(
      <AgentProfileDecideBar
        profile={profile()}
        canDecide
        authorId={AUTHOR_ID}
        meId={REVIEWER_ID}
        pending={false}
        onDecide={vi.fn()}
      />,
    );
    expect(html).toContain(`data-testid="multiagent-agent-decide-${PROFILE_ID}"`);
  });

  it("renders nothing for the author and for a non-reviewer", () => {
    const author = render(
      <AgentProfileDecideBar
        profile={profile()}
        canDecide
        authorId={AUTHOR_ID}
        meId={AUTHOR_ID}
        pending={false}
        onDecide={vi.fn()}
      />,
    );
    expect(author).not.toContain("multiagent-agent-decide");
    const nonReviewer = render(
      <AgentProfileDecideBar
        profile={profile()}
        canDecide={false}
        authorId={AUTHOR_ID}
        meId={REVIEWER_ID}
        pending={false}
        onDecide={vi.fn()}
      />,
    );
    expect(nonReviewer).not.toContain("multiagent-agent-decide");
  });
});

describe("AgentCard", () => {
  it("shows the profile status, specialty and the reviewer decide bar", () => {
    const html = render(
      <AgentCard
        profile={profile()}
        canDecide
        authorId={AUTHOR_ID}
        meId={REVIEWER_ID}
        pending={false}
        onDecide={vi.fn()}
      />,
    );
    expect(html).toContain(`data-testid="multiagent-agent-${PROFILE_ID}"`);
    expect(html).toContain(`data-testid="multiagent-agent-status-${PROFILE_ID}"`);
    expect(html).toContain("CTI-аналитик");
  });
});

describe("RunStream", () => {
  it("renders execution events and an empty state when there are none", () => {
    const html = render(
      <RunStream
        events={[executionEvent({ eventType: "TASK", status: "COMPLETED" })]}
      />,
    );
    expect(html).toContain('data-testid="multiagent-run-stream"');
    expect(html).toContain("Задача");
    const empty = render(<RunStream events={[]} />);
    expect(empty).toContain('data-testid="empty-state"');
  });
});
