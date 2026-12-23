import type { components } from "../../api/generated";
import { postJson, request } from "../../api/client";

/** The shared V1 base; agent pages never build a path outside it. */
export const AGENTS_BASE = "/api/analyst/v1";

export type AgentDefinition = components["schemas"]["AgentDefinitionOut"];
export type AgentDefinitionIn = components["schemas"]["AgentDefinitionIn"];
export type AgentEnabled = components["schemas"]["AgentEnabledOut"];
export type AgentWorker = components["schemas"]["WorkerOut"];
export type AgentSession = components["schemas"]["AgentSessionOut"];
export type AnalystKeyStatus = components["schemas"]["AnalystKeyOut"];
export type AnalystKeyWrite = components["schemas"]["AnalystKeyWriteOut"];

type Context = { readonly devEmail: string };

function customerPath(customerId: string, suffix: string): string {
  return `${AGENTS_BASE}/customers/${customerId}${suffix}`;
}

export function listDefinitions(
  context: Context,
  customerId: string,
): Promise<AgentDefinition[]> {
  return request(customerPath(customerId, "/agents/definitions"), context);
}

export function listWorkers(
  context: Context,
  customerId: string,
): Promise<AgentWorker[]> {
  return request(customerPath(customerId, "/agents/workers"), context);
}

export function listSessions(
  context: Context,
  customerId: string,
): Promise<AgentSession[]> {
  return request(customerPath(customerId, "/agents/sessions"), context);
}

export function definitionEnabled(
  context: Context,
  customerId: string,
  definitionId: string,
): Promise<AgentEnabled> {
  return request(
    customerPath(customerId, `/agents/definitions/${definitionId}/enabled`),
    context,
  );
}

export function setDefinitionEnabled(
  context: Context,
  customerId: string,
  definitionId: string,
  enabled: boolean,
): Promise<AgentEnabled> {
  return postJson(
    customerPath(customerId, `/agents/definitions/${definitionId}/enabled`),
    context,
    { enabled },
  );
}

export function createDefinition(
  context: Context,
  customerId: string,
  body: AgentDefinitionIn,
): Promise<AgentDefinition> {
  return postJson(customerPath(customerId, "/agents/definitions"), context, body);
}

export function createDefinitionVersion(
  context: Context,
  customerId: string,
  definitionId: string,
  body: AgentDefinitionIn,
): Promise<AgentDefinition> {
  return postJson(
    customerPath(customerId, `/agents/definitions/${definitionId}/versions`),
    context,
    body,
  );
}

export function analystKeyStatus(
  context: Context,
  customerId: string,
): Promise<AnalystKeyStatus> {
  return request(customerPath(customerId, "/analyst-keys/me"), context);
}

export function writeAnalystKey(
  context: Context,
  customerId: string,
  apiKey: string,
): Promise<AnalystKeyWrite> {
  return postJson(customerPath(customerId, "/analyst-keys"), context, { apiKey });
}
