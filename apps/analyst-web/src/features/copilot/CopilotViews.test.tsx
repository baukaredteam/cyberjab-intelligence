import { createHash } from "node:crypto";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

const workspace = vi.hoisted(() => ({
  current: {
    identity: "analyst",
    devEmail: "analyst@cyberjab.local",
    customerId: "22222222-2222-4222-8222-222222222222",
    roles: ["ANALYST"],
  },
}));

vi.mock("../../workspace", () => ({
  useWorkspace: () => ({
    ...workspace.current,
    customers: [],
    customersStatus: "success",
    setIdentity: () => undefined,
    setCustomerId: () => undefined,
    meStatus: "success",
  }),
}));

import { FieldOnboardingHeader } from "../customers/FieldOnboardingPanel";
import {
  buildCopilotContext,
  copilotTitle,
  type CopilotAgent,
  type CopilotContextRef,
  type CopilotMessage,
  type CopilotSession,
  type CopilotSuggestion,
  type CopilotSuggestionTargetKind,
} from "./api";
import { CopilotComposer } from "./CopilotComposer";
import { CopilotEntryButton } from "./CopilotEntryButton";
import { CopilotSessionList } from "./CopilotSessionList";
import { CopilotSuggestionCard } from "./CopilotSuggestionCard";
import {
  compactCopilotSummary,
  CopilotThread,
  isLongCopilotMessage,
} from "./CopilotThread";
import { DetailDrawerHead } from "../../pages/IntelligencePage";
import { HuntHypothesisPage } from "../../pages/HuntHypothesisPage";
import { HuntRunPage } from "../../pages/HuntRunPage";

const CUSTOMER = workspace.current.customerId;
const REPORT_ID = "30000000-0000-4000-8000-000000000001";
const REVISION_ID = "30000000-0000-4000-8000-000000000002";
const REPORT_DIGEST = "a".repeat(64);
const HYPOTHESIS_ID = "30000000-0000-4000-8000-000000000003";
const RUN_ID = "30000000-0000-4000-8000-000000000004";
const THREAD_ID = "30000000-0000-4000-8000-000000000005";
const SESSION_ID = "40000000-0000-4000-8000-000000000001";
const MESSAGE_ID = "40000000-0000-4000-8000-000000000002";
const SUGGESTION_ID = "40000000-0000-4000-8000-000000000003";
const AGENT_ID = "40000000-0000-4000-8000-000000000004";

const REPORT_CONTEXT: CopilotContextRef = {
  kind: "REPORT",
  reportId: REPORT_ID,
  reportRevisionId: REVISION_ID,
  reportDigest: REPORT_DIGEST,
  digest: "b".repeat(64),
};

const SESSION: CopilotSession = {
  id: SESSION_ID,
  customerId: CUSTOMER,
  userId: "50000000-0000-4000-8000-000000000001",
  title: "Почему relevance = MATCH",
  context: REPORT_CONTEXT,
  status: "OPEN",
  createdAt: "2026-12-25T10:00:00Z",
  updatedAt: "2026-12-25T10:05:00Z",
  lastMessageAt: "2026-12-25T10:05:00Z",
  archivedAt: null,
  messageCount: 2,
  suggestionCount: 1,
  retentionDays: 180,
  expiresAt: "2027-06-23T10:05:00Z",
};

const AGENTS: CopilotAgent[] = [
  {
    agentKey: "copilot",
    kind: "BUILTIN",
    role: "copilot",
    displayName: "Copilot",
    enabled: true,
    chatCapable: true,
  },
  {
    agentKey: "hypothesis_generator",
    kind: "DEFINITION",
    role: "hypothesis_generator",
    displayName: "Generator",
    definitionId: AGENT_ID,
    definitionVersion: 2,
    enabled: true,
    chatCapable: true,
  },
];

function sha256(text: string): string {
  return createHash("sha256").update(text, "utf8").digest("hex");
}

function baseSuggestion(
  overrides: Partial<CopilotSuggestion> = {},
): CopilotSuggestion {
  return {
    id: SUGGESTION_ID,
    sessionId: SESSION_ID,
    messageId: MESSAGE_ID,
    targetKind: "HUNT_HYPOTHESIS",
    targetRef: {},
    body: {},
    contentDigest: "c".repeat(64),
    status: "PROPOSED",
    agentKey: "copilot",
    createdAt: "2026-12-25T10:05:00Z",
    appliedBy: null,
    appliedAt: null,
    discardedBy: null,
    discardedAt: null,
    resultRef: null,
    availableActions: ["APPLY", "DISCARD"],
    ...overrides,
  };
}

