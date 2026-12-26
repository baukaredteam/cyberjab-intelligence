import { ApiError, request, type RequestContext } from "./client";
import type { components } from "./generated";

export type DeliverableOut = components["schemas"]["DeliverableOut"];
export type DeliverableRevisionOut = components["schemas"]["DeliverableRevisionOut"];
export type HarnessArtifactRefOut = components["schemas"]["HarnessArtifactRefOut"];
export type IntelNotificationOut = components["schemas"]["IntelNotificationOut"];
export type IntelNotificationRequest = components["schemas"]["IntelNotificationRequest"];
export type FeedbackOut = components["schemas"]["FeedbackOut"];
export type FeedbackTriageRequest = components["schemas"]["FeedbackTriageRequest"];
export type DeliveryOut = components["schemas"]["DeliveryOut"];
export type SourceRefOut = components["schemas"]["SourceRefOut"];
export type ProductType = DeliverableOut["product_type"];
export type TriageVerdict = FeedbackTriageRequest["verdict"];

const API = "/api/analyst/v1";

export type ErrorBody = {
  readonly code?: string;
  readonly message?: string;
  readonly correlation_id?: string;
};

const ERROR_LABELS: Record<string, string> = {
  INVALID_PROVENANCE: "Провенанс не подтверждён",
  PROVENANCE_MISMATCH: "Провенанс не подтверждён",
  NOT_APPROVED: "Ревизия не утверждена человеком",
  STALE_REVISION: "Ревизия устарела",
  FEEDBACK_ALREADY_TRIAGED: "Обратная связь уже обработана",
  FORBIDDEN: "Недостаточно прав",
  NOT_FOUND: "Не найдено",
  VALIDATION: "Некорректные данные запроса",
};

function knownReason(body: ErrorBody | null): string | null {
  if (body?.message && ERROR_LABELS[body.message]) return body.message;
  if (body?.code && ERROR_LABELS[body.code]) return body.code;
  return null;
}

export function formatApiFailure(
  status: number,
  body: ErrorBody | null,
  fallback = "Ошибка запроса",
): string {
  const reason = knownReason(body);
  let text: string;
  if (reason) {
    text = `${ERROR_LABELS[reason]} (${reason})`;
  } else if (body?.message && body.code) {
    text = `${body.message} (${body.code})`;
  } else if (body?.message) {
    text = `${body.message} (${status})`;
  } else if (body?.code) {
    text = `${body.code} (${status})`;
  } else {
    text = fallback;
  }
  return body?.correlation_id ? `${text} · ${body.correlation_id}` : text;
}

export function describeError(cause: unknown, fallback = "Ошибка запроса"): ApiError {
  if (cause instanceof ApiError) {
    const reason = knownReason({ code: cause.code, message: cause.message });
    if (reason) {
      return new ApiError(
        cause.status,
        reason,
        `${ERROR_LABELS[reason]} (${reason})`,
        cause.correlationId,
      );
    }
    return cause;
  }
  return new ApiError(0, "UNKNOWN", cause instanceof Error ? cause.message : fallback);
}

export function isAlreadyTriaged(cause: unknown): boolean {
  return (
    cause instanceof ApiError &&
    cause.status === 409 &&
    (cause.message === "FEEDBACK_ALREADY_TRIAGED" || cause.code === "FEEDBACK_ALREADY_TRIAGED")
  );
}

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
    const error = (await response.json().catch(() => null)) as ErrorBody | null;
    throw new ApiError(
      response.status,
      error?.code ?? "UNKNOWN",
      error?.message ?? response.statusText,
      error?.correlation_id,
    );
  }
  return (await response.json()) as T;
}

export function fetchDeliverables(context: RequestContext): Promise<DeliverableOut[]> {
  return request<DeliverableOut[]>(`${API}/deliverables`, context);
}

export function createIntelNotification(
  context: RequestContext,
  customerId: string,
  body: IntelNotificationRequest,
): Promise<IntelNotificationOut> {
  return send<IntelNotificationOut>(
    context,
    `/customers/${encodeURIComponent(customerId)}/intel-notifications`,
    body,
  );
}

export function triageFeedback(
  context: RequestContext,
  feedbackId: string,
  body: FeedbackTriageRequest,
): Promise<FeedbackOut> {
  return send<FeedbackOut>(
    context,
    `/feedback/${encodeURIComponent(feedbackId)}/triage`,
    body,
  );
}
