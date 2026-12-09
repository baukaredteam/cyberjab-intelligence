import { expect, test, type APIRequestContext } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { identities } from "./support/env";
import {
  executeSql,
  finalizeEvidence,
  runStep,
  writeArtifact,
} from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

const API = "/api/analyst/v1";
const ORG_PRIMARY = "Northwind Aviation";
const ORG_FOREIGN = "Meridian Fintech";
const STEWARD = "steward@cyberjab.local";
const SYNTHETIC_LOG = "srcip=192.0.2.10 dstport=3128 action=accept appcat=unscanned";

type Customer = { id: string; name: string };
type Me = { id: string; roles: string[] };
type FeedSource = { id: string; enabled: boolean };
type FeedSync = { enabled: boolean; fetched: number; stored: number; duplicates: number };
type FeedItem = { id: string; externalId: string; contentDigest: string; sourceId: string };
type Proposal = {
  id: string;
  itemId: string;
  sourceReliability: string;
  credibility: number;
  proposedBy: string;
  rationale: string;
  createdAt: string;
};
type Rating = { id: string; decision: string; credibility: number };
type Thread = { id: string };
type Message = { id: string };
type Upload = { id: string; digest: string };
type Suggestion = {
  id: string;
  status: string;
  fields: { name: string; type: string }[];
  sourceDigest: string;
};
type Preview = { entries: { field: string; op: string }[]; sourceDigest: string };
type OnboardingOutcome = {
  status: string;
  inventoryRevisionId: string | null;
  declarationRevisionId: string | null;
  inventoryDigest: string | null;
  declarationDigest: string | null;
};
type AgentDefinition = { id: string; version: number; status: string };
type Worker = { id: string; trigger: string; status: string };
type AgentRun = {
  id: string;
  status: string;
  tokens: number;
  inputDigest: string;
  toolCalls: { tool: string }[];
};

let analystCtx: APIRequestContext;
let stewardCtx: APIRequestContext;
let reviewerCtx: APIRequestContext;
let limitedCtx: APIRequestContext;
let analystId = "";
let reviewerId = "";
let customerId = "";
let foreignCustomerId = "";

async function json<T>(result: { status: number; body: unknown }): Promise<T> {
  expect(result.status, JSON.stringify(result.body)).toBeLessThan(400);
  return result.body as T;
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  await startAll();
  analystCtx = await apiContext(identities.analyst);
  stewardCtx = await apiContext(STEWARD);
  reviewerCtx = await apiContext(identities.reviewer);
  limitedCtx = await apiContext(identities.limited);
  const me = await json<Me>(await apiCall(analystCtx, "m7-me-analyst", "GET", `${API}/me`));
  analystId = me.id;
  const reviewer = await json<Me>(
    await apiCall(reviewerCtx, "m7-me-reviewer", "GET", `${API}/me`),
  );
  reviewerId = reviewer.id;
  const customers = await json<Customer[]>(
    await apiCall(analystCtx, "m7-customers", "GET", `${API}/customers`),
  );
  const primary = customers.find((row) => row.name === ORG_PRIMARY);
  const foreign = customers.find((row) => row.name === ORG_FOREIGN);
  expect(primary, "seeded primary organization").toBeTruthy();
  expect(foreign, "seeded foreign organization").toBeTruthy();
  customerId = primary!.id;
  foreignCustomerId = foreign!.id;
});

test.afterAll(async () => {
  finalizeEvidence({
    ticket: "M7-D",
    artificial_identity_ids: { analystId, reviewerId },
    candidateId: customerId,
  });
  await analystCtx?.dispose();
  await stewardCtx?.dispose();
  await reviewerCtx?.dispose();
  await limitedCtx?.dispose();
  await stopAll();
});