const SUGGESTIONS: Record<CopilotSuggestionTargetKind, CopilotSuggestion> = {
  HUNT_HYPOTHESIS: baseSuggestion({
    targetKind: "HUNT_HYPOTHESIS",
    body: {
      schemaVersion: 1,
      runId: RUN_ID,
      queue: "H1",
      preview: {
        techniqueId: "T1059.001",
        logSourceType: "Windows Sysmon",
        statement: "PowerShell spawned by a service",
        admiralty: { reliability: "B", credibility: 3 },
        aqlDraft: {
          query: "SELECT * FROM events WHERE LOWER(devicepayload) LIKE '%powershell%'",
          staticCheck: "PASS",
        },
      },
    },
  }),
  HUNT_PLAN: baseSuggestion({
    targetKind: "HUNT_PLAN",
    body: {
      schemaVersion: 1,
      runId: RUN_ID,
      plan: {
        feasibility: "CONDITIONAL",
        window: {
          start: "2026-12-18T00:00:00Z",
          end: "2026-12-25T00:00:00Z",
          retentionBound: "2027-01-01T00:00:00Z",
        },
        requirements: [
          { code: "CommandLine", statement: "Process command line", status: "available" },
        ],
        telemetryGaps: ["EDR telemetry"],
      },
    },
  }),
  QUERY_DRAFT: baseSuggestion({
    targetKind: "QUERY_DRAFT",
    body: {
      schemaVersion: 1,
      runId: RUN_ID,
      draft: {
        draftId: "draft-1",
        query: "SELECT sourceip FROM events WHERE LOWER(devicepayload) LIKE '%powershell%'",
        queryHash: "d".repeat(64),
        mapping: [{ field: "sourceip", source: "DETERMINISTIC" }],
        staticCheck: "PASS",
        staticCheckDigest: "e".repeat(64),
      },
    },
  }),
  FIELD_MAPPING: baseSuggestion({
    targetKind: "FIELD_MAPPING",
    body: {
      schemaVersion: 1,
      uploadId: "60000000-0000-4000-8000-000000000001",
      inventoryRevisionId: "60000000-0000-4000-8000-000000000002",
      logSourceType: "Linux auth",
      fields: [{ name: "srcip", type: "ip", pii: false, example: "***" }],
      previewDigest: "f".repeat(64),
    },
  }),
  REPORT_DRAFT: baseSuggestion({
    targetKind: "REPORT_DRAFT",
    body: {
      schemaVersion: 1,
      runId: RUN_ID,
      title: "Hunt report draft",
      verdict: "INCONCLUSIVE",
      coverage: { hits: 2 },
      sectionCount: 4,
      disclaimer: "DRAFT · 0 доставок",
    },
  }),
  MEMORY_CANDIDATE: baseSuggestion({
    targetKind: "MEMORY_CANDIDATE",
    body: {
      schemaVersion: 1,
      runId: RUN_ID,
      candidateIndex: 0,
      candidateKind: "HYPOTHESIS",
      statement: "Service may spawn PowerShell",
      statementDigest: "1".repeat(64),
      retentionDays: 1826,
    },
  }),
  NOTE: baseSuggestion({
    targetKind: "NOTE",
    body: {
      schemaVersion: 1,
      targetKind: "REPORT",
      targetId: REPORT_ID,
      text: "Проверить окно охоты вручную",
    },
  }),
};

function message(
  overrides: Partial<CopilotMessage> = {},
): CopilotMessage {
  return {
    id: MESSAGE_ID,
    sessionId: SESSION_ID,
    seq: 1,
    role: "user",
    authorKind: "human",
    authorUserId: "50000000-0000-4000-8000-000000000001",
    agentKey: null,
    agentDefinitionId: null,
    agentDefinitionVersion: null,
    content: "почему relevance = MATCH",
    contextRef: REPORT_CONTEXT,
    toolCalls: [],
    suggestions: [],
    createdAt: "2026-12-25T10:05:00Z",
    ...overrides,
  };
}

const ASSISTANT: CopilotMessage = message({
  id: "40000000-0000-4000-8000-000000000005",
  seq: 2,
  role: "assistant",
  authorKind: "agent",
  authorUserId: null,
  agentKey: "copilot",
  content: "relevance = MATCH, потому что сектор и география совпали.",
  toolCalls: [
    {
      tool: "explain_relevance",
      toolClass: "READ",
      verdict: "ALLOW",
      argsDigest: "2".repeat(64),
      resultDigest: "3".repeat(64),
      durationMs: 12,
      errorCode: null,
    },
  ],
  suggestions: [SUGGESTIONS.HUNT_HYPOTHESIS],
});

