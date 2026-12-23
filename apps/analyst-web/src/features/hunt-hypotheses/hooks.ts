import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import type { RequestContext } from "../../api/client";
import {
  decideHuntHypothesis,
  fetchHuntHypothesis,
  fetchHuntQueue,
  type HuntDecisionRequest,
  type HuntHypothesisView,
  type HuntReviewOut,
} from "./api";

export type HuntQueryContext = RequestContext & {
  readonly identity: string;
};

function queueKey(context: HuntQueryContext, customerId: string | null) {
  return ["hunt-queue", context.identity, customerId] as const;
}

function detailKey(
  context: HuntQueryContext,
  customerId: string | null,
  hypothesisId: string | null,
) {
  return ["hunt-hypothesis", context.identity, customerId, hypothesisId] as const;
}

export function useHuntQueue(
  customerId: string | null,
  context: HuntQueryContext,
): UseQueryResult<HuntHypothesisView[]> {
  return useQuery({
    queryKey: queueKey(context, customerId),
    queryFn: () => fetchHuntQueue(customerId ?? "", context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useHuntHypothesis(
  customerId: string | null,
  hypothesisId: string | null,
  context: HuntQueryContext,
): UseQueryResult<HuntHypothesisView> {
  return useQuery({
    queryKey: detailKey(context, customerId, hypothesisId),
    queryFn: () => fetchHuntHypothesis(customerId ?? "", hypothesisId ?? "", context),
    enabled: Boolean(customerId && hypothesisId),
    retry: false,
  });
}

export type DecideHuntVariables = {
  readonly customerId: string;
  readonly hypothesisId: string;
  readonly body: HuntDecisionRequest;
};

export function useDecideHuntHypothesis(
  context: HuntQueryContext,
): UseMutationResult<HuntReviewOut, Error, DecideHuntVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: DecideHuntVariables) =>
      decideHuntHypothesis(
        variables.customerId,
        variables.hypothesisId,
        variables.body,
        context,
      ),
    onSuccess: (_out, variables) => {
      void queryClient.invalidateQueries({
        queryKey: ["hunt-queue", context.identity, variables.customerId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["hunt-hypothesis", context.identity, variables.customerId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["hunt-hypothesis", context.identity],
      });
    },
    retry: false,
  });
}
