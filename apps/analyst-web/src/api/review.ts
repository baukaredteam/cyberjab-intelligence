import { request, type RequestContext } from "./client";
import type { components } from "./generated";

export type ReviewQueueItem = components["schemas"]["ReviewQueueItem"];
export type Product = components["schemas"]["ProductOut"];
export type Decision = "APPROVE" | "REJECT" | "REQUEST_CHANGES";

const API = "/api/analyst/v1";

async function send<T>(
  context: RequestContext,
  path: string,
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
    method: "POST",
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
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function fetchReviewQueue(context: RequestContext): Promise<ReviewQueueItem[]> {
  return request<ReviewQueueItem[]>(`${API}/reviews/queue`, context);
}

export function decide(
  context: RequestContext,
  analysisId: string,
  revisionId: string,
  decision: Decision,
  rationale: string,
): Promise<unknown> {
  return send(context, `/analyses/${analysisId}/review-decisions`, {
    revision_id: revisionId,
    decision,
    rationale,
  });
}

export function createProductDraft(
  context: RequestContext,
  analysisId: string,
  title: string,
  body: string,
): Promise<Product> {
  return send(context, "/products", { analysis_id: analysisId, title, body });
}

export function fetchProducts(context: RequestContext): Promise<Product[]> {
  return request<Product[]>(`${API}/products`, context);
}