test("M7-D: feed fetch, Admiralty proposal and human decision", async () => {
  let sourceId = "";
  let itemId = "";
  let proposalId = "";
  const knownItemIds = new Set<string>();

  await runStep("MCP source: create disabled config", async () => {
    const existing = await json<FeedItem[]>(
      await apiCall(analystCtx, "m7-feed-items-before", "GET", `${API}/customers/${customerId}/feed-items`),
    );
    for (const item of existing) {
      knownItemIds.add(item.id);
    }
    const created = await json<FeedSource>(
      await apiCall(analystCtx, "m7-feed-source-create", "POST", `${API}/customers/${customerId}/feed-sources`, {
        url: "https://intel.example.invalid/mcp",
        authMode: "token_header",
        authSecretRef: "vault://m7/e2e/synthetic",
        toolAllowlist: ["list_reports"],
        syncSchedule: "*/15 * * * *",
        sourceReliability: "B",
      }),
    );
    expect(created.enabled).toBe(false);
    sourceId = created.id;
  });

  await runStep("MCP source: enable and fetch through the mock port", async () => {
    const enabled = await json<FeedSource>(
      await apiCall(
        analystCtx,
        "m7-feed-source-enable",
        "POST",
        `${API}/customers/${customerId}/feed-sources/${sourceId}/status`,
        { enabled: true },
      ),
    );
    expect(enabled.enabled).toBe(true);
    const sync = await json<FeedSync>(
      await apiCall(
        analystCtx,
        "m7-feed-fetch",
        "POST",
        `${API}/customers/${customerId}/feed-sources/${sourceId}/fetch`,
      ),
    );
    expect(sync.enabled).toBe(true);
    expect(sync.fetched).toBeGreaterThan(0);
    expect(sync.stored).toBeGreaterThan(0);
  });

  await runStep("MCP source: a second fetch is idempotent", async () => {
    const sync = await json<FeedSync>(
      await apiCall(
        analystCtx,
        "m7-feed-fetch-again",
        "POST",
        `${API}/customers/${customerId}/feed-sources/${sourceId}/fetch`,
      ),
    );
    expect(sync.stored).toBe(0);
    expect(sync.duplicates).toBeGreaterThan(0);
  });

  await runStep("Feed: list immutable items", async () => {
    const items = await json<FeedItem[]>(
      await apiCall(analystCtx, "m7-feed-items", "GET", `${API}/customers/${customerId}/feed-items`),
    );
    const own = items.filter((item) => !knownItemIds.has(item.id));
    expect(own.length).toBeGreaterThan(0);
    expect(own[0]!.contentDigest).toMatch(/^[0-9a-f]{64}$/);
    expect(own[0]!.sourceId).toBeTruthy();
    itemId = own[0]!.id;
  });

  await runStep("Admiralty: the model writes a proposal only", async () => {
    const proposals = await json<Proposal[]>(
      await apiCall(analystCtx, "m7-feed-proposals", "POST", `${API}/customers/${customerId}/feed-proposals`, {
        itemId,
      }),
    );
    expect(proposals.length).toBeGreaterThan(0);
    expect(["rule", "ai"]).toContain(proposals[0]!.proposedBy);
    expect(proposals[0]!.credibility).toBeGreaterThanOrEqual(1);
    // The CAS token is the latest proposal row for the item (createdAt, then id),
    // not simply the first row the proposal call returned.
    const ordered = [...proposals].sort((left, right) =>
      left.createdAt === right.createdAt
        ? left.id.localeCompare(right.id)
        : left.createdAt.localeCompare(right.createdAt),
    );
    proposalId = ordered[ordered.length - 1]!.id;
  });

  await runStep("Admiralty: an analyst cannot record the decision", async () => {
    const denied = await apiCall(
      analystCtx,
      "m7-feed-decision-denied",
      "POST",
      `${API}/customers/${customerId}/feed-proposals/${proposalId}/decisions`,
      {
        proposalId,
        expectedRevisionId: proposalId,
        decision: "ACCEPT",
        reviewerId: analystId,
        rationale: "",
      },
    );
    expect(denied.status).toBe(403);
  });

  await runStep("Admiralty: the reviewer records the decision", async () => {
    const rating = await json<Rating>(
      await apiCall(
        reviewerCtx,
        "m7-feed-decision",
        "POST",
        `${API}/customers/${customerId}/feed-proposals/${proposalId}/decisions`,
        {
          proposalId,
          expectedRevisionId: proposalId,
          decision: "ACCEPT",
          reviewerId,
          rationale: "synthetic E2E review",
        },
      ),
    );
    expect(rating.decision).toBe("ACCEPTED");
    const ratings = await json<Rating[]>(
      await apiCall(reviewerCtx, "m7-feed-ratings", "GET", `${API}/customers/${customerId}/feed-ratings`),
    );
    expect(ratings.some((row) => row.id === rating.id)).toBe(true);
  });

  await runStep("Scope: a foreign customer is a 404, never a wider read", async () => {
    const foreign = await apiCall(
      limitedCtx,
      "m7-feed-foreign-scope",
      "GET",
      `${API}/customers/${foreignCustomerId}/feed-items`,
    );
    expect(foreign.status).toBe(404);
  });
});

