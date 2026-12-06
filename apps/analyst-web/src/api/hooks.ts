import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import {
  postJson,
  request,
  type Customer,
  type CustomerHistoryEntry,
  type IntelligenceItem,
  type MatchDetail,
  type Me,
  type ProfileResponse,
  type RevisionOut,
} from "./client";

export type QueryContext = {
  readonly identity: string;
  readonly devEmail: string;
};

const API = "/api/analyst/v1";

export function useMe(context: QueryContext): UseQueryResult<Me> {
  return useQuery({
    queryKey: ["me", context.identity],
    queryFn: () => request<Me>(`${API}/me`, context),
    retry: false,
  });
}

export function useCustomers(context: QueryContext): UseQueryResult<Customer[]> {
  return useQuery({
    queryKey: ["customers", context.identity],
    queryFn: () => request<Customer[]>(`${API}/customers`, context),
    retry: false,
  });
}

export function useFeed(
  customerId: string | null,
  context: QueryContext,
  search: string,
  enabled: boolean,
): UseQueryResult<IntelligenceItem[]> {
  return useQuery({
    queryKey: ["feed", context.identity, customerId, search],
    queryFn: () =>
      request<IntelligenceItem[]>(`${API}/intelligence`, context, {
        customer_id: customerId ?? undefined,
        q: search || undefined,
      }),
    enabled: enabled && Boolean(customerId),
    retry: false,
  });
}

export function useNeedsContext(
  customerId: string | null,
  context: QueryContext,
  enabled: boolean,
): UseQueryResult<IntelligenceItem[]> {
  return useQuery({
    queryKey: ["needs-context", context.identity, customerId],
    queryFn: () =>
      request<IntelligenceItem[]>(`${API}/intelligence/needs-context`, context, {
        customer_id: customerId ?? undefined,
      }),
    enabled: enabled && Boolean(customerId),
    retry: false,
  });
}

export function useIntelligenceDetail(
  reportId: string | undefined,
  customerId: string | null,
  context: QueryContext,
): UseQueryResult<IntelligenceItem> {
  return useQuery({
    queryKey: ["intelligence", reportId, context.identity, customerId],
    queryFn: () =>
      request<IntelligenceItem>(`${API}/intelligence/${reportId}`, context, {
        customer_id: customerId ?? undefined,
      }),
    enabled: Boolean(reportId && customerId),
    retry: false,
  });
}

export function useMatchDetail(
  reportId: string | undefined,
  customerId: string | null,
  context: QueryContext,
): UseQueryResult<MatchDetail> {
  return useQuery({
    queryKey: ["match", reportId, context.identity, customerId],
    queryFn: () =>
      request<MatchDetail>(`${API}/intelligence/${reportId}/matches/${customerId}`, context),
    enabled: Boolean(reportId && customerId),
    retry: false,
  });
}

export function useProfile(
  customerId: string | null,
  context: QueryContext,
): UseQueryResult<ProfileResponse> {
  return useQuery({
    queryKey: ["profile", context.identity, customerId],
    queryFn: () => request<ProfileResponse>(`${API}/customers/${customerId}/profile`, context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useCustomerHistory(
  customerId: string | null,
  context: QueryContext,
): UseQueryResult<CustomerHistoryEntry[]> {
  return useQuery({
    queryKey: ["history", context.identity, customerId],
    queryFn: () => request<CustomerHistoryEntry[]>(`${API}/customers/${customerId}/history`, context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export type ApproveVariables = {
  readonly customerId: string;
  readonly revisionId: string;
  readonly rationale: string;
};

export function useApproveRevision(
  context: QueryContext,
): UseMutationResult<RevisionOut, Error, ApproveVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: ApproveVariables) =>
      postJson<RevisionOut>(
        `${API}/customers/${variables.customerId}/revisions/profile:approve`,
        context,
        { revision_id: variables.revisionId, rationale: variables.rationale },
      ),
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({
        queryKey: ["profile", context.identity, variables.customerId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["history", context.identity, variables.customerId],
      });
    },
    retry: false,
  });
}
