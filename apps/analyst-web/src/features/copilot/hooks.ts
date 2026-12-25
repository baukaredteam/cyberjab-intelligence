import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
  type UseMutationResult,
  type UseQueryResult,
} from "@tanstack/react-query";

import type { RequestContext } from "../../api/client";
import {
  applyCopilotSuggestion,
  createCopilotSession,
  discardCopilotSuggestion,
  fetchCopilotAgents,
  fetchCopilotMessages,
  fetchCopilotSession,
  fetchCopilotSessions,
  patchCopilotSession,
  sendCopilotMessage,
  type CopilotAgent,
  type CopilotMessage,
  type CopilotMessageIn,
  type CopilotSession,
  type CopilotSessionCreateIn,
  type CopilotSessionPatchIn,
  type CopilotSuggestion,
  type CopilotTurn,
} from "./api";

export type CopilotQueryContext = RequestContext & {
  readonly identity: string;
};

export const copilotKeys = {
  agents: (context: CopilotQueryContext, customerId: string | null) =>
    ["copilot-agents", context.identity, customerId] as const,
  sessions: (context: CopilotQueryContext, customerId: string | null) =>
    ["copilot-sessions", context.identity, customerId] as const,
  session: (context: CopilotQueryContext, customerId: string | null, sessionId: string | null) =>
    ["copilot-session", context.identity, customerId, sessionId] as const,
  messages: (context: CopilotQueryContext, customerId: string | null, sessionId: string | null) =>
    ["copilot-messages", context.identity, customerId, sessionId] as const,
};

export function mergeCopilotTurn(
  current: readonly CopilotMessage[],
  turn: CopilotTurn,
): CopilotMessage[] {
  const byId = new Map(current.map((message) => [message.id, message]));
  const suggestions = turn.suggestions ?? turn.assistantMessage.suggestions ?? [];
  byId.set(turn.userMessage.id, turn.userMessage);
  byId.set(turn.assistantMessage.id, {
    ...turn.assistantMessage,
    toolCalls: turn.toolCalls ?? turn.assistantMessage.toolCalls ?? [],
    suggestions,
  });
  return [...byId.values()].sort((left, right) => left.seq - right.seq);
}

function replaceSuggestionInMessages(
  messages: readonly CopilotMessage[] | undefined,
  suggestion: CopilotSuggestion,
): CopilotMessage[] | undefined {
  if (!messages) {
    return undefined;
  }
  return messages.map((message) => {
    const suggestions = message.suggestions ?? [];
    if (!suggestions.some((item) => item.id === suggestion.id)) {
      return message;
    }
    return {
      ...message,
      suggestions: suggestions.map((item) =>
        item.id === suggestion.id ? suggestion : item,
      ),
    };
  });
}

function invalidateSessionLists(
  queryClient: QueryClient,
  context: CopilotQueryContext,
  customerId: string,
): void {
  void queryClient.invalidateQueries({
    queryKey: ["copilot-sessions", context.identity, customerId],
  });
}

