import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router";

import { ApiError } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import type { CopilotSuggestion } from "../features/copilot/api";
import { CopilotSessionList, type CopilotSessionFilter } from "../features/copilot/CopilotSessionList";
import { CopilotThread } from "../features/copilot/CopilotThread";
import {
  copilotKeys,
  useApplyCopilotSuggestion,
  useCopilotAgents,
  useCopilotMessages,
  useCopilotSession,
  useCopilotSessions,
  useCreateCopilotSession,
  useDiscardCopilotSuggestion,
  usePatchCopilotSession,
  useSendCopilotMessage,
} from "../features/copilot/hooks";
import "../features/copilot/copilot.css";
import { useWorkspace } from "../workspace";

function newUuid(): string {
  if (typeof globalThis.crypto !== "undefined" && "randomUUID" in globalThis.crypto) {
    return globalThis.crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (char) => {
    const random = Math.floor(Math.random() * 16);
    const value = char === "x" ? random : (random & 0x3) | 0x8;
    return value.toString(16);
  });
}

function mapCopilotError(cause: unknown, applyAction: boolean): unknown {
  if (!(cause instanceof ApiError)) {
    return cause;
  }
  const correlation = cause.correlationId ? ` · ${cause.correlationId}` : "";
  if (cause.status === 409) {
    if (cause.code === "COPILOT_SUGGESTION_CONFLICT") {
      return new ApiError(
        409,
        cause.code,
        "Предложение уже обработано или устарело",
        cause.correlationId,
      );
    }
    if (cause.code === "COPILOT_APPLY_TARGET_NOT_READY") {
      return new ApiError(
        409,
        cause.code,
        `Цель ещё не готова: ${cause.message}`,
        cause.correlationId,
      );
    }
    if (cause.code === "COPILOT_SESSION_ARCHIVED") {
      return new ApiError(
        409,
        cause.code,
        "Сессия в архиве — создайте новый диалог.",
        cause.correlationId,
      );
    }
  }
  if (cause.status === 403) {
    return new ApiError(
      403,
      cause.code,
      applyAction
        ? `Недостаточно роли для применения${correlation}`
        : `Недостаточно роли${correlation}`,
      cause.correlationId,
    );
  }
  if (cause.status === 404 && cause.code === "COPILOT_AGENT_NOT_AVAILABLE") {
    return new ApiError(404, cause.code, "Агент недоступен", cause.correlationId);
  }
  if (cause.status === 404 && cause.code === "COPILOT_SESSION_NOT_FOUND") {
    return new ApiError(404, cause.code, "Сессия не найдена", cause.correlationId);
  }
  if (cause.status === 503) {
    return new ApiError(503, cause.code, "Сервис недоступен", cause.correlationId);
  }
  return cause;
}

