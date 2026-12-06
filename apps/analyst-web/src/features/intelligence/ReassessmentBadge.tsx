export type ReassessmentBadgeProps = {
  readonly required: boolean;
  readonly revisionNo: number;
  readonly canReassess: boolean;
  readonly busy: boolean;
  readonly onReassess?: () => void;
};

export function ReassessmentBadge({
  required,
  revisionNo,
  canReassess,
  busy,
  onReassess,
}: ReassessmentBadgeProps) {
  if (!required) {
    return null;
  }
  return (
    <div className="reassessment" data-testid="reassessment-badge">
      <div>
        <strong>Требуется переоценка</strong>
        <p className="muted">
          После одобрения новой ревизии профиля, PIR или инвентаря контекст
          изменился. Лента обновится только после явного пересчёта.
        </p>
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
