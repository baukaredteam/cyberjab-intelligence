import type { CustomerHistoryEntry } from "../../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import type { PanelStatus } from "./ProfilePanel";

export type HistoryPanelProps = {
  readonly status: PanelStatus;
  readonly error?: unknown;
  readonly entries?: CustomerHistoryEntry[] | undefined;
};

function approvalState(entry: CustomerHistoryEntry): string {
  if (!entry.approval) {
    return "—";
  }
  if (entry.approval.decision === "REJECTED") {
    return "отклонено";
  }
  return entry.approval.active ? "одобрено" : "одобрение неактивно";
}

function formatTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "неизвестно";
  }
  return new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(date);
}

export function HistoryPanel({ status, error, entries }: HistoryPanelProps) {
  if (status === "pending") {
    return <LoadingState label="Загрузка истории…" />;
  }
  if (status === "error") {
    return <ErrorBanner error={error} />;
  }
  if (!entries || entries.length === 0) {
    return <EmptyState title="История пуста" hint="Ревизии и аудит-события появятся здесь." />;
  }
  return (
    <div className="panel" data-testid="history-panel">
      <ul className="history">
        {entries.map((entry) => (
          <li key={`${entry.kind}-${entry.id}`}>
            <div className="row spread">
              <strong>
                {entry.kind === "revision"
                  ? `Ревизия ${entry.entity_type ?? "profile"} №${entry.revision_no ?? "?"}`
                  : `Аудит: ${entry.action ?? "неизвестно"}`}
              </strong>
              <small>{formatTime(entry.occurred_at)}</small>
            </div>
            <small>
              Автор: {entry.actor_email ?? "неизвестно"} · Статус: {approvalState(entry)}
            </small>
            {entry.content_digest ? (
              <small className="mono">digest: {entry.content_digest.slice(0, 16)}…</small>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
