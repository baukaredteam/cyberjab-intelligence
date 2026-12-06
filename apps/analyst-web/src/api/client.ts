import type { components } from "./generated";

export type Customer = components["schemas"]["CustomerSummary"];
export type IntelligenceItem = components["schemas"]["IntelligenceItem"];
export type MatchDetail = components["schemas"]["MatchDetail"];
export type MatchRevision = components["schemas"]["MatchRevisionOut"];
export type PreparedCard = components["schemas"]["PreparedCard"];
export type ApiErrorBody = components["schemas"]["ErrorEnvelope"];
export type Me = components["schemas"]["MeResponse"];
export type ProfileResponse = components["schemas"]["ProfileResponse"];
export type RevisionOut = components["schemas"]["RevisionOut"];
export type RevisionDetailOut = components["schemas"]["RevisionDetailOut"];
export type ApprovalOut = components["schemas"]["ApprovalOut"];
export type CustomerHistoryEntry = components["schemas"]["CustomerHistoryEntry"];
export type DiffResponse = components["schemas"]["DiffResponse"];
export type DiffEntry = components["schemas"]["DiffEntry"];
export type ImportIssue = components["schemas"]["ImportIssue"];
export type ImportPreview = components["schemas"]["ImportPreview"];
export type PirResponse = components["schemas"]["PirResponse"];
export type PirRequirement = components["schemas"]["PirRequirement"];
export type PirContent = components["schemas"]["PirContent"];
export type InventoryResponse = components["schemas"]["InventoryResponse"];
export type InventoryRevisionDetailOut = components["schemas"]["InventoryRevisionDetailOut"];
export type InventoryContent = components["schemas"]["InventoryContent"];
export type InventoryAsset = components["schemas"]["InventoryAsset"];
export type InventoryField = components["schemas"]["InventoryField"];
export type FieldCatalogEntryOut = components["schemas"]["FieldCatalogEntryOut"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly correlationId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function parseError(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => null)) as ApiErrorBody | null;
  return new ApiError(
    response.status,
    body?.code ?? "UNKNOWN",
    body?.message ?? response.statusText,
    body?.correlation_id,
  );
}

export type RequestContext = {
  readonly devEmail?: string;
};

function baseHeaders(context: RequestContext): Record<string, string> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (import.meta.env.DEV && context.devEmail) {
    headers["X-Dev-User"] = context.devEmail;
  }
  return headers;
}

export async function request<T>(
  path: string,
  context: RequestContext,
  params?: Record<string, string | number | undefined>,
): Promise<T> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== "") {
      query.set(key, String(value));
    }
  }
  const suffix = query.size > 0 ? `?${query.toString()}` : "";
  const response = await fetch(`${path}${suffix}`, { headers: baseHeaders(context) });
  if (!response.ok) {
    throw await parseError(response);
  }
  return (await response.json()) as T;
}

export async function postJson<T>(
  path: string,
  context: RequestContext,
  body: unknown,
): Promise<T> {
  return sendJson<T>("POST", path, context, body);
}

export async function patchJson<T>(
  path: string,
  context: RequestContext,
  body: unknown,
): Promise<T> {
  return sendJson<T>("PATCH", path, context, body);
}

async function sendJson<T>(
  method: "POST" | "PATCH",
  path: string,
  context: RequestContext,
  body: unknown,
): Promise<T> {
  const headers = { ...baseHeaders(context), "Content-Type": "application/json" };
  const response = await fetch(path, {
    method,
    headers,
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw await parseError(response);
  }
  return (await response.json()) as T;
}
