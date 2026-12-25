import { EmptyState, LoadingState } from "../../components/states";
import type { CopilotAgent, CopilotMessage, CopilotSession, CopilotSuggestion } from "./api";
import { CopilotComposer } from "./CopilotComposer";
import { CopilotSuggestionCard } from "./CopilotSuggestionCard";
import {
  COPILOT_AGENT_ROLE_LABELS,
  contextChipText,
  formatCopilotDate,
  shortId,
  TOOL_VERDICT_PILL,
} from "./labels";

function authorLabel(message: CopilotMessage, agents: readonly CopilotAgent[]): string {
  if (!message.agentKey || message.agentKey === "copilot") {
    return "Copilot";
  }
  const agent = agents.find((item) => item.agentKey === message.agentKey);
  const name = agent?.displayName ?? message.agentKey;
  const role = COPILOT_AGENT_ROLE_LABELS[message.agentKey] ?? message.agentKey;
  const version = message.agentDefinitionVersion ? ` · v${message.agentDefinitionVersion}` : "";
  return `${name} · ${role}${version}`;
}

function ToolCalls({ message }: { readonly message: CopilotMessage }) {
  const toolCalls = message.toolCalls ?? [];
  if (toolCalls.length === 0) {
    return null;
  }
  return (
    <details className="copilot-tool-calls" data-testid="copilot-tool-calls">
      <summary>Инструменты ({toolCalls.length})</summary>
      <ul className="copilot-tool-calls__list">
        {toolCalls.map((call, index) => (
          <li
            key={`${call.tool}:${index}`}
            className="copilot-tool-call"
            data-testid="copilot-tool-call"
          >
            <div className="copilot-tool-call__head">
              <code>{call.tool}</code>
              <span className="pill pill--not_applicable">{call.toolClass}</span>
              <span className={`pill ${TOOL_VERDICT_PILL[call.verdict] ?? "pill--unknown"}`}>
                {call.verdict}
              </span>
              <span className="mono muted">{call.durationMs} ms</span>
            </div>
            <div className="mono muted copilot-tool-call__digests">
              <span title={call.argsDigest}>args {shortId(call.argsDigest)}</span>
              {call.resultDigest && (
                <span title={call.resultDigest}>result {shortId(call.resultDigest)}</span>
              )}
              {call.errorCode && <span>error {call.errorCode}</span>}
            </div>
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
  return (
    <section className="copilot-thread" data-testid="copilot-thread" aria-label="Диалог Copilot">
      <header className="copilot-thread__head">
        <div className="copilot-thread__heading">
          <p className="eyebrow">Диалог · детерминированный роутер</p>
          <h2 data-testid="copilot-thread-title">{session?.title ?? "Новый диалог"}</h2>
          <div className="copilot-thread__meta">
            <span
              className="pill pill--not_applicable"
              data-testid="copilot-context-chip"
            >
              {contextChipText(session?.context)}
            </span>
            {session && (
              <span className="muted copilot-retention-hint" data-testid="copilot-retention-hint">
                Хранится {session.retentionDays} дней; удаляется после{" "}
                {formatCopilotDate(session.expiresAt)}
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
                ? "Задайте вопрос по запиненному объекту — ответ появится здесь."
                : "Опишите вопрос или откройте объект и нажмите «Спросить Copilot»."
            }
          />
        </div>
      ) : (
        <ol
          className="copilot-messages"
          data-testid="copilot-messages"
          role="log"
          aria-live="polite"
          aria-label="Сообщения Copilot"
        >
          {ordered.map((message) => {
            const isAssistant = message.role === "assistant";
            const suggestions = message.suggestions ?? [];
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
                      {authorLabel(message, agents)}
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
                <div className="copilot-msg__text">{message.content}</div>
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
      />
    </section>
  );
}
