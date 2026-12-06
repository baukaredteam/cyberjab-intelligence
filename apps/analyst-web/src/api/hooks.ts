import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import {
  patchJson,
  postJson,
  request,
  type Customer,
  type CustomerHistoryEntry,
  type ImportPreview,
  type IntelligenceItem,
  type InventoryContent,
  type InventoryResponse,
  type MatchDetail,
  type Me,
  type PirContent,
  type PirResponse,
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

export type ReassessVariables = {
  readonly customerId: string;
  readonly matchId: string;
  readonly expectedRevision: number;
};

export function useReassessMatch(
  context: QueryContext,
): UseMutationResult<MatchDetail, Error, ReassessVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: ReassessVariables) =>
      postJson<MatchDetail>(`${API}/matches/${variables.matchId}/reassess`, context, {
        expected_revision: variables.expectedRevision,
      }),
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({ queryKey: ["match"] });
      void queryClient.invalidateQueries({
        queryKey: ["feed", context.identity, variables.customerId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["needs-context", context.identity, variables.customerId],
      });
    },
    retry: false,
  });
}

export type OverrideVariables = {
  readonly customerId: string;
  readonly matchId: string;
  readonly expectedRevision: number;
  readonly outcome: "MATCH" | "NO_MATCH" | "UNKNOWN";
  readonly rationale: string;
};

export function useOverrideMatch(
  context: QueryContext,
): UseMutationResult<MatchDetail, Error, OverrideVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: OverrideVariables) =>
      postJson<MatchDetail>(`${API}/matches/${variables.matchId}/override`, context, {
        expected_revision: variables.expectedRevision,
        outcome: variables.outcome,
        rationale: variables.rationale,
      }),
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({ queryKey: ["match"] });
      void queryClient.invalidateQueries({
        queryKey: ["feed", context.identity, variables.customerId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["needs-context", context.identity, variables.customerId],
      });
    },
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

export function usePir(
  customerId: string | null,
  context: QueryContext,
): UseQueryResult<PirResponse> {
  return useQuery({
    queryKey: ["pir", context.identity, customerId],
    queryFn: () => request<PirResponse>(`${API}/customers/${customerId}/pir`, context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useInventory(
  customerId: string | null,
  context: QueryContext,
): UseQueryResult<InventoryResponse> {
  return useQuery({
    queryKey: ["inventory", context.identity, customerId],
    queryFn: () =>
      request<InventoryResponse>(`${API}/customers/${customerId}/inventory`, context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export type ApproveVariables = {
  readonly customerId: string;
  readonly entityType: "profile" | "pir" | "inventory";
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
        `${API}/customers/${variables.customerId}/revisions/${variables.entityType}:approve`,
        context,
        { revision_id: variables.revisionId, rationale: variables.rationale },
      ),
    onSuccess: (_data, variables) => {
      for (const key of ["profile", "pir", "inventory", "history"]) {
        void queryClient.invalidateQueries({
          queryKey: [key, context.identity, variables.customerId],
        });
      }
    },
    retry: false,
  });
}

export type PreviewImportVariables = {
  readonly customerId: string;
  readonly yaml: string;
};

export function usePreviewProfileImport(
  context: QueryContext,
): UseMutationResult<ImportPreview, Error, PreviewImportVariables> {
  return useMutation({
    mutationFn: (variables: PreviewImportVariables) =>
      postJson<ImportPreview>(
        `${API}/customers/${variables.customerId}/profile-imports:preview`,
        context,
        { yaml: variables.yaml },
      ),
    retry: false,
  });
}

export type CommitImportVariables = {
  readonly customerId: string;
  readonly yaml: string;
  readonly expectedRevision: number;
};

export function useCommitProfileImport(
  context: QueryContext,
): UseMutationResult<RevisionOut, Error, CommitImportVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: CommitImportVariables) =>
      postJson<RevisionOut>(
        `${API}/customers/${variables.customerId}/profile-imports`,
        context,
        { yaml: variables.yaml, expected_revision: variables.expectedRevision },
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

export type UpdateProfileVariables = {
  readonly customerId: string;
  readonly content: Record<string, unknown>;
  readonly expectedRevision: number;
};

export function useUpdateProfile(
  context: QueryContext,
): UseMutationResult<RevisionOut, Error, UpdateProfileVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: UpdateProfileVariables) =>
      patchJson<RevisionOut>(`${API}/customers/${variables.customerId}/profile`, context, {
        content: variables.content,
        expected_revision: variables.expectedRevision,
      }),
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

export type CommitPirVariables = {
  readonly customerId: string;
  readonly content: PirContent;
  readonly expectedRevision: number;
};

export function useCommitPir(
  context: QueryContext,
): UseMutationResult<RevisionOut, Error, CommitPirVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: CommitPirVariables) =>
      postJson<RevisionOut>(`${API}/customers/${variables.customerId}/pir`, context, {
        content: variables.content,
        expected_revision: variables.expectedRevision,
      }),
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({
        queryKey: ["pir", context.identity, variables.customerId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["history", context.identity, variables.customerId],
      });
    },
    retry: false,
  });
}

export type CommitInventoryVariables = {
  readonly customerId: string;
  readonly content: InventoryContent;
  readonly expectedRevision: number;
};

export function useCommitInventory(
  context: QueryContext,
): UseMutationResult<RevisionOut, Error, CommitInventoryVariables> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: CommitInventoryVariables) =>
      postJson<RevisionOut>(
        `${API}/customers/${variables.customerId}/inventory`,
        context,
        {
          content: variables.content,
          expected_revision: variables.expectedRevision,
        },
      ),
    onSuccess: (_data, variables) => {
      void queryClient.invalidateQueries({
        queryKey: ["inventory", context.identity, variables.customerId],
      });
      void queryClient.invalidateQueries({
        queryKey: ["history", context.identity, variables.customerId],
      });
    },
    retry: false,
  });
}
