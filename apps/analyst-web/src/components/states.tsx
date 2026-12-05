import type { ApiError } from "../api/client";

export function LoadingState({ label = "Загрузка…" }: { label?: string }) {
  return (
    <div className="state" data-testid="loading-state" role="status" aria-live="polite">
      {label}
    </div>
  );
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="state state--empty" data-testid="empty-state" role="status">
      <strong>{title}</strong>
      {hint && <span>{hint}</span>}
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
