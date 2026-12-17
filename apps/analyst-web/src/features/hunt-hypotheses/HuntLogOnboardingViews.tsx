import type {
  HuntLogStructureOut,
  HuntPreviewEntry,
  HuntSuggestionOut,
  HuntSuggestionPreviewOut,
} from "./api";
import { shortId } from "./labels";

export type HuntLogStructureViewProps = {
  readonly structure: HuntLogStructureOut;
  readonly canConfirm: boolean;
  readonly busy: boolean;
  readonly onConfirm: () => void;
};

export function HuntLogStructureView({
  structure,
  canConfirm,
  busy,
  onConfirm,
}: HuntLogStructureViewProps) {
  const fields = structure.fields;
  const eventNames = structure.eventNames ?? [];
  return (
    <section className="hunt-log-structure" data-testid="hunt-log-structure">
      <div className="row spread">
        <div>
          <p className="eyebrow">Структура лога (ИИ видит только её)</p>
          <h3>{structure.logSourceType}</h3>
          <small className="muted">
            {structure.sourceCategory} · формат {structure.detectedFormat} · digest{" "}
            <span className="mono">{shortId(structure.sourceDigest)}</span>
          </small>
        </div>
        <span
          className={
            structure.redactionConfirmed ? "pill pill--match" : "pill pill--unknown"
          }
          data-testid="hunt-log-redaction-status"
        >
          {structure.redactionConfirmed
            ? "Редакция подтверждена"
            : "Ожидает подтверждения ревьюера"}
        </span>
      </div>

      <section aria-label="Группы EVENT NAME">
        <h4>События (EVENT NAME)</h4>
        {eventNames.length === 0 ? (
          <p className="muted">EVENT NAME не найден в загруженном логе.</p>
        ) : (
          <ul className="chip-list" data-testid="hunt-log-event-names">
            {eventNames.map((name) => (
              <li key={name} className="pill pill--not_applicable">
                {name}
              </li>
            ))}
          </ul>
        )}
      </section>

      <div className="table-scroll">
        <table className="hunt-table" data-testid="hunt-log-fields">
          <thead>
            <tr>
              <th scope="col">Поле</th>
              <th scope="col">Тип</th>
              <th scope="col">Примеры</th>
              <th scope="col">PII</th>
            </tr>
          </thead>
          <tbody>
            {fields.map((field) => (
              <tr key={field.name} data-testid="hunt-log-field">
                <td className="mono">{field.name}</td>
                <td className="mono">{field.type}</td>
                <td className="mono">{(field.examples ?? ["***"]).join(", ")}</td>
                <td>{field.pii ? "да" : "нет"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {canConfirm && !structure.redactionConfirmed ? (
        <div className="row">
          <button
            type="button"
            className="primary"
            data-testid="hunt-log-confirm"
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? "Подтверждение…" : "Подтвердить редакцию"}
          </button>
        </div>
      ) : null}
    </section>
  );
}

export type HuntSuggestionViewProps = {
  readonly structure: HuntLogStructureOut;
  readonly suggestion: HuntSuggestionOut | null;
  readonly preview: HuntSuggestionPreviewOut | null;
  readonly canPropose: boolean;
  readonly canDecide: boolean;
  readonly busy: boolean;
  readonly notice: string | null;
  readonly onPropose: () => void;
  readonly onDecide: (decision: "ACCEPT" | "REJECT") => void;
};

function describeEntry(entry: HuntPreviewEntry): string {
  const changes = (entry.changes ?? []).join(", ");
  const suffix = changes ? ` · ${changes}` : "";
  return `${entry.op} · ${entry.field}${suffix}`;
}

export function HuntSuggestionView({
  structure,
  suggestion,
  preview,
  canPropose,
  canDecide,
  busy,
  notice,
  onPropose,
  onDecide,
}: HuntSuggestionViewProps) {
  const proposeDisabled = busy || !structure.redactionConfirmed || suggestion !== null;
  const canDecideNow =
    canDecide && suggestion !== null && suggestion.status === "PROPOSED" && !busy;
  return (
    <section className="hunt-log-suggestion" aria-label="Предложение полей">
      <div className="row spread">
        <div>
          <h3>Предложение полей инвентаря</h3>
          <small className="muted">
            Модель получает только структуру после подтверждённой редакции.
          </small>
        </div>
        {canPropose ? (
          <button
            type="button"
            className="primary"
            data-testid="hunt-log-propose"
            disabled={proposeDisabled}
            onClick={onPropose}
          >
            {busy ? "Отправка…" : suggestion ? "Поля предложены" : "Предложить поля"}
          </button>
        ) : (
          <small className="muted" data-testid="hunt-log-propose-hint">
            Предложить поля может роль CUSTOMER_STEWARD.
          </small>
        )}
      </div>

      {notice ? (
        <p className="notice" data-testid="hunt-log-notice" role="status">
          {notice}
        </p>
      ) : null}

      {suggestion ? (
        <div className="hunt-log-suggestion__card" data-testid="hunt-log-suggestion">
          <div className="row spread">
            <div>
              <strong>{suggestion.sourceCategory}</strong>
              <small className="muted"> · {suggestion.product}</small>
            </div>
            <span
              className={
                suggestion.status === "ACCEPTED"
                  ? "pill pill--match"
                  : suggestion.status === "REJECTED"
                    ? "pill pill--no_match"
                    : "pill pill--unknown"
              }
            >
              {suggestion.status}
            </span>
          </div>
          <div className="table-scroll">
            <table className="hunt-table">
              <thead>
                <tr>
                  <th scope="col">Поле</th>
                  <th scope="col">Тип</th>
                  <th scope="col">Примеры</th>
                  <th scope="col">PII</th>
                </tr>
              </thead>
              <tbody>
                {suggestion.fields.map((field) => (
                  <tr key={field.name} data-testid="hunt-log-suggested-field">
                    <td className="mono">{field.name}</td>
                    <td className="mono">{field.type}</td>
                    <td className="mono">{(field.examples ?? ["***"]).join(", ")}</td>
                    <td>{field.pii ? "да" : "нет"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {preview ? (
            <div className="hunt-log-preview" data-testid="hunt-log-preview">
              <h4>Превью ревизии инвентаря</h4>
              <ul>
                {preview.entries.map((entry) => (
                  <li key={entry.field} className="mono">
                    {describeEntry(entry)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {canDecideNow ? (
            <div className="row">
              <button
                type="button"
                className="primary"
                data-testid="hunt-log-accept"
                disabled={busy}
                onClick={() => onDecide("ACCEPT")}
              >
                Принять в инвентарь
              </button>
              <button
                type="button"
                className="danger"
                data-testid="hunt-log-reject"
                disabled={busy}
                onClick={() => onDecide("REJECT")}
              >
                Отклонить
              </button>
            </div>
          ) : null}
        </div>
      ) : (
        <p className="muted">
          {structure.redactionConfirmed
            ? "Редакция подтверждена. Можно запросить предложение полей."
            : "Сначала ревьюер подтверждает редакцию, затем стюард запрашивает поля."}
        </p>
      )}
    </section>
  );
}
