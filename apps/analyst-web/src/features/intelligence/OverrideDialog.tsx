import { useEffect, useState } from "react";

import { ErrorBanner } from "../../components/states";

export type OverrideOutcome = "MATCH" | "NO_MATCH" | "UNKNOWN";

const OUTCOME_OPTIONS: { value: OverrideOutcome; label: string }[] = [
  { value: "MATCH", label: "Соответствие" },
  { value: "NO_MATCH", label: "Не соответствует" },
  { value: "UNKNOWN", label: "Неизвестно" },
];

export function canSubmitOverride(rationale: string): boolean {
  return rationale.trim().length > 0;
}

export type OverrideDialogProps = {
  readonly open: boolean;
  readonly currentOutcome: OverrideOutcome;
  readonly stale: boolean;
  readonly busy: boolean;
  readonly error?: Error | null;
  readonly onCancel: () => void;
  readonly onSubmit: (outcome: OverrideOutcome, rationale: string) => void;
};

export function OverrideDialog({
  open,
  currentOutcome,
  stale,
  busy,
  error,
  onCancel,
  onSubmit,
}: OverrideDialogProps) {
  const [outcome, setOutcome] = useState<OverrideOutcome>(currentOutcome);
  const [rationale, setRationale] = useState("");

  useEffect(() => {
    if (open) {
      setOutcome(currentOutcome);
      setRationale("");
    }
  }, [open, currentOutcome]);

  if (!open) {
    return null;
  }
  const submittable = canSubmitOverride(rationale) && !busy;

  return (
    <section
      className="override"
      data-testid="override-dialog"
      role="dialog"
      aria-label="Решение человека по материалу"
    >
      <strong>{stale ? "Подтвердите решение заново" : "Решение человека"}</strong>
      <p className="muted">
        Решение создаёт неизменяемую ревизию с вашим обоснованием. Пересчёт
        системы не перезапишет её, но при смене контекста потребуется повторное
        подтверждение.
      </p>
      {stale && (
        <p className="muted" data-testid="override-stale">
          Контекст изменился после предыдущего решения. Проверьте факторы и
          подтвердите вывод заново.
        </p>
      )}
      <fieldset className="override__outcomes">
        <legend>Итог</legend>
        {OUTCOME_OPTIONS.map((option) => (
          <label key={option.value}>
            <input
              type="radio"
              name="override-outcome"
              value={option.value}
              checked={outcome === option.value}
              disabled={busy}
              onChange={() => setOutcome(option.value)}
            />
            {option.label}
          </label>
        ))}
      </fieldset>
      <label className="field">
        Обоснование
        <textarea
          data-testid="override-rationale"
          value={rationale}
          disabled={busy}
          maxLength={2000}
          onChange={(event) => setRationale(event.target.value)}
        />
      </label>
      {error && <ErrorBanner error={error} />}
      <div className="row">
        <button type="button" onClick={onCancel} disabled={busy}>
          Отмена
        </button>
        <button
          type="button"
          className="primary"
          data-testid="override-submit"
          disabled={!submittable}
          onClick={() => onSubmit(outcome, rationale.trim())}
        >
          {busy ? "Сохранение…" : "Сохранить решение"}
        </button>
      </div>
    </section>
  );
}