export function useCopilotAgents(
  customerId: string | null,
  context: CopilotQueryContext,
): UseQueryResult<CopilotAgent[]> {
  return useQuery({
    queryKey: copilotKeys.agents(context, customerId),
    queryFn: () => fetchCopilotAgents(customerId ?? "", context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useCopilotSessions(
  customerId: string | null,
  context: CopilotQueryContext,
): UseQueryResult<CopilotSession[]> {
  return useQuery({
    queryKey: copilotKeys.sessions(context, customerId),
    queryFn: () => fetchCopilotSessions(customerId ?? "", context),
    enabled: Boolean(customerId),
    retry: false,
  });
}

export function useCopilotSession(
  customerId: string | null,
  sessionId: string | null,
  context: CopilotQueryContext,
): UseQueryResult<CopilotSession> {
  return useQuery({
    queryKey: copilotKeys.session(context, customerId, sessionId),
    queryFn: () => fetchCopilotSession(customerId ?? "", sessionId ?? "", context),
    enabled: Boolean(customerId && sessionId),
    retry: false,
  });
}

export function useCopilotMessages(
  customerId: string | null,
  sessionId: string | null,
  context: CopilotQueryContext,
): UseQueryResult<CopilotMessage[]> {
  return useQuery({
    queryKey: copilotKeys.messages(context, customerId, sessionId),
    queryFn: () => fetchCopilotMessages(customerId ?? "", sessionId ?? "", context),
    enabled: Boolean(customerId && sessionId),
    retry: false,
  });
}

export function useCreateCopilotSession(
  context: CopilotQueryContext,
): UseMutationResult<
  CopilotSession,
  Error,
  { readonly customerId: string; readonly body: CopilotSessionCreateIn }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      createCopilotSession(variables.customerId, variables.body, context),
    onSuccess: (session, variables) => {
      queryClient.setQueryData(
        copilotKeys.session(context, variables.customerId, session.id),
        session,
      );
      invalidateSessionLists(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}

export function usePatchCopilotSession(
  context: CopilotQueryContext,
): UseMutationResult<
  CopilotSession,
  Error,
  {
    readonly customerId: string;
    readonly sessionId: string;
    readonly body: CopilotSessionPatchIn;
  }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      patchCopilotSession(
        variables.customerId,
        variables.sessionId,
        variables.body,
        context,
      ),
    onSuccess: (session, variables) => {
      queryClient.setQueryData(
        copilotKeys.session(context, variables.customerId, variables.sessionId),
        session,
      );
      invalidateSessionLists(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}

export function useSendCopilotMessage(
  context: CopilotQueryContext,
): UseMutationResult<
  CopilotTurn,
  Error,
  {
    readonly customerId: string;
    readonly sessionId: string;
    readonly body: CopilotMessageIn;
  }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      sendCopilotMessage(variables.customerId, variables.sessionId, variables.body, context),
    onSuccess: (turn, variables) => {
      queryClient.setQueryData<CopilotMessage[]>(
        copilotKeys.messages(context, variables.customerId, variables.sessionId),
        (current) => mergeCopilotTurn(current ?? [], turn),
      );
      void queryClient.invalidateQueries({
        queryKey: copilotKeys.session(context, variables.customerId, variables.sessionId),
      });
      invalidateSessionLists(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}

export function useApplyCopilotSuggestion(
  context: CopilotQueryContext,
): UseMutationResult<
  CopilotSuggestion,
  Error,
  {
    readonly customerId: string;
    readonly sessionId: string;
    readonly suggestionId: string;
    readonly expectedDigest: string;
  }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      applyCopilotSuggestion(
        variables.customerId,
        variables.suggestionId,
        variables.expectedDigest,
        context,
      ),
    onSuccess: (suggestion, variables) => {
      queryClient.setQueryData<CopilotMessage[]>(
        copilotKeys.messages(context, variables.customerId, variables.sessionId),
        (current) => replaceSuggestionInMessages(current, suggestion),
      );
      invalidateSessionLists(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}

export function useDiscardCopilotSuggestion(
  context: CopilotQueryContext,
): UseMutationResult<
  CopilotSuggestion,
  Error,
  {
    readonly customerId: string;
    readonly sessionId: string;
    readonly suggestionId: string;
    readonly expectedDigest: string;
  }
> {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables) =>
      discardCopilotSuggestion(
        variables.customerId,
        variables.suggestionId,
        variables.expectedDigest,
        context,
      ),
    onSuccess: (suggestion, variables) => {
      queryClient.setQueryData<CopilotMessage[]>(
        copilotKeys.messages(context, variables.customerId, variables.sessionId),
        (current) => replaceSuggestionInMessages(current, suggestion),
      );
      invalidateSessionLists(queryClient, context, variables.customerId);
    },
    retry: false,
  });
}
