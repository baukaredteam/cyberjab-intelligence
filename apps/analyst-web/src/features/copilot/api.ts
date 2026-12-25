import { patchJson, postJson, request, type RequestContext } from "../../api/client";
import type { components } from "../../api/generated";

const API = "/api/analyst/v1";

export type CopilotAgent = components["schemas"]["CopilotAgentOut"];
export type CopilotContextRef = components["schemas"]["CopilotContextRef"];
export type CopilotMessage = components["schemas"]["CopilotMessageOut"];
export type CopilotSession = components["schemas"]["CopilotSessionOut"];
export type CopilotSuggestion = components["schemas"]["CopilotSuggestionOut"];
export type CopilotSuggestionTargetKind = CopilotSuggestion["targetKind"];
export type CopilotTurn = components["schemas"]["CopilotTurnOut"];
export type CopilotMessageIn = components["schemas"]["CopilotMessageIn"];
export type CopilotSessionCreateIn = components["schemas"]["CopilotSessionCreateIn"];
export type CopilotSessionPatchIn = components["schemas"]["CopilotSessionPatchIn"];
export type CopilotSuggestionDecisionIn = components["schemas"]["CopilotSuggestionDecisionIn"];

export type CopilotEntryContext =
  | { readonly kind: "CLIENT" }
  | {
      readonly kind: "REPORT";
      readonly reportId: string;
      readonly reportRevisionId: string;
      readonly reportDigest: string;
    }
  | { readonly kind: "HUNT_HYPOTHESIS"; readonly huntHypothesisId: string }
  | { readonly kind: "HARNESS_RUN"; readonly harnessRunId: string }
  | { readonly kind: "FIELD_ONBOARDING"; readonly onboardingThreadId: string };

function copilotBase(customerId: string): string {
  return `${API}/customers/${customerId}/copilot`;
}

export function copilotTitle(text: string, fallback = "Copilot"): string {
  const normalized = text.replace(/\s+/g, " ").trim();
  return (normalized || fallback).slice(0, 120);
}

export function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map((item) => canonicalJson(item)).join(",")}]`;
  }
  if (value !== null && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(record[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value ?? null);
}

async function sha256Hex(text: string): Promise<string> {
  const bytes = new TextEncoder().encode(text);
  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, "0"))
    .join("");
}

export async function buildCopilotContext(
  input: CopilotEntryContext,
): Promise<CopilotContextRef> {
  if (input.kind === "CLIENT") {
    return { kind: "CLIENT" };
  }
  if (input.kind === "REPORT") {
    if (!input.reportId || !input.reportRevisionId || !input.reportDigest) {
      throw new Error("Не хватает данных отчёта для контекста Copilot.");
    }
    const payload = {
      kind: input.kind,
      reportId: input.reportId,
      reportRevisionId: input.reportRevisionId,
      reportDigest: input.reportDigest,
    };
    return { ...payload, digest: await sha256Hex(canonicalJson(payload)) };
  }
  if (input.kind === "HUNT_HYPOTHESIS") {
    if (!input.huntHypothesisId) {
      throw new Error("Не хватает идентификатора гипотезы для контекста Copilot.");
    }
    const payload = { kind: input.kind, huntHypothesisId: input.huntHypothesisId };
    return { ...payload, digest: await sha256Hex(canonicalJson(payload)) };
  }
  if (input.kind === "HARNESS_RUN") {
    if (!input.harnessRunId) {
      throw new Error("Не хватает идентификатора run для контекста Copilot.");
    }
    const payload = { kind: input.kind, harnessRunId: input.harnessRunId };
    return { ...payload, digest: await sha256Hex(canonicalJson(payload)) };
  }
  if (!input.onboardingThreadId) {
    throw new Error("Не хватает треда онбординга для контекста Copilot.");
  }
  const payload = { kind: input.kind, onboardingThreadId: input.onboardingThreadId };
  return { ...payload, digest: await sha256Hex(canonicalJson(payload)) };
}

export async function fetchCopilotAgents(
  customerId: string,
  context: RequestContext,
): Promise<CopilotAgent[]> {
  const out = await request<{ agents?: CopilotAgent[] }>(
    `${copilotBase(customerId)}/agents`,
    context,
  );
  return out.agents ?? [];
}

export async function fetchCopilotSessions(
  customerId: string,
  context: RequestContext,
  status: "ALL" | "OPEN" | "ARCHIVED" = "ALL",
): Promise<CopilotSession[]> {
  const out = await request<{ items?: CopilotSession[] }>(
    `${copilotBase(customerId)}/sessions`,
    context,
    { status },
  );
  return out.items ?? [];
}

export function fetchCopilotSession(
  customerId: string,
  sessionId: string,
  context: RequestContext,
): Promise<CopilotSession> {
  return request<CopilotSession>(
    `${copilotBase(customerId)}/sessions/${sessionId}`,
    context,
  );
}

export async function fetchCopilotMessages(
  customerId: string,
  sessionId: string,
  context: RequestContext,
  afterSeq = 0,
): Promise<CopilotMessage[]> {
  const out = await request<{ items?: CopilotMessage[] }>(
    `${copilotBase(customerId)}/sessions/${sessionId}/messages`,
    context,
    { afterSeq },
  );
  return out.items ?? [];
}

export function createCopilotSession(
  customerId: string,
  body: CopilotSessionCreateIn,
  context: RequestContext,
): Promise<CopilotSession> {
  return postJson<CopilotSession>(`${copilotBase(customerId)}/sessions`, context, body);
}

export function patchCopilotSession(
  customerId: string,
  sessionId: string,
  body: CopilotSessionPatchIn,
  context: RequestContext,
): Promise<CopilotSession> {
  return patchJson<CopilotSession>(
    `${copilotBase(customerId)}/sessions/${sessionId}`,
    context,
    body,
  );
}

export function sendCopilotMessage(
  customerId: string,
  sessionId: string,
  body: CopilotMessageIn,
  context: RequestContext,
): Promise<CopilotTurn> {
  return postJson<CopilotTurn>(
    `${copilotBase(customerId)}/sessions/${sessionId}/messages`,
    context,
    body,
  );
}

export function applyCopilotSuggestion(
  customerId: string,
  suggestionId: string,
  expectedDigest: string,
  context: RequestContext,
): Promise<CopilotSuggestion> {
  const body: CopilotSuggestionDecisionIn = { expectedDigest };
  return postJson<CopilotSuggestion>(
    `${copilotBase(customerId)}/suggestions/${suggestionId}/apply`,
    context,
    body,
  );
}

export function discardCopilotSuggestion(
  customerId: string,
  suggestionId: string,
  expectedDigest: string,
  context: RequestContext,
): Promise<CopilotSuggestion> {
  const body: CopilotSuggestionDecisionIn = { expectedDigest };
  return postJson<CopilotSuggestion>(
    `${copilotBase(customerId)}/suggestions/${suggestionId}/discard`,
    context,
    body,
  );
}
