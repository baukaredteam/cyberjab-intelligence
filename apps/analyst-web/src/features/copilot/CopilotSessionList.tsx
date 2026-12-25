import { EmptyState } from "../../components/states";
import type { CopilotSession } from "./api";
import {
  CONTEXT_KIND_LABELS,
  formatCopilotDate,
  shortId,
} from "./labels";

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
    <aside className="copilot-sessions" data-testid="copilot-sessions" aria-label="Мои диалоги">
      <div className="copilot-sessions__head">
        <div>
          <p className="eyebrow">Только ваши сессии</p>
          <h2>Мои диалоги</h2>
        </div>
        <button
          type="button"
          className="primary copilot-new-session"
          data-testid="copilot-new-session"
          onClick={onNewSession}
        >
          Новый диалог
        </button>
      </div>

      <div className="row copilot-filters" role="group" aria-label="Фильтр диалогов">
        {FILTER_LABELS.map((entry) => (
          <button
            key={entry.key}
            type="button"
            className={filter === entry.key ? "chip chip--active" : "chip"}
            data-testid={`copilot-filter-${entry.key}`}
            aria-pressed={filter === entry.key}
            onClick={() => onFilterChange(entry.key)}
          >
            {entry.label}
          </button>
        ))}
      </div>

      {visible.length === 0 ? (
        <EmptyState
          title="Диалогов пока нет"
          hint="Начните новый диалог или измените фильтр."
        />
      ) : (
        <ul className="copilot-session-list" data-testid="copilot-session-list">
          {visible.map((session) => {
            const active = session.id === activeSessionId;
            return (
              <li key={session.id}>
                <button
                  type="button"
                  className={
                    active
                      ? "copilot-session-item copilot-session-item--active"
                      : "copilot-session-item"
                  }
                  data-testid="copilot-session-item"
                  aria-current={active ? "page" : undefined}
                  onClick={() => onSelect(session.id)}
                >
                  <span className="copilot-session-item__title">{session.title}</span>
                  <span className="copilot-session-item__meta">
                    <span className="pill pill--not_applicable copilot-kind-pill">
                      {session.context.kind}
                    </span>
                    <small className="muted">
                      {CONTEXT_KIND_LABELS[session.context.kind] ?? session.context.kind}
                    </small>
                  </span>
                  <span className="copilot-session-item__foot mono muted">
                    <span>{formatCopilotDate(session.lastMessageAt)}</span>
                    <span>{session.messageCount} сообщ.</span>
                    <span title={session.id}>{shortId(session.id)}</span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </aside>
  );
}