test("M7-D: raw log upload, field suggestion and human approval", async () => {
  let threadId = "";
  let messageId = "";
  let uploadId = "";
  let suggestionId = "";

  await runStep("Onboarding: thread, message and bounded upload", async () => {
    const thread = await json<Thread>(
      await apiCall(stewardCtx, "m7-thread-create", "POST", `${API}/customers/${customerId}/onboarding/threads`, {
        title: "E2E raw log onboarding",
      }),
    );
    threadId = thread.id;
    const message = await json<Message>(
      await apiCall(
        stewardCtx,
        "m7-message-create",
        "POST",
        `${API}/customers/${customerId}/onboarding/threads/${threadId}/messages`,
        { threadId, role: "user", content: "synthetic firewall sample" },
      ),
    );
    messageId = message.id;
    const upload = await json<Upload>(
      await apiCall(
        stewardCtx,
        "m7-upload",
        "POST",
        `${API}/customers/${customerId}/onboarding/threads/${threadId}/messages/${messageId}/uploads`,
        {
          filename: "synthetic-firewall.log",
          contentType: "text/plain",
          contentBase64: Buffer.from(`${SYNTHETIC_LOG}\n`, "utf8").toString("base64"),
        },
      ),
    );
    expect(upload.digest).toMatch(/^[0-9a-f]{64}$/);
    uploadId = upload.id;
  });

  await runStep("Onboarding: the port proposes fields", async () => {
    const suggestion = await json<Suggestion>(
      await apiCall(
        stewardCtx,
        "m7-suggestion",
        "POST",
        `${API}/customers/${customerId}/onboarding/threads/${threadId}/uploads/${uploadId}/suggestions`,
        { sourceCategory: "firewall", product: null, maskIps: false, maskUsernames: false },
      ),
    );
    expect(suggestion.fields.map((field) => field.name)).toEqual(
      expect.arrayContaining(["srcip", "dstport", "action"]),
    );
    suggestionId = suggestion.id;
    const preview = await json<Preview>(
      await apiCall(
        stewardCtx,
        "m7-suggestion-preview",
        "GET",
        `${API}/customers/${customerId}/onboarding/suggestions/${suggestionId}/preview`,
      ),
    );
    expect(preview.entries.length).toBeGreaterThan(0);
    expect(preview.sourceDigest).toMatch(/^[0-9a-f]{64}$/);
  });

  await runStep("Onboarding: approval appends the inventory revision and declaration", async () => {
    const outcome = await json<OnboardingOutcome>(
      await apiCall(
        reviewerCtx,
        "m7-suggestion-decision",
        "POST",
        `${API}/customers/${customerId}/onboarding/suggestions/${suggestionId}/decisions`,
        {
          suggestionId,
          expectedRevisionId: suggestionId,
          decision: "ACCEPT",
          reviewerId,
          rationale: "synthetic E2E approval",
        },
      ),
    );
    expect(outcome.status).toBe("ACCEPTED");
    expect(outcome.inventoryRevisionId).not.toBeNull();
    expect(outcome.declarationRevisionId).not.toBeNull();
    expect(outcome.inventoryDigest).toMatch(/^[0-9a-f]{64}$/);
    expect(outcome.declarationDigest).toMatch(/^[0-9a-f]{64}$/);
    const inventory = await json<{ current_revision: { id: string } | null }>(
      await apiCall(stewardCtx, "m7-inventory-after", "GET", `${API}/customers/${customerId}/inventory`),
    );
    expect(inventory.current_revision?.id).toBe(outcome.inventoryRevisionId);
  });

  await runStep("Onboarding: the storage state is verifiable in SQL", async () => {
    const sql = executeSql(
      `SELECT
         (SELECT count(*) FROM customers.inventory_revisions WHERE customer_id = '${customerId}') AS inventory_revisions,
         (SELECT count(*) FROM m6.environment_declarations WHERE customer_id = '${customerId}') AS declarations,
         (SELECT count(*) FROM customers.revision_approvals WHERE customer_id = '${customerId}' AND entity_type = 'inventory' AND decision = 'APPROVED') AS approvals`,
    );
    writeArtifact("sql/m7-onboarding.txt", sql);
    expect(sql).toContain("inventory_revisions");
    expect(sql).not.toMatch(/\s0\s*\|\s*0\s*\|\s*0/);
  });
});

