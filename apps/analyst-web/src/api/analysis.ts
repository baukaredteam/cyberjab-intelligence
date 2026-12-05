import { request, type RequestContext } from "./client";
import type { components } from "./generated";

export type Analysis = components["schemas"]["AnalysisResponse"];
export type HistoryEntry = components["schemas"]["HistoryEntry"];
export type HypothesisRevision = components["schemas"]["HypothesisRevisionOut"];

const API = "/api/analyst/v1";

async function send<T>(
  context: RequestContext,
  path: string,
  method: "POST" | "PATCH",
  body: unknown,
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  if (import.meta.env.DEV && context.devEmail) {
    headers["X-Dev-User"] = context.devEmail;
  }
  const response = await fetch(`${API}${path}`, {
    method,
    headers,
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = (await response.json().catch(() => null)) as
      | { message?: string; correlation_id?: string }
      | null;
    throw new Error(
      `${error?.message ?? "Ошибка запроса"} (${response.status})` +
        (error?.correlation_id ? ` · ${error.correlation_id}` : ""),
    );
  }
  return (await response.json()) as T;
}

export function startAnalysis(
  context: RequestContext,
  body: {
    match_revision_id: string;
    title: string;
    statement: string;
    rationale: string;
  },
): Promise<Analysis> {
  // Idempotent per match revision on the server: repeated calls return the same analysis.
  return send<Analysis>(context, "/analyses", "POST", body);
}

export function editHypothesis(
  context: RequestContext,
  analysisId: string,
  body: {
    expected_revision: number;
    statement: string;
    rationale: string;
    alternatives: string;
    criteria: string;
  },
): Promise<Analysis> {
  return send<Analysis>(context, `/analyses/${analysisId}/hypothesis`, "PATCH", body);
}

export function submitHypothesis(
  context: RequestContext,
  analysisId: string,
  expectedRevision: number,
): Promise<Analysis> {
  return send<Analysis>(context, `/analyses/${analysisId}/submit`, "POST", {
    expected_revision: expectedRevision,
  });
}

export function fetchHistory(
  context: RequestContext,
  analysisId: string,
): Promise<HistoryEntry[]> {
  return request<HistoryEntry[]>(`${API}/analyses/${analysisId}/history`, context);
}
