import { useEffect, useId, useRef, useState } from "react";

import { CopyValue } from "../../components/CopyValue";
import { LoadingState } from "../../components/states";
import { Badge } from "../../components/uistacks/badge";
import { Button } from "../../components/uistacks/button";
import { CodeBlock } from "../../components/uistacks/code-block";
import { EmptyState } from "../../components/uistacks/empty-state";
import { ScrollArea } from "../../components/ui/scroll-area";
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
    return (
      <div className="copilot-msg__text whitespace-pre-wrap text-[13px] leading-5 text-fg">
        {content}
      </div>
    );
  }
  const summary = compactCopilotSummary(content);
  return (
    <div className="copilot-msg__body flex min-w-0 flex-col items-start gap-1">
      {!expanded ? (
        <div
          className="copilot-msg__text copilot-msg__text--summary line-clamp-3 whitespace-pre-wrap text-[13px] leading-5 text-fg"
          id={bodyId}
        >
          {summary}
        </div>
      ) : null}
      {expanded ? (
        <div
          className="copilot-msg__text whitespace-pre-wrap text-[13px] leading-5 text-fg"
          id={bodyId}
        >
          {content}
        </div>
      ) : null}
      <Button
        type="button"
        variant="ghost"
        size="xs"
        className="copilot-msg__toggle !h-6 !px-2 !text-[12px]"
        data-testid="copilot-message-toggle"
        aria-expanded={expanded}
        aria-controls={bodyId}
        onClick={() => setExpanded((value) => !value)}
      >
        {expanded ? "Свернуть" : "Показать полностью"}
      </Button>
    </div>
  );
}

