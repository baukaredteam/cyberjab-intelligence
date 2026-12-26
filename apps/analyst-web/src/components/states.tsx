import type { ApiError } from "../api/client";

export function LoadingState({ label = "Загрузка…" }: { label?: string }) {
  return (
    <div className="state" data-testid="loading-state" role="status" aria-live="polite">
      {label}
    </div>
  );
}

export type EmptyStateAction = {
  readonly label: string;
  readonly href?: string | undefined;
  readonly onClick?: (() => void) | undefined;
};

export type EmptyStateProps = {
  readonly title: string;
  readonly hint?: string | undefined;
  /** Two to four short hint chips; they are text, never buttons. */
  readonly chips?: readonly string[] | undefined;
  /** At most one quiet action. */
  readonly action?: EmptyStateAction | null | undefined;
};

export function EmptyState({ title, hint, chips, action }: EmptyStateProps) {
  return (
    <div className="state state--empty" data-testid="empty-state" role="status">
      <strong className="state__title">{title}</strong>
      {hint && <span className="state__hint">{hint}</span>}
      {chips && chips.length > 0 ? (
        <ul className="state__chips" aria-label="Подсказки">
          {chips.map((chip) => (
            <li key={chip}>{chip}</li>
          ))}
        </ul>
      ) : null}
      {action ? (
        action.href ? (
          <a className="state__action" href={action.href}>
            {action.label}
          </a>
        ) : (
          <button type="button" className="secondary state__action" onClick={action.onClick}>
            {action.label}
          </button>
        )
      ) : null}
    </div>
  );
}

export function ErrorBanner({ error }: { error: unknown }) {
  const apiError = error as ApiError | undefined;
  const message = apiError?.message ?? (error instanceof Error ? error.message : "Неизвестная ошибка");
  const correlation = apiError?.correlationId;
  return (
    <div className="state state--error" data-testid="error-banner" role="alert">
      <strong>Ошибка: {message}</strong>
      {correlation && <small>Код обращения: {correlation}</small>}
    </div>
  );
}
