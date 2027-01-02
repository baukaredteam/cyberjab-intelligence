import {
  useCallback,
  useState,
} from "react";
import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import type { RequestContext } from "../../api/client";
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
import {
  createProfile,
  createRun,
  decideProfile,
  fetchMemory,
  fetchRunDetail,
  fetchRunStream,
  listProfiles,
  listProviderKeys,
  listTools,
  promoteRun,
} from "./multiagent-api";

export type MultiagentQueryContext = RequestContext & {
  readonly identity: string;
  readonly devEmail: string;
};

export const multiagentKeys = {
  profiles: (context: MultiagentQueryContext, customerId: string | null) =>
    ["multiagent-profiles", context.identity, customerId] as const,
  providerKeys: (context: MultiagentQueryContext, customerId: string | null) =>
    ["multiagent-provider-keys", context.identity, customerId] as const,
  tools: (context: MultiagentQueryContext, customerId: string | null) =>
    ["multiagent-tools", context.identity, customerId] as const,
  runDetail: (context: MultiagentQueryContext, customerId: string | null, runId: string | null) =>
    ["multiagent-run", context.identity, customerId, runId] as const,
  runStream: (context: MultiagentQueryContext, customerId: string | null, runId: string | null) =>
    ["multiagent-run-stream", context.identity, customerId, runId] as const,
  memory: (
    context: MultiagentQueryContext,
    customerId: string | null,
    profileId: string | null,
    profileVersion: number | null,
  ) => ["multiagent-memory", context.identity, customerId, profileId, profileVersion] as const,
};

function invalidateProfiles(
  queryClient: QueryClient,
  context: MultiagentQueryContext,
  customerId: string,
): void {
  void queryClient.invalidateQueries({ queryKey: multiagentKeys.profiles(context, customerId) });
}

export function useProfiles(
  customerId: string | null,
  context: MultiagentQueryContext,
): UseQueryResult<AgentProfileOut[]> {
  return useQuery({
    queryKey: multiagentKeys.profiles(context, customerId),
    queryFn: () => listProfiles(customerId ?? "", context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useProviderKeys(
  customerId: string | null,
  context: MultiagentQueryContext,
): UseQueryResult<ProviderKeysOut> {
  return useQuery({
    queryKey: multiagentKeys.providerKeys(context, customerId),
    queryFn: () => listProviderKeys(customerId ?? "", context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useTools(
  customerId: string | null,
  context: MultiagentQueryContext,
): UseQueryResult<ToolDescriptor[]> {
  return useQuery({
    queryKey: multiagentKeys.tools(context, customerId),
    queryFn: () => listTools(customerId ?? "", context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useRunDetail(
  customerId: string | null,
  runId: string | null,
  context: MultiagentQueryContext,
): UseQueryResult<CandidateRunDetailOut> {
  return useQuery({
    queryKey: multiagentKeys.runDetail(context, customerId, runId),
    queryFn: () => fetchRunDetail(customerId ?? "", runId ?? "", context),
    enabled: Boolean(customerId && runId),
    retry: false,
  });
}

export function useRunStream(
  customerId: string | null,
  runId: string | null,
  context: MultiagentQueryContext,
): UseQueryResult<ExecutionEvent[]> {
  return useQuery({
    queryKey: multiagentKeys.runStream(context, customerId, runId),
    queryFn: () => fetchRunStream(customerId ?? "", runId ?? "", context),
    enabled: Boolean(customerId && runId),
    retry: false,
  });
}

export type MemorySelection = {
  readonly id: string;
  readonly version: number;
};

export function useMemory(
  customerId: string | null,
  selection: MemorySelection | null,
  context: MultiagentQueryContext,
): UseQueryResult<AgentMemoryOut[]> {
  return useQuery({
    queryKey: multiagentKeys.memory(
      context,
      customerId,
      selection?.id ?? null,
      selection?.version ?? null,
    ),
    queryFn: () =>
      fetchMemory(customerId ?? "", selection?.id ?? "", selection?.version ?? 1, context),
    enabled: Boolean(customerId && selection),
    retry: false,
  });
}

export type CreateProfileVariables = {
  readonly customerId: string;
  readonly body: AgentProfileIn;
};

export function useCreateProfile(
  context: MultiagentQueryContext,
): UseMutationResult<AgentProfileOut, Error, CreateProfileVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) => createProfile(variables.customerId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateProfiles(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}

export type DecideProfileVariables = {
  readonly customerId: string;
  readonly profileId: string;
  readonly body: ProfileDecisionIn;
};

export function useDecideProfile(
  context: MultiagentQueryContext,
): UseMutationResult<AgentProfileOut, Error, DecideProfileVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      decideProfile(variables.customerId, variables.profileId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateProfiles(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}

export type CreateRunVariables = {
  readonly customerId: string;
  readonly body: CandidateRunIn;
};

export function useCreateRun(
  context: MultiagentQueryContext,
): UseMutationResult<CandidateRunOut, Error, CreateRunVariables> {
  return useMutation({
    mutationFn: (variables) => createRun(variables.customerId, variables.body, context),
    retry: false,
  });
}

export type PromoteRunVariables = {
  readonly customerId: string;
  readonly runId: string;
  readonly body: PromoteIn;
};

export function usePromoteRun(
  context: MultiagentQueryContext,
): UseMutationResult<PromotionOut, Error, PromoteRunVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      promoteRun(variables.customerId, variables.runId, variables.body, context),
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({
        queryKey: multiagentKeys.runDetail(context, variables.customerId, variables.runId),
      });
    },
    retry: false,
  });
}

const RUN_IDS_KEY = "multiagent.runIds";

function readRunIds(): string[] {
  try {
    if (typeof sessionStorage === "undefined") {
      return [];
    }
    const parsed: unknown = JSON.parse(sessionStorage.getItem(RUN_IDS_KEY) ?? "[]");
    return Array.isArray(parsed)
      ? parsed.filter((value): value is string => typeof value === "string")
      : [];
  } catch {
    // A corrupt or unavailable store must never break the page.
    return [];
  }
}

export type RunIdStore = {
  readonly runIds: readonly string[];
  readonly rememberRun: (runId: string) => void;
};

/** The M15-07 contract has no list endpoint for runs, so the created ids live on the client. */
export function useRunIds(): RunIdStore {
  const [runIds, setRunIds] = useState<string[]>(readRunIds);
  const rememberRun = useCallback((runId: string) => {
    setRunIds((previous) => {
      const next = previous.includes(runId) ? previous : [runId, ...previous];
      try {
        if (typeof sessionStorage !== "undefined") {
          sessionStorage.setItem(RUN_IDS_KEY, JSON.stringify(next));
        }
      } catch {
        // Storage is a convenience, never a requirement.
      }
      return next;
    });
  }, []);
  return { runIds, rememberRun };
}
