import { useEffect, useId, useRef, useState } from "react";

import { CopyValue } from "../../components/CopyValue";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { EmptyState, LoadingState } from "../../components/states";
import type { CopilotAgent, CopilotMessage, CopilotSession, CopilotSuggestion } from "./api";
import { CopilotComposer } from "./CopilotComposer";
import { CopilotSuggestionCard } from "./CopilotSuggestionCard";
import {
  COPILOT_AGENT_ROLE_LABELS,
  contextChipText,
  formatCopilotDate,
  formatCopilotDay,
  shortId,
} from "./labels";

const COMPACT_CHAR_THRESHOLD = 200;
const COMPACT_LINE_THRESHOLD = 3;
const SUMMARY_TARGET = 200;

function authorParts(
  message: CopilotMessage,
  agents: readonly CopilotAgent[],
): { readonly name: string; readonly role: string | null; readonly version: number | null } {
  if (!message.agentKey || message.agentKey === "copilot") {
    return { name: "Copilot", role: null, version: null };
  }
  const agent = agents.find((item) => item.agentKey === message.agentKey);
  return {
    name: agent?.displayName ?? message.agentKey,
    role: COPILOT_AGENT_ROLE_LABELS[message.agentKey] ?? message.agentKey,
    version: message.agentDefinitionVersion ?? null,
  };
}

export function isLongCopilotMessage(content: string): boolean {
  return (
    content.length > COMPACT_CHAR_THRESHOLD ||
    content.split("\n").length > COMPACT_LINE_THRESHOLD
  );
}

/**
 * Builds the collapsed preview from the assistant's own words: the hypothesis
 * sentence when present, otherwise the first sentences up to the budget.
 * The full server text is never edited and is shown unchanged on expand.
 */
export function compactCopilotSummary(content: string): string {
  const sentences = content
    .split(/\n+|(?<=[.!?])\s+/)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
  const hypothesis = sentences.find(
    (sentence) => /гипотез/i.test(sentence) && /предложен/i.test(sentence),
  );
  if (hypothesis) {
    return hypothesis.length > SUMMARY_TARGET + 60
      ? `${hypothesis.slice(0, SUMMARY_TARGET + 60)}…`
      : hypothesis;
  }
  const parts: string[] = [];
  let total = 0;
  for (const sentence of sentences) {
    if (parts.length > 0 && total + sentence.length > SUMMARY_TARGET) {
      break;
    }
    if (parts.length === 0 && sentence.length > SUMMARY_TARGET) {
      parts.push(`${sentence.slice(0, SUMMARY_TARGET)}…`);
      break;
    }
    parts.push(sentence);
    total += sentence.length + 1;
    if (total >= SUMMARY_TARGET) {
      break;
    }
  }
  return parts.join(" ");
}

function MessageText({ content }: { readonly content: string }) {
  const [expanded, setExpanded] = useState(false);
  const bodyId = useId();
  if (!isLongCopilotMessage(content)) {
    return <div className="copilot-msg__text">{content}</div>;
  }
  const summary = compactCopilotSummary(content);
  return (
    <div className="copilot-msg__body">
      {!expanded ? (
        <div className="copilot-msg__text copilot-msg__text--summary" id={bodyId}>
          {summary}
        </div>
      ) : null}
      <div className="copilot-msg__text" id={expanded ? bodyId : undefined} hidden={!expanded}>
        {content}
      </div>
      <button
        type="button"
        className="copilot-msg__toggle"
        data-testid="copilot-message-toggle"
        aria-expanded={expanded}
        aria-controls={bodyId}
        onClick={() => setExpanded((value) => !value)}
      >
        {expanded ? "Свернуть" : "Показать полностью"}
      </button>
    </div>
  );
}

function ToolCalls({ message }: { readonly message: CopilotMessage }) {
  const toolCalls = message.toolCalls ?? [];
  if (toolCalls.length === 0) {
    return null;
  }
  return (
    <details className="copilot-tool-calls" data-testid="copilot-tool-calls">
      <summary>Инструменты · {toolCalls.length}</summary>
      <ul className="copilot-tool-calls__list">
        {toolCalls.map((call, index) => (
          <li
            key={`${call.tool}:${index}`}
            className="copilot-tool-call"
            data-testid="copilot-tool-call"
          >
            <div className="copilot-tool-call__head">
              <code>{call.tool}</code>
              <span className="muted">{call.toolClass}</span>
              <span className={`tool-verdict tool-verdict--${call.verdict.toLowerCase()}`}>
                {call.verdict}
              </span>
              <span className="mono muted">{call.durationMs} ms</span>
            </div>
            <TechnicalDetails summary="Digest аргументов и результата">
              <CopyValue
                value={call.argsDigest}
                label="digest аргументов"
                display={`args ${shortId(call.argsDigest)}`}
              />
              {call.resultDigest ? (
                <CopyValue
                  value={call.resultDigest}
                  label="digest результата"
                  display={`result ${shortId(call.resultDigest)}`}
                />
              ) : null}
              {call.errorCode ? <span className="muted">error {call.errorCode}</span> : null}
            </TechnicalDetails>
          </li>
        ))}
      </ul>
    </details>
  );
}

export type CopilotThreadProps = {
  readonly session: CopilotSession | null;
  readonly messages: readonly CopilotMessage[];
  readonly agents: readonly CopilotAgent[];
  readonly agentKey: string;
  readonly onAgentChange: (value: string) => void;
  readonly input: string;
  readonly onInputChange: (value: string) => void;
  readonly onSubmit: () => void;
  readonly sending: boolean;
  readonly actionBusyId?: string | null | undefined;
  readonly archiving?: boolean | undefined;
  readonly onArchive?: (() => void) | undefined;
  readonly onRefresh?: (() => void) | undefined;
  readonly onApply?: ((suggestion: CopilotSuggestion) => void) | undefined;
  readonly onDiscard?: ((suggestion: CopilotSuggestion) => void) | undefined;
};

