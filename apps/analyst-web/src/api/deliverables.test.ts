import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "./client";
import {
  createIntelNotification,
  describeError,
  fetchDeliverables,
  formatApiFailure,
  isAlreadyTriaged,
  triageFeedback,
} from "./deliverables";

const CUSTOMER_ID = "11111111-1111-4111-8111-111111111111";
const FEEDBACK_ID = "22222222-2222-4222-8222-222222222222";
const MATCH_REVISION_ID = "33333333-3333-4333-8333-333333333333";
const DEV_EMAIL = "analyst@cyberjab.local";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockFetch(response: Response) {
  const fetchMock = vi.fn(async () => response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("deliverables api", () => {
  it("fetches deliverables with the shared GET request and DEV identity header", async () => {
    const fetchMock = mockFetch(jsonResponse([{ id: "d1" }]));
    const rows = await fetchDeliverables({ devEmail: DEV_EMAIL });
    expect(rows).toEqual([{ id: "d1" }]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe("/api/analyst/v1/deliverables");
    expect(init.method).toBeUndefined();
    expect(init.headers).toEqual({
      Accept: "application/json",
      "X-Dev-User": DEV_EMAIL,
    });
  });

  it("omits X-Dev-User outside DEV or when no dev email is set", async () => {
    const fetchMock = mockFetch(jsonResponse([]));
    await fetchDeliverables({});
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.headers).toEqual({ Accept: "application/json" });
    const dev = import.meta.env.DEV;
    expect(dev).toBe(true);
  });

  it("surfaces GET failures as ApiError with status, code, message and correlation", async () => {
    mockFetch(
      jsonResponse(
        { code: "NOT_FOUND", message: "Not found", correlation_id: "cid-get" },
        404,
      ),
    );
    const error = await fetchDeliverables({ devEmail: DEV_EMAIL }).catch((cause) => cause);
    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.status).toBe(404);
    expect(apiError.code).toBe("NOT_FOUND");
    expect(apiError.message).toBe("Not found");
    expect(apiError.correlationId).toBe("cid-get");
  });

  it("posts an intel notification to the customer route", async () => {
    const created = { id: "n1", product_type: "INTEL_NOTIFICATION" };
    const fetchMock = mockFetch(jsonResponse(created));
    const body = {
      match_revision_id: MATCH_REVISION_ID,
      title: "Заголовок",
      body: "Текст уведомления",
    };
    const result = await createIntelNotification({ devEmail: DEV_EMAIL }, CUSTOMER_ID, body);
    expect(result).toEqual(created);
    const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe(
      `/api/analyst/v1/customers/${CUSTOMER_ID}/intel-notifications`,
    );
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-Dev-User": DEV_EMAIL,
    });
    expect(JSON.parse(String(init.body))).toEqual(body);
  });

  it("posts feedback triage to the feedback route and returns FeedbackOut", async () => {
    const triaged = { id: FEEDBACK_ID, status: "TRIAGED", verdict: "USEFUL" };
    const fetchMock = mockFetch(jsonResponse(triaged));
    const body = { verdict: "USEFUL" as const, note: "Полезный отчёт" };
    const result = await triageFeedback({ devEmail: DEV_EMAIL }, FEEDBACK_ID, body);
    expect(result).toEqual(triaged);
    const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(path).toBe(`/api/analyst/v1/feedback/${FEEDBACK_ID}/triage`);
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-Dev-User": DEV_EMAIL,
    });
    expect(JSON.parse(String(init.body))).toEqual(body);
  });

  it("throws ApiError carrying the backend reason for 409 conflict", async () => {
    mockFetch(
      jsonResponse(
        { code: "CONFLICT", message: "INVALID_PROVENANCE", correlation_id: "cid-409" },
        409,
      ),
    );
    const error = await createIntelNotification({ devEmail: DEV_EMAIL }, CUSTOMER_ID, {
      match_revision_id: MATCH_REVISION_ID,
      title: "T",
      body: "B",
    }).catch((cause) => cause);
    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.status).toBe(409);
    expect(apiError.code).toBe("CONFLICT");
    expect(apiError.message).toBe("INVALID_PROVENANCE");
    expect(apiError.correlationId).toBe("cid-409");
  });

  it("falls back to status text when the error body is not JSON", async () => {
    const fetchMock = vi.fn(
      async () => new Response("upstream down", { status: 503, statusText: "Service Unavailable" }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const error = await triageFeedback({ devEmail: DEV_EMAIL }, FEEDBACK_ID, {
      verdict: "USEFUL",
    }).catch((cause) => cause);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(503);
    expect((error as ApiError).code).toBe("UNKNOWN");
  });
});