describe("Copilot suggestion cards", () => {
  it.each(Object.keys(SUGGESTIONS) as CopilotSuggestionTargetKind[])(
    "renders %s with target/status pills and digest",
    (kind) => {
      const html = renderToStaticMarkup(
        <CopilotSuggestionCard suggestion={SUGGESTIONS[kind]} onApply={vi.fn()} onDiscard={vi.fn()} />,
      );
      expect(html).toContain('data-testid="copilot-suggestion"');
      expect(html).toContain(`data-target-kind="${kind}"`);
      expect(html).toContain('data-status="PROPOSED"');
      expect(html).toContain("copilot-suggestion-digest");
      expect(html).toContain("c".repeat(8));
      expect(html).toContain("copilot-apply");
      expect(html).toContain("copilot-discard");
    },
  );

  it("renders each body without losing its key payload", () => {
    const bodyFor = (kind: CopilotSuggestionTargetKind) =>
      renderToStaticMarkup(<CopilotSuggestionCard suggestion={SUGGESTIONS[kind]} />);
    expect(bodyFor("HUNT_HYPOTHESIS")).toContain("PowerShell spawned by a service");
    expect(bodyFor("HUNT_HYPOTHESIS")).toContain("copilot-suggestion-aql");
    expect(bodyFor("HUNT_PLAN")).toContain("CONDITIONAL");
    expect(bodyFor("HUNT_PLAN")).toContain("EDR telemetry");
    expect(bodyFor("QUERY_DRAFT")).toContain("static-check: PASS");
    expect(bodyFor("FIELD_MAPPING")).toContain("srcip");
    expect(bodyFor("FIELD_MAPPING")).toContain("***");
    expect(bodyFor("REPORT_DRAFT")).toContain("DRAFT · 0 доставок");
    expect(bodyFor("MEMORY_CANDIDATE")).toContain("1826");
    expect(bodyFor("NOTE")).toContain("Проверить окно охоты вручную");
  });

  it("hides actions when server availableActions is empty and shows the role hint", () => {
    const html = renderToStaticMarkup(
      <CopilotSuggestionCard
        suggestion={{ ...SUGGESTIONS.REPORT_DRAFT, availableActions: [] }}
      />,
    );
    expect(html).not.toContain("copilot-apply");
    expect(html).not.toContain("copilot-discard");
    expect(html).toContain("Применить может REVIEWER");
  });

  it("renders only actions present in server availableActions", () => {
    const discardOnly = renderToStaticMarkup(
      <CopilotSuggestionCard
        suggestion={{ ...SUGGESTIONS.HUNT_PLAN, availableActions: ["DISCARD"] }}
      />,
    );
    expect(discardOnly).not.toContain("copilot-apply");
    expect(discardOnly).toContain("copilot-discard");

    const applyOnly = renderToStaticMarkup(
      <CopilotSuggestionCard
        suggestion={{ ...SUGGESTIONS.HUNT_PLAN, availableActions: ["APPLY"] }}
      />,
    );
    expect(applyOnly).toContain("copilot-apply");
    expect(applyOnly).not.toContain("copilot-discard");
  });

  it("shows APPLIED result links for queue, harness artifact, onboarding and audit note", () => {
    const applied = (resultRef: Record<string, unknown>, targetKind: CopilotSuggestionTargetKind = "HUNT_HYPOTHESIS") =>
      renderToStaticMarkup(
        <CopilotSuggestionCard
          suggestion={baseSuggestion({
            targetKind,
            status: "APPLIED",
            appliedAt: "2026-12-25T11:00:00Z",
            appliedBy: "50000000-0000-4000-8000-000000000001",
            resultRef,
            availableActions: [],
          })}
        />,
      );
    const queue = applied({ kind: "H1_QUEUE", runId: RUN_ID });
    expect(queue).toContain("copilot-suggestion-result");
    expect(queue).toContain("Применено");
    expect(queue).toContain('href="/hunt-reviews"');
    const artifact = applied({ kind: "HARNESS_ARTIFACT", runId: RUN_ID });
    expect(artifact).toContain(`href="/run?run=${RUN_ID}"`);
    const onboarding = applied({ kind: "ONBOARDING_FIELD_SUGGESTION" }, "FIELD_MAPPING");
    expect(onboarding).toContain('href="/onboarding"');
    const note = applied({ kind: "AUDIT_NOTE", auditEventId: "70000000-0000-4000-8000-000000000001" }, "NOTE");
    expect(note).toContain("журнал");
    expect(note).toContain("human");
    expect(note).not.toContain("copilot-apply");
  });

  it("shows DISCARDED and SUPERSEDED statuses", () => {
    const discarded = renderToStaticMarkup(
      <CopilotSuggestionCard
        suggestion={baseSuggestion({
          status: "DISCARDED",
          discardedAt: "2026-12-25T11:05:00Z",
          availableActions: [],
        })}
      />,
    );
    expect(discarded).toContain("Отклонено");
    const superseded = renderToStaticMarkup(
      <CopilotSuggestionCard
        suggestion={baseSuggestion({ status: "SUPERSEDED", availableActions: [] })}
      />,
    );
    expect(superseded).toContain("SUPERSEDED");
  });

  it("escapes script text inside suggestion bodies instead of injecting HTML", () => {
    const html = renderToStaticMarkup(
      <CopilotSuggestionCard
        suggestion={{
          ...SUGGESTIONS.HUNT_HYPOTHESIS,
          body: {
            preview: {
              techniqueId: "T1059.001",
              logSourceType: "Sysmon",
              statement: '<script>alert("xss")</script>',
              admiralty: { reliability: "B", credibility: 3 },
            },
          },
        }}
      />,
    );
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain('<script>alert("xss")</script>');
  });
});