function ToolCalls({ message }: { readonly message: CopilotMessage }) {
  const toolCalls = message.toolCalls ?? [];
  if (toolCalls.length === 0) {
    return null;
  }
  return (
    <details
      className="copilot-tool-calls mt-1 rounded-[14px] bg-bg px-3 py-2"
      data-testid="copilot-tool-calls"
    >
      <summary className="cursor-pointer select-none text-[12px] font-medium text-fg-muted">
        Инструменты · {toolCalls.length}
      </summary>
      <ul className="mt-2 flex list-none flex-col gap-2 p-0">
        {toolCalls.map((call, index) => {
          const tone =
            call.verdict === "ALLOW"
              ? "success"
              : call.verdict === "DENY"
                ? "danger"
                : "neutral";
          return (
            <li
              key={`${call.tool}:${index}`}
              className="copilot-tool-call flex min-w-0 flex-col gap-1.5"
              data-testid="copilot-tool-call"
            >
              <div className="flex flex-wrap items-center gap-2 text-[12px]">
                <code className="font-mono text-[12px] text-fg">{call.tool}</code>
                <span className="text-fg-subtle">{call.toolClass}</span>
                <Badge tone={tone} variant="soft" size="sm">
                  {call.verdict}
                </Badge>
                <span className="font-mono text-fg-muted">{call.durationMs} ms</span>
              </div>
              <details className="rounded-[12px] bg-surface px-2.5 py-1.5">
                <summary className="cursor-pointer select-none text-[12px] text-fg-muted">
                  Digest аргументов и результата
                </summary>
                <div className="mt-1.5 flex min-w-0 flex-col gap-1.5">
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
                  {call.errorCode ? (
                    <span className="text-[12px] text-fg-muted">error {call.errorCode}</span>
                  ) : null}
                  <CodeBlock
                    language="text"
                    code={`tool: ${call.tool}\nclass: ${call.toolClass}\nverdict: ${call.verdict}\ndurationMs: ${call.durationMs}\nargsDigest: ${call.argsDigest}\nresultDigest: ${call.resultDigest ?? "—"}${call.errorCode ? `\nerrorCode: ${call.errorCode}` : ""}`}
                    lineNumbers={false}
                    copyLabel="Копировать"
                    copiedLabel="Скопировано"
                  />
                </div>
              </details>
            </li>
          );
        })}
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
  const scrollAreaRef = useRef<HTMLDivElement>(null);
  const messageSignature = ordered
    .map((message) => `${message.id}:${message.seq}:${(message.suggestions ?? []).length}`)
    .join("|");
  useEffect(() => {
    const area = scrollAreaRef.current;
    if (!area) {
      return;
    }
    const node = area.querySelector<HTMLElement>('[data-slot="scroll-area-viewport"]');
    if (!node) {
      return;
    }
    const pinToLatest = () => {
      node.scrollTop = node.scrollHeight;
    };
    pinToLatest();
    const frame = requestAnimationFrame(pinToLatest);
    window.addEventListener("resize", pinToLatest);
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(pinToLatest);
      observer.observe(node);
      const content = node.firstElementChild;
      if (content) {
        observer.observe(content);
      }
    }
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", pinToLatest);
      observer?.disconnect();
    };
  }, [messageSignature, session?.id]);
  const hasPrimarySuggestion = ordered.some((message) =>
    (message.suggestions ?? []).some(
      (suggestion) =>
        suggestion.status === "PROPOSED" &&
        (suggestion.availableActions ?? []).includes("APPLY"),
    ),
  );
  return (
    <section
      className="copilot-thread flex min-h-0 min-w-0 flex-col gap-3"
      data-testid="copilot-thread"
      aria-label="Диалог Copilot"
    >
      <header className="copilot-thread__head flex flex-wrap items-start justify-between gap-2">
        <div className="copilot-thread__heading min-w-0">
          <h2 data-testid="copilot-thread-title">{session?.title ?? "Новый диалог"}</h2>
          <div className="copilot-thread__meta flex flex-wrap items-center gap-2">
            <span
              className="secondary-chip inline-flex h-6 items-center rounded-full bg-[var(--fill-muted)] px-2.5 text-[12px] font-medium text-fg-muted"
              data-testid="copilot-context-chip"
            >
              {contextChipText(session?.context)}
            </span>
            {session && (
              <span
                className="copilot-retention-hint text-[12px] text-fg-muted"
                data-testid="copilot-retention-hint"
              >
                {session.retentionDays} дней · до {formatCopilotDay(session.expiresAt)}
              </span>
            )}
          </div>
        </div>
        <div className="copilot-thread__actions flex flex-wrap items-center gap-1.5">
          <Button
            type="button"
            variant="secondary"
            size="xs"
            data-testid="copilot-archive-session"
            disabled={!session || archived || archiving || !onArchive}
            onClick={onArchive}
          >
            {archiving ? "В архивировании…" : "В архив"}
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            data-testid="copilot-refresh"
            onClick={onRefresh}
          >
            Обновить
          </Button>
        </div>
      </header>

      {ordered.length === 0 ? (
        <div
          className="flex min-h-0 flex-1 items-center justify-center overflow-auto rounded-[18px] bg-bg p-4"
          data-testid="copilot-empty"
        >
          <EmptyState
            variant="first-use"
            align="center"
            size="sm"
            title={session ? "В этой сессии ещё нет сообщений" : "Начните диалог"}
            description={
              session
                ? "Задайте вопрос по запиненному объекту."
                : "Опишите вопрос или откройте объект и нажмите „Спросить Copilot“."
            }
          >
            <ul className="state__chips m-0 flex list-none flex-wrap justify-center gap-1.5 p-0 text-[12px] text-fg-muted">
              <li>relevance</li>
              <li>поля</li>
              <li>AQL</li>
            </ul>
          </EmptyState>
        </div>
      ) : (
        <div ref={scrollAreaRef} className="min-h-0 flex-1 overflow-hidden">
          <ScrollArea className="h-full min-h-0">
            <ol
              className="flex flex-col gap-4 pb-5 pr-2"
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
                      isAssistant
                        ? "copilot-msg copilot-msg--assistant flex min-w-0 flex-col gap-1"
                        : "copilot-msg copilot-msg--user ml-auto flex w-fit max-w-[85%] flex-col items-end gap-1 !bg-transparent !p-0"
                    }
                    data-testid="copilot-message"
                    data-role={message.role}
                    data-message-id={message.id}
                  >
                    <header
                      className={
                        isAssistant
                          ? "copilot-msg__head flex flex-wrap items-baseline gap-x-2 gap-y-0.5"
                          : "copilot-msg__head flex flex-wrap items-baseline justify-end gap-x-2"
                      }
                    >
                      {isAssistant && (
                        <strong
                          className="text-[12px] font-medium text-fg"
                          data-testid="copilot-msg-author"
                        >
                          {author.name}
                          {author.role ? ` · ${author.role}` : ""}
                          {author.version !== null ? (
                            <span className="copilot-msg__version"> · v{author.version}</span>
                          ) : null}
                        </strong>
                      )}
                      <time
                        className="font-mono text-[12px] text-fg-subtle opacity-100"
                        data-testid="copilot-msg-time"
                        dateTime={message.createdAt}
                      >
                        {formatCopilotDate(message.createdAt)}
                      </time>
                    </header>
                    {isAssistant ? (
                      <MessageText content={message.content} />
                    ) : (
                      <div className="copilot-msg__text rounded-[16px] rounded-br-[6px] bg-user-bg px-3 py-2 text-[13px] leading-5 whitespace-pre-wrap text-user-fg">
                        {message.content}
                      </div>
                    )}
                    {isAssistant && <ToolCalls message={message} />}
                    {suggestions.length > 0 && (
                      <div
                        className="copilot-suggestions mt-1 flex min-w-0 flex-col gap-2"
                        data-testid="copilot-suggestions"
                      >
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
          </ScrollArea>
        </div>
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