export function CopilotPage() {
  const { customerId, identity, devEmail } = useWorkspace();
  const { sessionId } = useParams<{ sessionId?: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const context = { identity, devEmail };

  const [filter, setFilter] = useState<CopilotSessionFilter>("all");
  const [input, setInput] = useState("");
  const [agentKey, setAgentKey] = useState("copilot");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [sending, setSending] = useState(false);
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);
  const [archiving, setArchiving] = useState(false);
  const clientMessageRef = useRef<{ readonly text: string; readonly id: string } | null>(null);

  const agentsQuery = useCopilotAgents(customerId, context);
  const sessionsQuery = useCopilotSessions(customerId, context);
  const sessionQuery = useCopilotSession(customerId, sessionId ?? null, context);
  const messagesQuery = useCopilotMessages(customerId, sessionId ?? null, context);
  const createSession = useCreateCopilotSession(context);
  const sendMessage = useSendCopilotMessage(context);
  const patchSession = usePatchCopilotSession(context);
  const applyMutation = useApplyCopilotSuggestion(context);
  const discardMutation = useDiscardCopilotSuggestion(context);

  const agents = agentsQuery.data ?? [];
  const sessions = sessionsQuery.data ?? [];
  const activeSession =
    sessionQuery.data ?? sessions.find((item) => item.id === sessionId) ?? null;
  const messages = messagesQuery.data ?? [];
  const loadError =
    sessionQuery.error ?? messagesQuery.error ?? sessionsQuery.error ?? agentsQuery.error ?? null;
  const shownError = error ?? (loadError ? mapCopilotError(loadError, false) : null);

  useEffect(() => {
    if (!agentsQuery.isSuccess || agentKey === "copilot") {
      return;
    }
    if (!agents.some((agent) => agent.agentKey === agentKey)) {
      setAgentKey("copilot");
      setNotice("Агент недоступен — выбран Copilot.");
    }
  }, [agentsQuery.isSuccess, agents, agentKey]);

  const refresh = () => {
    setError(null);
    if (!customerId) {
      return;
    }
    void queryClient.invalidateQueries({
      queryKey: copilotKeys.agents(context, customerId),
    });
    void queryClient.invalidateQueries({
      queryKey: copilotKeys.sessions(context, customerId),
    });
    if (sessionId) {
      void queryClient.invalidateQueries({
        queryKey: copilotKeys.session(context, customerId, sessionId),
      });
      void queryClient.invalidateQueries({
        queryKey: copilotKeys.messages(context, customerId, sessionId),
      });
    }
  };

  const openNew = () => {
    setNotice(null);
    setError(null);
    setInput("");
    clientMessageRef.current = null;
    navigate("/copilot");
  };

  const selectSession = (id: string) => {
    setNotice(null);
    setError(null);
    navigate(`/copilot/${id}`);
  };

  const archive = async () => {
    if (!customerId || !sessionId || !activeSession || activeSession.status === "ARCHIVED") {
      return;
    }
    setArchiving(true);
    setError(null);
    setNotice(null);
    try {
      await patchSession.mutateAsync({
        customerId,
        sessionId,
        body: { status: "ARCHIVED" },
      });
      setNotice("Сессия перемещена в архив.");
    } catch (cause) {
      setError(mapCopilotError(cause, false));
    } finally {
      setArchiving(false);
    }
  };

  const submit = async () => {
    const text = input.trim();
    if (
      !customerId ||
      text.length === 0 ||
      sending ||
      activeSession?.status === "ARCHIVED" ||
      (sessionId && !activeSession)
    ) {
      return;
    }
    const retry = clientMessageRef.current;
    const clientMessageId =
      retry && retry.text === text ? retry.id : newUuid();
    clientMessageRef.current = { text, id: clientMessageId };
    setSending(true);
    setError(null);
    setNotice(null);
    let createdSessionId: string | null = null;
    try {
      let targetSessionId = activeSession?.id ?? null;
      if (!targetSessionId) {
        const created = await createSession.mutateAsync({
          customerId,
          body: { context: { kind: "CLIENT" } },
        });
        targetSessionId = created.id;
        createdSessionId = created.id;
        queryClient.setQueryData(
          copilotKeys.messages(context, customerId, targetSessionId),
          [],
        );
      }
      await sendMessage.mutateAsync({
        customerId,
        sessionId: targetSessionId,
        body: {
          content: text,
          agentKey,
          clientMessageId,
        },
      });
      setInput("");
      clientMessageRef.current = null;
      if (!activeSession) {
        navigate(`/copilot/${targetSessionId}`, { replace: true });
      }
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "COPILOT_AGENT_NOT_AVAILABLE") {
        setAgentKey("copilot");
        setNotice("Агент недоступен — выбран Copilot.");
      } else {
        setError(mapCopilotError(cause, false));
      }
      if (cause instanceof ApiError && cause.status === 422) {
        setInput("");
        clientMessageRef.current = null;
      }
      if (createdSessionId) {
        navigate(`/copilot/${createdSessionId}`, { replace: true });
      }
    } finally {
      setSending(false);
    }
  };

  const decideSuggestion = async (
    suggestion: CopilotSuggestion,
    action: "apply" | "discard",
  ) => {
    if (!customerId || !sessionId || actionBusyId) {
      return;
    }
    setActionBusyId(suggestion.id);
    setError(null);
    setNotice(null);
    try {
      const variables = {
        customerId,
        sessionId,
        suggestionId: suggestion.id,
        expectedDigest: suggestion.contentDigest,
      };
      if (action === "apply") {
        await applyMutation.mutateAsync(variables);
        setNotice("Предложение применено.");
      } else {
        await discardMutation.mutateAsync(variables);
        setNotice("Предложение отклонено.");
      }
    } catch (cause) {
      setError(mapCopilotError(cause, true));
      if (cause instanceof ApiError && cause.code === "COPILOT_SUGGESTION_CONFLICT") {
        void queryClient.invalidateQueries({
          queryKey: copilotKeys.session(context, customerId, sessionId),
        });
        void queryClient.invalidateQueries({
          queryKey: copilotKeys.messages(context, customerId, sessionId),
        });
      }
    } finally {
      setActionBusyId(null);
    }
  };

  return (
    <div className="page copilot-page" data-testid="copilot-page">
      <header className="copilot-page__head">
        <div>
          <p className="eyebrow">M12 · AI Analyst Copilot</p>
          <h1>Copilot</h1>
          <p className="copilot-page__subtitle muted">
            Аналитик-ассистент: детерминированные запросы к сервисам CyberJab. Без
            свободного диалога с LLM; ничего из чата не уходит в облако.
          </p>
        </div>
        <div className="copilot-page__statuses" aria-label="Свойства Copilot">
          <span className="pill pill--match">детерминированно</span>
          <span className="pill pill--not_applicable">0 LLM</span>
        </div>
      </header>

      {notice && (
        <p className="notice" data-testid="copilot-notice" role="status">
          {notice}
        </p>
      )}
      {shownError != null && <ErrorBanner error={shownError} />}

      {!customerId ? (
        <EmptyState
          title="Организация не выбрана"
          hint="Выберите организацию в верхней панели."
        />
      ) : (
        <>
          {(sessionsQuery.isPending || agentsQuery.isPending) && (
            <LoadingState label="Загрузка Copilot…" />
          )}
          <div className="copilot-layout" data-testid="copilot-layout">
            <CopilotSessionList
              sessions={sessions}
              activeSessionId={sessionId ?? null}
              filter={filter}
              onFilterChange={setFilter}
              onNewSession={openNew}
              onSelect={selectSession}
            />
            {sessionId && sessionQuery.isError ? (
              <div
                className="copilot-session-missing"
                data-testid="copilot-session-missing"
                role="status"
              >
                <EmptyState
                  title="Сессия не найдена"
                  hint="Проверьте ссылку или откройте список своих диалогов."
                />
                <Link className="button-link" to="/copilot">
                  К списку диалогов
                </Link>
              </div>
            ) : (
              <CopilotThread
                session={activeSession}
                messages={messages}
                agents={agents}
                agentKey={agentKey}
                onAgentChange={setAgentKey}
                input={input}
                onInputChange={(value) => setInput(value.slice(0, 4000))}
                onSubmit={() => void submit()}
                sending={sending}
                actionBusyId={actionBusyId}
                archiving={archiving}
                onArchive={() => void archive()}
                onRefresh={refresh}
                onApply={(suggestion) => void decideSuggestion(suggestion, "apply")}
                onDiscard={(suggestion) => void decideSuggestion(suggestion, "discard")}
              />
            )}
          </div>
        </>
      )}
    </div>
  );
}
