import type { components, paths } from "./generated";

type OkResponse<T> = T extends {
  responses: { 200: { content: { "application/json": infer R } } };
}
  ? R
  : never;

export type Me = OkResponse<paths["/api/analyst/v1/me"]["get"]>;
export type Customer = components["schemas"]["CustomerSummary"];
export type IntelligenceItem = components["schemas"]["IntelligenceItem"];
export type MatchDetail = components["schemas"]["MatchDetail"];
export type PreparedCard = components["schemas"]["PreparedCard"];
export type ApiErrorBody = components["schemas"]["ErrorEnvelope"];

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
  const headers: Record<string, string> = { Accept: "application/json" };
  if (import.meta.env.DEV && context.devEmail) {
    headers["X-Dev-User"] = context.devEmail;
  }
  const response = await fetch(`${path}${suffix}`, { headers });
  if (!response.ok) {
    throw await parseError(response);
  }
  return (await response.json()) as T;
}
