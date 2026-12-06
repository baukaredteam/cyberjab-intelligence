export type ReassessmentBadgeProps = {
  readonly required: boolean;
  readonly revisionNo: number;
  readonly canReassess: boolean;
  readonly busy: boolean;
  readonly onReassess?: () => void;
  readonly overrideStale?: boolean;
};

export function ReassessmentBadge({
  required,
  revisionNo,
  canReassess,
  busy,
  onReassess,
  overrideStale = false,
}: ReassessmentBadgeProps) {
  if (!required) {
    return null;
  }
  return (
    <div className="reassessment" data-testid="reassessment-badge">
      <div>
        <strong>Требуется переоценка</strong>
        <p className="muted">
          {overrideStale
            ? "После изменения профиля, PIR или инвентаря ваше человеческое решение устарело. Переоцените материал и подтвердите вывод заново."
            : "После одобрения новой ревизии профиля, PIR или инвентаря контекст изменился. Лента обновится только после явного пересчёта."}
        </p>
        {!canReassess && (
          <p className="muted" data-testid="reassessment-role-hint">
            Пересчёт доступен аналитику, стюарду или ревьюеру.
          </p>
        )}
      </div>
      {canReassess && onReassess && (
        <button
          type="button"
          className="primary"
          data-testid="reassessment-run"
          disabled={busy}
          onClick={onReassess}
        >
          {busy ? "Пересчёт…" : `Переоценить ревизию ${revisionNo}`}
        </button>
      )}
    </div>
  );
}
