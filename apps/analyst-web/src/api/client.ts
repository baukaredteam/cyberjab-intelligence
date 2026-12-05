import type { paths } from "./generated";

export type Health =
  paths["/health"]["get"]["responses"]["200"]["content"]["application/json"];

export type ApiErrorBody = {
  readonly code: string;
  readonly message: string;
  readonly correlation_id: string;
};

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

export async function getHealth(): Promise<Health> {
  const response = await fetch("/health", { headers: { Accept: "application/json" } });
  if (!response.ok) {
    throw await parseError(response);
  }
  return (await response.json()) as Health;
}
