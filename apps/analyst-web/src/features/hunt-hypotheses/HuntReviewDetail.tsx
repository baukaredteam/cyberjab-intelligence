import { StatusBadge } from "../../components/StatusBadge";
import { huntStatus } from "../../components/status";
import type { HuntHypothesisCard } from "./api";
import { CONFIDENCE_LABELS } from "./labels";

export type CustomerOption = {
  readonly id: string;
  readonly name: string;
};

export type HuntReviewDetailProps = {
  readonly card: HuntHypothesisCard;
  readonly note: string;
  readonly onNoteChange: (value: string) => void;
  readonly linkedCustomerId: string;
  readonly customers: readonly CustomerOption[];
  readonly onLinkedCustomerChange: (value: string) => void;
  readonly assetName: string;
  readonly onAssetNameChange: (value: string) => void;
  readonly assetScope: string;
  readonly onAssetScopeChange: (value: string) => void;
  readonly canDecide: boolean;
  readonly busy: boolean;
  readonly onDecide: (decision: "ACCEPT" | "REJECT") => void;
  readonly showRequestChanges?: boolean | undefined;
  readonly onRequestChanges?: (() => void) | undefined;
};

export function HuntReviewDetail({
  card,
  note,
  onNoteChange,
  linkedCustomerId,
  customers,
  onLinkedCustomerChange,
  assetName,
  onAssetNameChange,
  assetScope,
  onAssetScopeChange,
  canDecide,
  busy,
  onDecide,
  showRequestChanges = false,
  onRequestChanges,
}: HuntReviewDetailProps) {
  const disabled = !canDecide || busy;
  return (
    <div className="hunt-review" data-testid="hunt-review-detail">
      <header className="hunt-review__head">
        <div>
          <p className="eyebrow">Гипотеза на ревью</p>
          <h2>{card.statement}</h2>
        </div>
        <StatusBadge spec={huntStatus(card.status)} testId="hunt-review-status" />
      </header>

      <dl className="hunt-meta hunt-meta--compact">
        <div className="hunt-meta__cell">
          <dt>ATT&amp;CK</dt>
          <dd>
            <code>{card.techniqueId}</code>
          </dd>
        </div>
        <div className="hunt-meta__cell">
          <dt>Лог-источник</dt>
          <dd>{card.logSourceType}</dd>
        </div>
        <div className="hunt-meta__cell">
          <dt>Уверенность</dt>
          <dd>
            {CONFIDENCE_LABELS[card.admiralty.confidence]} ({card.admiralty.confidence})
          </dd>
        </div>
        <div className="hunt-meta__cell">
          <dt>Цитат проверено</dt>
          <dd>{card.evidence.length}</dd>
        </div>
      </dl>

      <div className="hunt-review__form">
        <label className="field" htmlFor="hunt-review-note">
          Заметка ревьюера
          <textarea
            id="hunt-review-note"
            data-testid="hunt-review-note"
            value={note}
            maxLength={4000}
            placeholder="Что проверено и почему решение такое"
            onChange={(event) => onNoteChange(event.target.value)}
          />
        </label>

        <div className="hunt-review__grid">
          <label className="field" htmlFor="hunt-review-linked-customer">
            Привязка к клиенту
            <select
              id="hunt-review-linked-customer"
              data-testid="hunt-review-linked-customer"
              value={linkedCustomerId}
              onChange={(event) => onLinkedCustomerChange(event.target.value)}
            >
              <option value="">Без привязки</option>
              {customers.map((customer) => (
                <option key={customer.id} value={customer.id}>
                  {customer.name}
                </option>
              ))}
            </select>
          </label>
          <label className="field" htmlFor="hunt-review-asset-name">
            Актив (имя)
            <input
              id="hunt-review-asset-name"
              data-testid="hunt-review-asset-name"
              type="text"
              value={assetName}
              maxLength={200}
              placeholder="например, dc-01"
              onChange={(event) => onAssetNameChange(event.target.value)}
            />
          </label>
          <label className="field" htmlFor="hunt-review-asset-scope">
            Актив (область)
            <input
              id="hunt-review-asset-scope"
              data-testid="hunt-review-asset-scope"
              type="text"
              value={assetScope}
              maxLength={300}
              placeholder="например, corp.example"
              onChange={(event) => onAssetScopeChange(event.target.value)}
            />
          </label>
        </div>
      </div>

      {!canDecide ? (
        <p className="muted hunt-review__hint" data-testid="hunt-review-role-hint">
          Только роль REVIEWER принимает решение. Автор гипотезы не может ревьюировать свою
          карточку.
        </p>
      ) : null}

      <div className="row hunt-review__actions">
        <button
          type="button"
          className="primary"
          data-testid="hunt-review-accept"
          disabled={disabled}
          onClick={() => onDecide("ACCEPT")}
        >
          {busy ? "Сохранение…" : "Принять"}
        </button>
        {showRequestChanges && onRequestChanges ? (
          <button
            type="button"
            data-testid="hunt-review-request-changes"
            disabled={disabled}
            onClick={onRequestChanges}
          >
            На доработку
          </button>
        ) : null}
        <button
          type="button"
          className="danger"
          data-testid="hunt-review-reject"
          disabled={disabled}
          onClick={() => onDecide("REJECT")}
        >
          Отклонить
        </button>
      </div>
    </div>
  );
}
