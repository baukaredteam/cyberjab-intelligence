import { Button } from "../../components/uistacks/button";
import { EmptyState } from "../../components/uistacks/empty-state";
import { ScrollArea } from "../../components/ui/scroll-area";
import type { CopilotSession } from "./api";
import { CONTEXT_KIND_LABELS, formatCopilotDate } from "./labels";

export type CopilotSessionFilter = "all" | "open" | "archived";

const FILTER_LABELS: readonly { readonly key: CopilotSessionFilter; readonly label: string }[] = [
  { key: "all", label: "Все" },
  { key: "open", label: "Открытые" },
  { key: "archived", label: "Архив" },
];

function matchesFilter(session: CopilotSession, filter: CopilotSessionFilter): boolean {
  if (filter === "open") {
    return session.status === "OPEN";
  }
  if (filter === "archived") {
    return session.status === "ARCHIVED";
  }
  return true;
}

export type CopilotSessionListProps = {
  readonly sessions: readonly CopilotSession[];
  readonly activeSessionId?: string | null | undefined;
  readonly filter: CopilotSessionFilter;
  readonly onFilterChange: (filter: CopilotSessionFilter) => void;
  readonly onNewSession: () => void;
  readonly onSelect: (sessionId: string) => void;
};

export function CopilotSessionList({
  sessions,
  activeSessionId,
  filter,
  onFilterChange,
  onNewSession,
  onSelect,
}: CopilotSessionListProps) {
  const visible = sessions.filter((session) => matchesFilter(session, filter));
  return (
    <aside
      className="copilot-sessions flex max-h-[160px] min-h-0 min-w-0 flex-col gap-2.5 rounded-[20px] bg-surface p-3 shadow-[var(--shadow-card)] lg:max-h-none"
      data-testid="copilot-sessions"
      aria-label="Мои диалоги"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[15px] font-semibold tracking-[-0.012em] text-fg">Мои диалоги</h2>
        <Button
          type="button"
          variant="secondary"
          size="xs"
          data-variant="secondary"
          className="copilot-new-session"
          data-testid="copilot-new-session"
          onClick={onNewSession}
        >
          Новый диалог
        </Button>
      </div>

      <div className="flex flex-wrap gap-1" role="group" aria-label="Фильтр диалогов">
        {FILTER_LABELS.map((entry) => {
          const active = filter === entry.key;
          return (
            <button
              key={entry.key}
              type="button"
              className={
                active
                  ? "h-7 rounded-full bg-[var(--select-soft)] px-2.5 text-[12px] font-medium text-[var(--select-text)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--select)]"
                  : "h-7 rounded-full px-2.5 text-[12px] font-medium text-fg-muted outline-none transition hover:bg-[var(--fill-muted)] focus-visible:ring-2 focus-visible:ring-[var(--select)]"
              }
              data-testid={`copilot-filter-${entry.key}`}
              aria-pressed={active}
              onClick={() => onFilterChange(entry.key)}
            >
              {entry.label}
            </button>
          );
        })}
      </div>

      {visible.length === 0 ? (
        <EmptyState
          variant="first-use"
          align="start"
          size="sm"
          title="Диалогов пока нет"
          description="Начните новый диалог или измените фильтр."
        >
          <ul className="state__chips m-0 flex list-none flex-wrap gap-1.5 p-0 text-[12px] text-fg-muted">
            <li>новый диалог</li>
            <li>фильтр</li>
          </ul>
        </EmptyState>
      ) : (
        <ScrollArea className="min-h-0 flex-1 overflow-hidden">
          <ul
            className="flex min-w-0 flex-col gap-1 pr-1"
            data-testid="copilot-session-list"
          >
            {visible.map((session) => {
              const active = session.id === activeSessionId;
              return (
                <li key={session.id} className="min-w-0">
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    shape="rounded"
                    className={
                      active
                        ? "copilot-session-item copilot-session-item--active !h-auto !w-full !shrink !justify-start !whitespace-normal !rounded-[14px] !bg-[var(--select-soft)] !px-2.5 !py-2 !text-left border-l-2 border-l-[var(--select)]"
                        : "copilot-session-item !h-auto !w-full !shrink !justify-start !whitespace-normal !rounded-[14px] !px-2.5 !py-2 !text-left"
                    }
                    data-testid="copilot-session-item"
                    aria-current={active ? "page" : undefined}
                    title={session.id}
                    onClick={() => onSelect(session.id)}
                  >
                    <span className="flex min-w-0 flex-1 flex-col gap-1">
                      <span className="line-clamp-1 block text-[13px] font-medium leading-[1.35] text-fg">
                        {session.title}
                      </span>
                      <span className="flex flex-wrap items-center gap-x-1 text-[12px] font-normal leading-4 text-fg-muted">
                        <span>{CONTEXT_KIND_LABELS[session.context.kind] ?? session.context.kind}</span>
                        <span aria-hidden="true">·</span>
                        <span>{formatCopilotDate(session.lastMessageAt)}</span>
                        <span aria-hidden="true">·</span>
                        <span>{session.messageCount} сообщений</span>
                        <span className="sr-only">{session.context.kind}</span>
                      </span>
                    </span>
                  </Button>
                </li>
              );
            })}
          </ul>
        </ScrollArea>
      )}
    </aside>
  );
}
