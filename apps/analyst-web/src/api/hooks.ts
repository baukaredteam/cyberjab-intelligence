import { useQuery, type UseQueryResult } from "@tanstack/react-query";

import {
  request,
  type Customer,
  type IntelligenceItem,
  type MatchDetail,
  type Me,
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
): UseQueryResult<IntelligenceItem[]> {
  return useQuery({
    queryKey: ["feed", context.identity, customerId, search],
    queryFn: () =>
      request<IntelligenceItem[]>(`${API}/intelligence`, context, {
        customer_id: customerId ?? undefined,
        q: search || undefined,
      }),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useNeedsContext(
  customerId: string | null,
  context: QueryContext,
): UseQueryResult<IntelligenceItem[]> {
  return useQuery({
    queryKey: ["needs-context", context.identity, customerId],
    queryFn: () =>
      request<IntelligenceItem[]>(`${API}/intelligence/needs-context`, context, {
        customer_id: customerId ?? undefined,
      }),
    enabled: Boolean(customerId),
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