describe("CopilotThread and composer", () => {
  it("renders user/assistant messages, author, time and escaped plain text", () => {
    const html = renderToStaticMarkup(
      <CopilotThread
        session={SESSION}
        messages={[
          message(),
          {
            ...ASSISTANT,
            content: 'relevance <script>alert("x")</script> MATCH\nвторая строка',
          },
        ]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    expect(html).toContain('data-testid="copilot-message"');
    expect(html).toContain('data-role="user"');
    expect(html).toContain("copilot-msg__text");
    expect(html).toContain("Copilot");
    expect(html).toContain("copilot-msg-time");
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain('<script>alert("x")</script>');
    expect(html).toContain('data-testid="copilot-thread-title"');
    expect(html).toContain('data-testid="copilot-context-chip"');
    expect(html).toContain('data-testid="copilot-retention-hint"');
    expect(html).toContain("180 дней");
  });

  it("renders tool calls as digest/verdict-only details", () => {
    const html = renderToStaticMarkup(
      <CopilotThread
        session={SESSION}
        messages={[ASSISTANT]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    expect(html).toContain('data-testid="copilot-tool-calls"');
    expect(html).toContain("<details");
    expect(html).toContain("Инструменты · 1");
    expect(html).toContain("Digest аргументов и результата");
    expect(html).toContain("explain_relevance");
    expect(html).toContain("READ");
    expect(html).toContain("ALLOW");
    expect(html).toContain("22222222");
    expect(html).toContain("33333333");
    expect(html).toContain('title="' + "2".repeat(64) + '"');
    expect(html).not.toContain("sk-");
    expect(html).not.toContain("vault://");
  });

  it("collapses long assistant answers to their gist and keeps the full text unedited", () => {
    const longContent =
      "Запущен run `30000000-0000-4000-8000-000000000004` (idempotency key `" +
      "b".repeat(64) +
      "`). Статус: WAITING_HUMAN · H1. Гипотеза H1 предложена в очередь H1 — решение за REVIEWER. " +
      "Дополнительные технические детали ответа генератора занимают ещё много места, " +
      "чтобы сообщение гарантированно превысило порог компактного показа. ".repeat(2);
    expect(isLongCopilotMessage(longContent)).toBe(true);
    expect(isLongCopilotMessage("relevance = MATCH")).toBe(false);
    // UI-pass v2 boundary: >200 characters or >3 lines collapses; 200 characters / 3 lines stays open.
    expect(isLongCopilotMessage("a".repeat(200))).toBe(false);
    expect(isLongCopilotMessage("a".repeat(201))).toBe(true);
    expect(isLongCopilotMessage("a\nb\nc")).toBe(false);
    expect(isLongCopilotMessage("a\nb\nc\nd")).toBe(true);
    expect(compactCopilotSummary(longContent)).toBe(
      "Гипотеза H1 предложена в очередь H1 — решение за REVIEWER.",
    );
    expect(compactCopilotSummary(longContent)).not.toContain("idempotency");
    const html = renderToStaticMarkup(
      <CopilotThread
        session={SESSION}
        messages={[{ ...ASSISTANT, content: longContent, suggestions: [] }]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    expect(html).toContain('data-testid="copilot-message-toggle"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("Показать полностью");
    const summaryStart = html.indexOf("copilot-msg__text--summary");
    const summaryBlock = html.slice(summaryStart, html.indexOf("</div>", summaryStart));
    expect(summaryBlock).toContain("Гипотеза H1 предложена в очередь H1");
    expect(summaryBlock).not.toContain("idempotency");
    expect(summaryBlock).not.toContain("WAITING_HUMAN");
    // The full server text stays untouched and is rendered only after expanding.
    expect(html).not.toContain("idempotency key");
    expect(html).toContain("line-clamp-3");
  });

  it("does not show a toggle for short assistant messages", () => {
    const html = renderToStaticMarkup(
      <CopilotThread
        session={SESSION}
        messages={[ASSISTANT]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    expect(html).not.toContain('data-testid="copilot-message-toggle"');
    expect(html).toContain("relevance = MATCH, потому что сектор и география совпали.");
  });

  it("keeps the composer send button non-primary while an applyable suggestion is present", () => {
    const withSuggestion = renderToStaticMarkup(
      <CopilotThread
        session={SESSION}
        messages={[ASSISTANT]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    expect(withSuggestion).toMatch(/data-variant="secondary"[^>]*data-testid="copilot-send"|data-testid="copilot-send"[^>]*data-variant="secondary"/);
    expect(withSuggestion).not.toContain('data-variant="primary"');
    const withoutSuggestion = renderToStaticMarkup(
      <CopilotThread
        session={SESSION}
        messages={[message(), { ...ASSISTANT, suggestions: [] }]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    expect(withoutSuggestion).toMatch(/data-variant="primary"[^>]*data-testid="copilot-send"|data-testid="copilot-send"[^>]*data-variant="primary"/);
  });

  it("renders the suggestion as a compact summary with fields and digest inside details", () => {
    const html = renderToStaticMarkup(
      <CopilotSuggestionCard
        suggestion={SUGGESTIONS.HUNT_HYPOTHESIS}
        onApply={vi.fn()}
        onDiscard={vi.fn()}
      />,
    );
    const detailsIndex = html.indexOf('data-testid="copilot-suggestion-details"');
    expect(detailsIndex).toBeGreaterThan(0);
    const beforeDetails = html.slice(0, detailsIndex);
    expect(beforeDetails).toContain("PowerShell spawned by a service");
    expect(beforeDetails).toContain("T1059.001");
    expect(beforeDetails).toContain("Windows Sysmon");
    expect(html).toContain('data-testid="copilot-apply"');
    expect(html).toContain('data-testid="copilot-discard"');
    expect(beforeDetails).not.toContain("copilot-suggestion-digest");
    expect(html).toContain("Детали предложения");
    expect(html).toContain("copilot-suggestion-aql");
    expect(html).toContain("SELECT * FROM events WHERE LOWER");
    expect(html).toContain('data-testid="copilot-suggestion-digest"');
    expect(html).toContain("c".repeat(8));
  });

  it("shows an empty state for a session without messages", () => {
    const html = renderToStaticMarkup(
      <CopilotThread
        session={SESSION}
        messages={[]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    expect(html).toContain('data-testid="copilot-empty"');
    expect(html).toContain("В этой сессии ещё нет сообщений");
  });

  it("renders composer counter, limit, agent allowlist and disabled archived state", () => {
    const composerHtml = (overrides: Partial<Parameters<typeof CopilotComposer>[0]> = {}) =>
      renderToStaticMarkup(
        <CopilotComposer
          input="тест"
          onInputChange={vi.fn()}
          agentKey="copilot"
          onAgentChange={vi.fn()}
          agents={[...AGENTS, {
            agentKey: "log_parser",
            kind: "DEFINITION",
            role: "log_parser",
            displayName: "Rogue Log Parser",
            enabled: true,
            chatCapable: true,
          }]}
          sending={false}
          archived={false}
          onSubmit={vi.fn()}
          {...overrides}
        />,
      );
    const html = composerHtml();
    expect(html).toContain('data-testid="copilot-input"');
    expect(html).toMatch(/maxlength="4000"/i);
    expect(html).toContain("4 / 4000");
    expect(html).toContain('data-testid="copilot-agent-select"');
    expect(html).toContain("Generator");
    expect(html).toContain("Генератор гипотез");
    expect(html).not.toContain("Rogue Log Parser");
    expect(html).toContain('data-testid="copilot-send"');
    expect(html).toContain("copilot-composer-hint");

    const emptyAgents = composerHtml({ agents: [], input: "" });
    expect(emptyAgents).toContain("0 / 4000");
    expect(emptyAgents).toContain("Copilot");

    const archived = renderToStaticMarkup(
      <CopilotThread
        session={{ ...SESSION, status: "ARCHIVED", archivedAt: "2026-12-25T11:00:00Z" }}
        messages={[ASSISTANT]}
        agents={AGENTS}
        agentKey="copilot"
        onAgentChange={vi.fn()}
        input=""
        onInputChange={vi.fn()}
        onSubmit={vi.fn()}
        sending={false}
      />,
    );
    const inputTag = archived.slice(
      archived.indexOf('data-testid="copilot-input"') - 140,
      archived.indexOf('data-testid="copilot-input"') + 140,
    );
    expect(inputTag).toContain("disabled");
    const sendTag = archived.slice(
      archived.indexOf('data-testid="copilot-send"') - 120,
      archived.indexOf('data-testid="copilot-send"') + 120,
    );
    expect(sendTag).toContain("disabled");
  });
});

describe("CopilotSessionList", () => {
  it("renders filter chips, context kind and active session", () => {
    const sessions: CopilotSession[] = [
      SESSION,
      {
        ...SESSION,
        id: "40000000-0000-4000-8000-000000000010",
        title: "Архивный диалог",
        status: "ARCHIVED",
        archivedAt: "2026-12-25T11:00:00Z",
        messageCount: 4,
        context: { kind: "CLIENT" },
      },
    ];
    const html = renderToStaticMarkup(
      <CopilotSessionList
        sessions={sessions}
        activeSessionId={SESSION_ID}
        filter="all"
        onFilterChange={vi.fn()}
        onNewSession={vi.fn()}
        onSelect={vi.fn()}
      />,
    );
    expect(html).toContain('data-testid="copilot-new-session"');
    expect(html).toContain('data-testid="copilot-filter-all"');
    expect(html).toContain('data-testid="copilot-filter-open"');
    expect(html).toContain('data-testid="copilot-filter-archived"');
    expect(html).toContain('aria-current="page"');
    expect(html).toContain("copilot-session-item--active");
    expect(html).toContain("REPORT");
    expect(html).toContain("Архивный диалог");

    const archived = renderToStaticMarkup(
      <CopilotSessionList
        sessions={sessions}
        activeSessionId={null}
        filter="archived"
        onFilterChange={vi.fn()}
        onNewSession={vi.fn()}
        onSelect={vi.fn()}
      />,
    );
    expect(archived).toContain("Архивный диалог");
    expect(archived).not.toContain("Почему relevance = MATCH");
  });

  it("keeps the session digest/id out of the visible row and uses a secondary new-chat button", () => {
    const html = renderToStaticMarkup(
      <CopilotSessionList
        sessions={[SESSION]}
        activeSessionId={null}
        filter="all"
        onFilterChange={vi.fn()}
        onNewSession={vi.fn()}
        onSelect={vi.fn()}
      />,
    );
    expect(html).toContain('data-testid="copilot-new-session"');
    expect(html).toContain('data-variant="secondary"');
    expect(html).toContain(`title="${SESSION_ID}"`);
    expect(html).not.toContain("40000000…");
    expect(html).not.toContain("digest");
    expect(html).toContain("2 сообщений");
  });
});

describe("buildCopilotContext and entry button", () => {
  it("builds canonical digest for every context kind", async () => {
    const cases = [
      {
        input: {
          kind: "REPORT" as const,
          reportId: REPORT_ID,
          reportRevisionId: REVISION_ID,
          reportDigest: REPORT_DIGEST,
        },
        payload: {
          kind: "REPORT",
          reportDigest: REPORT_DIGEST,
          reportId: REPORT_ID,
          reportRevisionId: REVISION_ID,
        },
      },
      {
        input: { kind: "HUNT_HYPOTHESIS" as const, huntHypothesisId: HYPOTHESIS_ID },
        payload: { huntHypothesisId: HYPOTHESIS_ID, kind: "HUNT_HYPOTHESIS" },
      },
      {
        input: { kind: "HARNESS_RUN" as const, harnessRunId: RUN_ID },
        payload: { harnessRunId: RUN_ID, kind: "HARNESS_RUN" },
      },
      {
        input: { kind: "FIELD_ONBOARDING" as const, onboardingThreadId: THREAD_ID },
        payload: { kind: "FIELD_ONBOARDING", onboardingThreadId: THREAD_ID },
      },
    ];
    for (const entry of cases) {
      const built = await buildCopilotContext(entry.input);
      expect(built).toMatchObject(entry.input);
      expect(built.digest).toBe(sha256(JSON.stringify(entry.payload)));
    }
    expect(await buildCopilotContext({ kind: "CLIENT" })).toEqual({ kind: "CLIENT" });
  });

  it("truncates titles to the server limit", () => {
    expect(copilotTitle("  " + "x".repeat(200) + "  ")).toHaveLength(120);
    expect(copilotTitle("")).toBe("Copilot");
  });

  it.each([
    ["REPORT", {
      kind: "REPORT" as const,
      reportId: REPORT_ID,
      reportRevisionId: REVISION_ID,
      reportDigest: REPORT_DIGEST,
    }, "copilot-ask-report"],
    ["HUNT_HYPOTHESIS", { kind: "HUNT_HYPOTHESIS" as const, huntHypothesisId: HYPOTHESIS_ID }, null],
    ["HARNESS_RUN", { kind: "HARNESS_RUN" as const, harnessRunId: RUN_ID }, null],
    ["FIELD_ONBOARDING", { kind: "FIELD_ONBOARDING" as const, onboardingThreadId: THREAD_ID }, null],
  ])("renders the %s entry button with its pinned context", (kind, context, wrapperTestId) => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <CopilotEntryButton
          context={context}
          title={`Объект ${kind}`}
          wrapperTestId={wrapperTestId ?? undefined}
        />
      </MemoryRouter>,
    );
    expect(html).toContain('data-testid="copilot-ask"');
    expect(html).toContain(`data-context="${kind}"`);
    expect(html).toContain("Спросить Copilot");
    if (wrapperTestId) {
      expect(html).toContain(`data-testid="${wrapperTestId}"`);
    }
  });

  it("hides the entry button when the role cannot chat", () => {
    const original = workspace.current.roles;
    workspace.current.roles = ["LIMITED"];
    try {
      const html = renderToStaticMarkup(
        <MemoryRouter>
          <CopilotEntryButton context={{ kind: "CLIENT" }} />
        </MemoryRouter>,
      );
      expect(html).not.toContain("copilot-ask");
    } finally {
      workspace.current.roles = original;
    }
  });

  it("keeps REPORT labeled honestly and disabled while detail data is loading", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <CopilotEntryButton
          context={null}
          contextKind="REPORT"
          contextReady={false}
          resolveContext={async () => ({
            kind: "REPORT",
            reportId: REPORT_ID,
            reportRevisionId: REVISION_ID,
            reportDigest: REPORT_DIGEST,
          })}
        />
      </MemoryRouter>,
    );
    expect(html).toContain('data-context="REPORT"');
    expect(html).toContain("disabled");
    expect(html).toContain("Данные объекта загружаются…");
    expect(html).not.toContain('data-context="CLIENT"');
  });

  it("omits data-context when neither context nor context kind is known", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <CopilotEntryButton context={null} />
      </MemoryRouter>,
    );
    expect(html).toContain('data-testid="copilot-ask"');
    expect(html).not.toContain("data-context=");
  });
});

describe("Copilot entry points on four pages", () => {
  it("IntelligencePage drawer header exposes the REPORT point", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <DetailDrawerHead
          title="M12 synthetic report"
          context={{
            kind: "REPORT",
            reportId: REPORT_ID,
            reportRevisionId: REVISION_ID,
            reportDigest: REPORT_DIGEST,
          }}
          onClose={vi.fn()}
        />
      </MemoryRouter>,
    );
    expect(html).toContain('data-testid="copilot-ask-report"');
    expect(html).toContain('data-context="REPORT"');
    expect(html).toContain("Спросить Copilot");
  });

  it("HuntHypothesisPage actions expose the HUNT_HYPOTHESIS point", () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const hypothesis = {
      id: HYPOTHESIS_ID,
      customerId: CUSTOMER,
      reportId: REPORT_ID,
      reportDigest: REPORT_DIGEST,
      techniqueId: "T1059.001",
      logSourceType: "Windows Sysmon",
      statement: "PowerShell spawned by a service",
      evidence: [],
      admiralty: { sourceReliability: "B", informationCredibility: "3", confidence: "LOW" },
      aqlDraft: { query: "SELECT * FROM events", mapping: [], staticCheck: "PASS", note: null },
      status: "PROPOSED",
      note: null,
      linkedCustomerId: null,
      linkedAsset: null,
      contentDigest: "a".repeat(64),
      createdAt: "2026-12-25T10:00:00Z",
    };
    queryClient.setQueryData(["hunt-queue", "analyst", CUSTOMER], [hypothesis]);
    queryClient.setQueryData(
      ["hunt-hypothesis", "analyst", CUSTOMER, HYPOTHESIS_ID],
      hypothesis,
    );
    const html = renderToStaticMarkup(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[`/hunt-hypotheses/${HYPOTHESIS_ID}`]}>
          <Routes>
            <Route path="/hunt-hypotheses/:hypothesisId" element={<HuntHypothesisPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(html).toContain('data-testid="copilot-ask"');
    expect(html).toContain('data-context="HUNT_HYPOTHESIS"');
  });

  it("HuntHypothesisPage hides actions and Copilot entry for a resolved card", () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const hypothesis = {
      id: HYPOTHESIS_ID,
      customerId: CUSTOMER,
      reportId: REPORT_ID,
      reportDigest: REPORT_DIGEST,
      techniqueId: "T1059.001",
      logSourceType: "Windows Sysmon",
      statement: "PowerShell spawned by a service",
      evidence: [],
      admiralty: { sourceReliability: "B", informationCredibility: "3", confidence: "LOW" },
      aqlDraft: { query: "SELECT * FROM events", mapping: [], staticCheck: "PASS", note: null },
      status: "ACCEPTED",
      note: "Accepted by reviewer",
      linkedCustomerId: null,
      linkedAsset: null,
      contentDigest: "a".repeat(64),
      createdAt: "2026-12-25T10:00:00Z",
    };
    queryClient.setQueryData(["hunt-queue", "analyst", CUSTOMER], [hypothesis]);
    queryClient.setQueryData(
      ["hunt-hypothesis", "analyst", CUSTOMER, HYPOTHESIS_ID],
      hypothesis,
    );
    const html = renderToStaticMarkup(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[`/hunt-hypotheses/${HYPOTHESIS_ID}`]}>
          <Routes>
            <Route path="/hunt-hypotheses/:hypothesisId" element={<HuntHypothesisPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(html).not.toContain('data-testid="hunt-card-open-review"');
    expect(html).not.toContain('data-testid="copilot-ask"');
    expect(html).not.toContain("решение принимает REVIEWER");
  });

  it("HuntRunPage actions expose the HARNESS_RUN point", () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const run = {
      id: RUN_ID,
      customerId: CUSTOMER,
      triggerKind: "REPORT_REVISION",
      triggerRef: {
        reportId: REPORT_ID,
        reportRevisionId: REVISION_ID,
        reportDigest: REPORT_DIGEST,
      },
      requestedBy: "50000000-0000-4000-8000-000000000001",
      status: "RUNNING",
      currentStage: "S0",
      revisionId: "80000000-0000-4000-8000-000000000001",
      idempotencyKey: "a".repeat(64),
      budgetLimits: { maxCost: 1, maxStages: 20, maxTokens: 2000, maxToolCalls: 60 },
      budgetSpent: { maxCost: 0, maxStages: 1, maxTokens: 0, maxToolCalls: 0 },
      createdAt: "2026-12-25T10:00:00Z",
      updatedAt: "2026-12-25T10:00:00Z",
    };
    queryClient.setQueryData(["harness-runs", "analyst", CUSTOMER], [run]);
    queryClient.setQueryData(["feed", "analyst", CUSTOMER, ""], []);
    queryClient.setQueryData(["me", "analyst"], {
      id: "50000000-0000-4000-8000-000000000001",
      email: "analyst@cyberjab.local",
      roles: ["ANALYST"],
    });
    const html = renderToStaticMarkup(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[`/run?run=${RUN_ID}`]}>
          <Routes>
            <Route path="/run" element={<HuntRunPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(html).toContain('data-testid="copilot-ask"');
    expect(html).toContain('data-context="HARNESS_RUN"');
  });

  it("FieldOnboardingHeader exposes the FIELD_ONBOARDING point only with a thread", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <FieldOnboardingHeader threadId={THREAD_ID} />
      </MemoryRouter>,
    );
    expect(html).toContain("onboarding-thread");
    expect(html).toContain('data-testid="copilot-ask"');
    expect(html).toContain('data-context="FIELD_ONBOARDING"');

    const withoutThread = renderToStaticMarkup(
      <MemoryRouter>
        <FieldOnboardingHeader threadId={null} />
      </MemoryRouter>,
    );
    expect(withoutThread).not.toContain("copilot-ask");
  });
});
