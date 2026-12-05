import { request as playwrightRequest, type APIRequestContext } from "@playwright/test";

import { backendUrl } from "./env";
import { writeJsonArtifact } from "./evidence";

export type ApiResult = {
  status: number;
  body: unknown;
  headers: Record<string, string>;
};

export async function apiContext(email: string): Promise<APIRequestContext> {
  return playwrightRequest.newContext({
    baseURL: backendUrl,
    extraHTTPHeaders: {
      "X-Dev-User": email,
      Accept: "application/json",
    },
  });
}

export async function apiCall(
  context: APIRequestContext,
  label: string,
  method: "GET" | "POST" | "PATCH",
  path: string,
  data?: Record<string, unknown>,
): Promise<ApiResult> {
  const response = await context.fetch(path, data ? { method, data } : { method });
  const text = await response.text();
  let body: unknown = text;
  try {
    body = text.length > 0 ? JSON.parse(text) : null;
  } catch {
    // Keep non-JSON text.
  }
  const result: ApiResult = {
    status: response.status(),
    body,
    headers: response.headers(),
  };
  writeJsonArtifact(`api-json/${label}.json`, { request: { method, path }, response: result });
  return result;
}