test("M7-D: agent version, human approval, budgeted mock run", async () => {
  let definitionId = "";
  let workerId = "";

  await runStep("Agents: an immutable definition starts PROPOSED", async () => {
    const definition = await json<AgentDefinition>(
      await apiCall(analystCtx, "m7-agent-definition", "POST", `${API}/customers/${customerId}/agents/definitions`, {
        name: "E2E triager",
        role: "intel_ingest_triager",
        systemPrompt: "Read the report only; never write.",
        model: "neutral-e2e-model",
        toolAllowlist: ["read_feed_item"],
        customerScope: customerId,
        guardrails: { humanGate: true },
        outputSchema: { type: "object", additionalProperties: false, properties: {} },
      }),
    );
    expect(definition.status).toBe("PROPOSED");
    expect(definition.version).toBe(1);
    definitionId = definition.id;
  });

  await runStep("Agents: only a reviewer approves the version", async () => {
    const denied = await apiCall(
      analystCtx,
      "m7-agent-decision-denied",
      "POST",
      `${API}/customers/${customerId}/agents/definitions/${definitionId}/decisions`,
      { expectedVersion: 1, decision: "ACCEPT", rationale: "" },
    );
    expect(denied.status).toBe(403);
    const approved = await json<AgentDefinition>(
      await apiCall(
        reviewerCtx,
        "m7-agent-decision",
        "POST",
        `${API}/customers/${customerId}/agents/definitions/${definitionId}/decisions`,
        { expectedVersion: 1, decision: "ACCEPT", rationale: "synthetic E2E approval" },
      ),
    );
    expect(approved.status).toBe("APPROVED");
  });

  await runStep("Agents: worker with explicit budget and a mock test-run", async () => {
    const worker = await json<Worker>(
      await apiCall(analystCtx, "m7-agent-worker", "POST", `${API}/customers/${customerId}/agents/workers`, {
        definitionId,
        definitionVersion: 1,
        trigger: "manual",
        limits: { maxTokens: 2000, maxCost: 0.001, maxToolCalls: 4, maxDurationSeconds: 30 },
      }),
    );
    expect(worker.trigger).toBe("manual");
    workerId = worker.id;
    const run = await json<AgentRun>(
      await apiCall(
        analystCtx,
        "m7-agent-test-run",
        "POST",
        `${API}/customers/${customerId}/agents/workers/${workerId}/test-run`,
        { workerId, inputDigest: "a".repeat(64), expectedDefinitionVersion: 1 },
      ),
    );
    expect(run.status).toBe("completed");
    expect(run.tokens).toBeGreaterThan(0);
    expect(run.inputDigest).toBe("a".repeat(64));
  });

  await runStep("Agents: an exhausted budget stops the run instead of overspending", async () => {
    const tight = await json<Worker>(
      await apiCall(analystCtx, "m7-agent-worker-tight", "POST", `${API}/customers/${customerId}/agents/workers`, {
        definitionId,
        definitionVersion: 1,
        trigger: "manual",
        limits: { maxTokens: 16, maxCost: 0.001, maxToolCalls: 4, maxDurationSeconds: 30 },
      }),
    );
    const stopped = await json<AgentRun>(
      await apiCall(
        analystCtx,
        "m7-agent-test-run-budget",
        "POST",
        `${API}/customers/${customerId}/agents/workers/${tight.id}/test-run`,
        { workerId: tight.id, inputDigest: "c".repeat(64), expectedDefinitionVersion: 1 },
      ),
    );
    expect(stopped.status).toBe("budget_stopped");
    expect(stopped.tokens).toBe(0);
    expect(stopped.toolCalls.length).toBe(0);
  });

  await runStep("Agents: the append-only run journal records the real run", async () => {
    const before = await json<AgentRun[]>(
      await apiCall(analystCtx, "m7-agent-runs-before", "GET", `${API}/customers/${customerId}/agents/runs`),
    );
    const run = await json<AgentRun>(
      await apiCall(analystCtx, "m7-agent-run", "POST", `${API}/customers/${customerId}/agents/runs`, {
        workerId,
        inputDigest: "b".repeat(64),
        expectedDefinitionVersion: 1,
      }),
    );
    const after = await json<AgentRun[]>(
      await apiCall(analystCtx, "m7-agent-runs-after", "GET", `${API}/customers/${customerId}/agents/runs`),
    );
    expect(after.length).toBe(before.length + 1);
    expect(after.some((row) => row.id === run.id)).toBe(true);
    writeArtifact("sql/m7-agent-runs.txt", `run_id=${run.id}\nstatus=${run.status}\n`);
  });
});
