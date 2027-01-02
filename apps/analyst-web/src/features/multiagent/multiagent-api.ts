import type { RequestContext } from "../../api/client";
import { postJson, request } from "../../api/client";
import type {
  AgentMemoryOut,
  AgentProfileIn,
  AgentProfileOut,
  CandidateRunDetailOut,
  CandidateRunIn,
  CandidateRunOut,
  ExecutionEvent,
  ProfileDecisionIn,
  PromotionOut,
  PromoteIn,
  ProviderKeysOut,
  ToolDescriptor,
} from "./contracts";

const API = "/api/analyst/v1";

function customerPath(customerId: string, suffix: string): string {
  return `${API}/customers/${customerId}/multiagent${suffix}`;
}

export function listProfiles(
  customerId: string,
  context: RequestContext,
): Promise<AgentProfileOut[]> {
  return request<AgentProfileOut[]>(customerPath(customerId, "/profiles"), context);
}

export function createProfile(
  customerId: string,
  body: AgentProfileIn,
  context: RequestContext,
): Promise<AgentProfileOut> {
  return postJson<AgentProfileOut>(customerPath(customerId, "/profiles"), context, body);
}

export function decideProfile(
  customerId: string,
  profileId: string,
  body: ProfileDecisionIn,
  context: RequestContext,
): Promise<AgentProfileOut> {
  return postJson<AgentProfileOut>(
    customerPath(customerId, `/profiles/${profileId}:decide`),
    context,
    body,
  );
}

export function listProviderKeys(
  customerId: string,
  context: RequestContext,
): Promise<ProviderKeysOut> {
  return request<ProviderKeysOut>(customerPath(customerId, "/provider-keys"), context);
}

export function listTools(
  customerId: string,
  context: RequestContext,
): Promise<ToolDescriptor[]> {
  return request<ToolDescriptor[]>(customerPath(customerId, "/tools"), context);
}

export function createRun(
  customerId: string,
  body: CandidateRunIn,
  context: RequestContext,
): Promise<CandidateRunOut> {
  return postJson<CandidateRunOut>(customerPath(customerId, "/runs"), context, body);
}

export function fetchRunDetail(
  customerId: string,
  runId: string,
  context: RequestContext,
): Promise<CandidateRunDetailOut> {
  return request<CandidateRunDetailOut>(customerPath(customerId, `/runs/${runId}`), context);
}

export function fetchRunStream(
  customerId: string,
  runId: string,
  context: RequestContext,
): Promise<ExecutionEvent[]> {
  return request<ExecutionEvent[]>(
    customerPath(customerId, `/runs/${runId}/stream`),
    context,
  );
}

export function fetchMemory(
  customerId: string,
  profileId: string,
  profileVersion: number,
  context: RequestContext,
): Promise<AgentMemoryOut[]> {
  return request<AgentMemoryOut[]>(customerPath(customerId, "/memory"), context, {
    profileId,
    profileVersion,
  });
}

export function promoteRun(
  customerId: string,
  runId: string,
  body: PromoteIn,
  context: RequestContext,
): Promise<PromotionOut> {
  return postJson<PromotionOut>(
    customerPath(customerId, `/runs/${runId}:promote`),
    context,
    body,
  );
}