describe("error formatting", () => {
  it.each([
    [409, { code: "CONFLICT", message: "PROVENANCE_MISMATCH" }, "Провенанс не подтверждён (PROVENANCE_MISMATCH)"],
    [409, { code: "CONFLICT", message: "NOT_APPROVED" }, "Ревизия не утверждена человеком (NOT_APPROVED)"],
    [409, { code: "CONFLICT", message: "STALE_REVISION" }, "Ревизия устарела (STALE_REVISION)"],
    [409, { code: "CONFLICT", message: "FEEDBACK_ALREADY_TRIAGED" }, "Обратная связь уже обработана (FEEDBACK_ALREADY_TRIAGED)"],
    [409, { code: "CONFLICT", message: "INVALID_PROVENANCE" }, "Провенанс не подтверждён (INVALID_PROVENANCE)"],
    [403, { code: "FORBIDDEN", message: "Forbidden" }, "Недостаточно прав (FORBIDDEN)"],
    [404, { code: "NOT_FOUND", message: "Not found" }, "Не найдено (NOT_FOUND)"],
    [422, { code: "VALIDATION", message: "Validation failed" }, "Некорректные данные запроса (VALIDATION)"],
  ])("formats %i %j readably and keeps the code", (status, body, expected) => {
    expect(formatApiFailure(status, body)).toBe(expected);
  });

  it("appends correlation_id and falls back for unknown errors", () => {
    expect(
      formatApiFailure(409, {
        code: "CONFLICT",
        message: "PROVENANCE_MISMATCH",
        correlation_id: "cid-1",
      }),
    ).toBe("Провенанс не подтверждён (PROVENANCE_MISMATCH) · cid-1");
    expect(formatApiFailure(500, null)).toBe("Ошибка запроса");
    expect(formatApiFailure(500, null, "Ошибка экспорта")).toBe("Ошибка экспорта");
    expect(formatApiFailure(500, { code: "INTERNAL", message: "Internal server error" })).toBe(
      "Internal server error (INTERNAL)",
    );
  });

  it("describeError maps known reasons into a readable ApiError with correlation", () => {
    const error = describeError(new ApiError(409, "CONFLICT", "INVALID_PROVENANCE", "cid-9"));
    expect(error.message).toBe("Провенанс не подтверждён (INVALID_PROVENANCE)");
    expect(error.code).toBe("INVALID_PROVENANCE");
    expect(error.status).toBe(409);
    expect(error.correlationId).toBe("cid-9");
    expect(describeError(new Error("network down")).message).toBe("network down");
  });

  it("detects FEEDBACK_ALREADY_TRIAGED conflicts only", () => {
    expect(isAlreadyTriaged(new ApiError(409, "CONFLICT", "FEEDBACK_ALREADY_TRIAGED"))).toBe(true);
    expect(isAlreadyTriaged(new ApiError(409, "CONFLICT", "STALE_REVISION"))).toBe(false);
    expect(isAlreadyTriaged(new ApiError(404, "NOT_FOUND", "Feedback task not found"))).toBe(false);
    expect(isAlreadyTriaged(new Error("FEEDBACK_ALREADY_TRIAGED"))).toBe(false);
  });
});
