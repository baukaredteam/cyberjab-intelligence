import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type QueryClient,
  type QueryKey,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import type { RequestContext } from "../../api/client";
import {
  advanceHarnessRun,
  cancelHarnessRun,
  createHarnessRun,
  decideHarnessH1,
  decideHarnessH2,
  decideHarnessH3,
  fetchHarnessRuns,
  fetchReportRunContext,
  fetchRunTimeline,
  recordHarnessOutcome,
  type AdvanceOut,
  type AdvanceRequest,
  type H1DecisionOut,
  type H1DecisionRequest,
  type H2DecisionOut,
  type H2DecisionRequest,
  type H3DecisionOut,
  type H3DecisionRequest,
  type HuntOutcomeIntake,
  type OutcomeRecordOut,
  type RunContextDraft,
  type RunCreateRequest,
  type RunTimelineView,
  type RunView,
} from "./api";

export type HarnessQueryContext = RequestContext & {
  readonly identity: string;
  readonly devEmail: string;
};

export const harnessKeys = {
  runs: (context: HarnessQueryContext, customerId: string | null) =>
    ["harness-runs", context.identity, customerId] as const,
  timeline: (
    context: HarnessQueryContext,
    customerId: string | null,
    runId: string | null,
  ) => ["harness-timeline", context.identity, customerId, runId] as const,
  reportContext: (
    context: HarnessQueryContext,
    customerId: string | null,
    reportId: string | null,
  ) => ["harness-report-context", context.identity, customerId, reportId] as const,
};

export function harnessInvalidationKeys(
  context: HarnessQueryContext,
  customerId: string,
  runId?: string,
): readonly QueryKey[] {
  const keys: QueryKey[] = [["harness-runs", context.identity, customerId]];
  if (runId !== undefined) {
    keys.push(harnessKeys.timeline(context, customerId, runId));
  }
  keys.push(["hunt-queue", context.identity, customerId]);
  keys.push(["hunt-hypothesis", context.identity, customerId]);
  return keys;
}

function invalidateHarness(
  queryClient: QueryClient,
  context: HarnessQueryContext,
  customerId: string,
  runId?: string,
): void {
  for (const queryKey of harnessInvalidationKeys(context, customerId, runId)) {
    void queryClient.invalidateQueries({ queryKey });
  }
}

export function useHarnessRuns(
  customerId: string | null,
  context: HarnessQueryContext,
): UseQueryResult<RunView[]> {
  return useQuery({
    queryKey: harnessKeys.runs(context, customerId),
    queryFn: () => fetchHarnessRuns(customerId ?? "", context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useHarnessTimeline(
  customerId: string | null,
  runId: string | null,
  context: HarnessQueryContext,
): UseQueryResult<RunTimelineView> {
  return useQuery({
    queryKey: harnessKeys.timeline(context, customerId, runId),
    queryFn: () => fetchRunTimeline(customerId ?? "", runId ?? "", context),
    enabled: Boolean(customerId && runId),
    retry: false,
  });
}

export type HarnessTimelinesState = {
  readonly timelines: Map<string, RunTimelineView>;
  readonly pendingRunIds: readonly string[];
  readonly failedRunIds: readonly string[];
  readonly retry: () => void;
};

export function useHarnessTimelines(
  customerId: string | null,
  runIds: readonly string[],
  context: HarnessQueryContext,
): HarnessTimelinesState {
  const results = useQueries({
    queries: runIds.map((runId) => ({
      queryKey: harnessKeys.timeline(context, customerId, runId),
      queryFn: () => fetchRunTimeline(customerId ?? "", runId, context),
      enabled: Boolean(customerId && runId),
      retry: false,
    })),
  });
  const timelines = new Map<string, RunTimelineView>();
  const pendingRunIds: string[] = [];
  const failedRunIds: string[] = [];
  const failedQueries: UseQueryResult<RunTimelineView, Error>[] = [];
  runIds.forEach((runId, index) => {
    const result = results[index];
    if (result?.data) {
      timelines.set(runId, result.data);
    } else if (result?.isError) {
      failedRunIds.push(runId);
      failedQueries.push(result);
    } else {
      pendingRunIds.push(runId);
    }
  });
  const retry = () => {
    for (const query of failedQueries) {
      void query.refetch();
    }
  };
  return { timelines, pendingRunIds, failedRunIds, retry };
}

export function useReportRunContext(
  customerId: string | null,
  reportId: string | null,
  context: HarnessQueryContext,
): UseQueryResult<RunContextDraft> {
  return useQuery({
    queryKey: harnessKeys.reportContext(context, customerId, reportId),
    queryFn: () => fetchReportRunContext(customerId ?? "", reportId ?? "", context),
    enabled: Boolean(customerId && reportId),
    retry: false,
  });
}

export type HarnessMutationVariables = {
  readonly customerId: string;
};

export function useCreateHarnessRun(
  context: HarnessQueryContext,
): UseMutationResult<RunView, Error, HarnessMutationVariables & { readonly body: RunCreateRequest }> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      createHarnessRun(variables.customerId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateHarness(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}

export function useAdvanceHarnessRun(
  context: HarnessQueryContext,
): UseMutationResult<
  AdvanceOut,
  Error,
  HarnessMutationVariables & { readonly runId: string; readonly body: AdvanceRequest }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      advanceHarnessRun(variables.customerId, variables.runId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateHarness(queryClient, context, variables.customerId, variables.runId);
    },
    retry: false,
  });
}

export function useCancelHarnessRun(
  context: HarnessQueryContext,
): UseMutationResult<
  RunView,
  Error,
  HarnessMutationVariables & { readonly runId: string; readonly reasonCode: string }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      cancelHarnessRun(
        variables.customerId,
        variables.runId,
        { reasonCode: variables.reasonCode },
        context,
      ),
    onSuccess: (_data, variables) => {
      invalidateHarness(queryClient, context, variables.customerId, variables.runId);
    },
    retry: false,
  });
}

export function useRecordHarnessOutcome(
  context: HarnessQueryContext,
): UseMutationResult<
  OutcomeRecordOut,
  Error,
  HarnessMutationVariables & { readonly runId: string; readonly body: HuntOutcomeIntake }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      recordHarnessOutcome(variables.customerId, variables.runId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateHarness(queryClient, context, variables.customerId, variables.runId);
    },
    retry: false,
  });
}

export function useDecideHarnessH1(
  context: HarnessQueryContext,
): UseMutationResult<
  H1DecisionOut,
  Error,
  HarnessMutationVariables & {
    readonly runId: string;
    readonly hypothesisId: string;
    readonly body: H1DecisionRequest;
  }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      decideHarnessH1(variables.customerId, variables.runId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateHarness(queryClient, context, variables.customerId, variables.runId);
    },
    retry: false,
  });
}

export function useDecideHarnessH2(
  context: HarnessQueryContext,
): UseMutationResult<
  H2DecisionOut,
  Error,
  HarnessMutationVariables & { readonly runId: string; readonly body: H2DecisionRequest }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      decideHarnessH2(variables.customerId, variables.runId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateHarness(queryClient, context, variables.customerId, variables.runId);
    },
    retry: false,
  });
}

export function useDecideHarnessH3(
  context: HarnessQueryContext,
): UseMutationResult<
  H3DecisionOut,
  Error,
  HarnessMutationVariables & { readonly runId: string; readonly body: H3DecisionRequest }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      decideHarnessH3(variables.customerId, variables.runId, variables.body, context),
    onSuccess: (_data, variables) => {
      invalidateHarness(queryClient, context, variables.customerId, variables.runId);
    },
    retry: false,
  });
}