export function CopilotThread({
  session,
  messages,
  agents,
  agentKey,
  onAgentChange,
  input,
  onInputChange,
  onSubmit,
  sending,
  actionBusyId = null,
  archiving = false,
  onArchive,
  onRefresh,
  onApply,
  onDiscard,
}: CopilotThreadProps) {
  const ordered = [...messages].sort((left, right) => left.seq - right.seq);
  const archived = session?.status === "ARCHIVED";
  const messageListRef = useRef<HTMLOListElement>(null);
  const messageSignature = ordered
    .map((message) => `${message.id}:${message.seq}:${(message.suggestions ?? []).length}`)
    .join("|");
  useEffect(() => {
    const node = messageListRef.current;
    if (!node) {
      return;
    }
    const pinToLatest = () => {
      node.scrollTop = node.scrollHeight;
    };
    pinToLatest();
    if (typeof ResizeObserver === "undefined") {
      return;
    }
    const observer = new ResizeObserver(pinToLatest);
    observer.observe(node);
    return () => observer.disconnect();
  }, [messageSignature, session?.id]);
  const hasPrimarySuggestion = ordered.some((message) =>
    (message.suggestions ?? []).some(
      (suggestion) =>
        suggestion.status === "PROPOSED" &&
        (suggestion.availableActions ?? []).includes("APPLY"),
    ),
  );
  return (
    <section className="copilot-thread" data-testid="copilot-thread" aria-label="Диалог Copilot">
      <header className="copilot-thread__head">
        <div className="copilot-thread__heading">
          <h2 data-testid="copilot-thread-title">{session?.title ?? "Новый диалог"}</h2>
          <div className="copilot-thread__meta">
            <span
              className="secondary-chip"
              data-testid="copilot-context-chip"
            >
              {contextChipText(session?.context)}
            </span>
            {session && (
              <span className="muted copilot-retention-hint" data-testid="copilot-retention-hint">
                {session.retentionDays} дней · до {formatCopilotDay(session.expiresAt)}
              </span>
            )}
          </div>
        </div>
        <div className="row copilot-thread__actions">
          <button
            type="button"
            className="secondary"
            data-testid="copilot-archive-session"
            disabled={!session || archived || archiving || !onArchive}
            onClick={onArchive}
          >
            {archiving ? "В архивировании…" : "В архив"}
          </button>
          <button
            type="button"
            className="secondary"
            data-testid="copilot-refresh"
            onClick={onRefresh}
          >
            Обновить
          </button>
        </div>
      </header>

      {ordered.length === 0 ? (
        <div data-testid="copilot-empty">
          <EmptyState
            title={session ? "В этой сессии ещё нет сообщений" : "Начните диалог"}
            hint={
              session
                ? "Задайте вопрос по запиненному объекту."
                : "Опишите вопрос или откройте объект и нажмите „Спросить Copilot“."
            }
            chips={["relevance", "поля", "AQL"]}
          />
        </div>
      ) : (
        <ol
          ref={messageListRef}
          className="copilot-messages"
          data-testid="copilot-messages"
          role="log"
          aria-live="polite"
          aria-label="Сообщения Copilot"
        >
          {ordered.map((message) => {
            const isAssistant = message.role === "assistant";
            const suggestions = message.suggestions ?? [];
            const author = authorParts(message, agents);
            return (
              <li
                key={message.id}
                className={
                  isAssistant ? "copilot-msg copilot-msg--assistant" : "copilot-msg copilot-msg--user"
                }
                data-testid="copilot-message"
                data-role={message.role}
                data-message-id={message.id}
              >
                <header className="copilot-msg__head">
                  {isAssistant && (
                    <strong data-testid="copilot-msg-author">
                      {author.name}
                      {author.role ? ` · ${author.role}` : ""}
                      {author.version !== null ? (
                        <span className="copilot-msg__version"> · v{author.version}</span>
                      ) : null}
                    </strong>
                  )}
                  <time
                    className="mono muted"
                    data-testid="copilot-msg-time"
                    dateTime={message.createdAt}
                  >
                    {formatCopilotDate(message.createdAt)}
                  </time>
                </header>
                {isAssistant ? (
                  <MessageText content={message.content} />
                ) : (
                  <div className="copilot-msg__text">{message.content}</div>
                )}
                {isAssistant && <ToolCalls message={message} />}
                {suggestions.length > 0 && (
                  <div className="copilot-suggestions" data-testid="copilot-suggestions">
                    {suggestions.map((suggestion) => (
                      <CopilotSuggestionCard
                        key={suggestion.id}
                        suggestion={suggestion}
                        busy={actionBusyId === suggestion.id}
                        onApply={onApply}
                        onDiscard={onDiscard}
                      />
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}

      {sending && (
        <div data-testid="copilot-pending">
          <LoadingState label="Copilot думает…" />
        </div>
      )}

      <CopilotComposer
        input={input}
        onInputChange={onInputChange}
        agentKey={agentKey}
        onAgentChange={onAgentChange}
        agents={agents}
        sending={sending}
        archived={archived}
        onSubmit={onSubmit}
        submitVariant={hasPrimarySuggestion ? "secondary" : "primary"}
      />
    </section>
  );
}
