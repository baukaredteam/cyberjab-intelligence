import { CopyValue } from "../../components/CopyValue";
import { StatusBadge } from "../../components/StatusBadge";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { huntStatus } from "../../components/status";
import type { HuntHypothesisCard } from "./api";
import { CONFIDENCE_LABELS, shortId } from "./labels";

export type HuntHypothesisCardViewProps = {
  readonly card: HuntHypothesisCard;
  readonly customerNames?: ReadonlyMap<string, string>;
};

const SOURCE_LABELS: Record<string, string> = {
  DETERMINISTIC: "детерминированный маппинг",
  LLM_PROPOSED: "предложено LLM",
};

export function HuntHypothesisCardView({
  card,
  customerNames,
}: HuntHypothesisCardViewProps) {
  const { admiralty, aqlDraft } = card;
  const mapping = aqlDraft.mapping ?? [];
  const hasReviewDetails =
    Boolean(card.note) ||
    Boolean(card.linkedAsset) ||
    Boolean(card.linkedCustomerId);
  const linkedCustomerName = card.linkedCustomerId
    ? customerNames?.get(card.linkedCustomerId) ?? shortId(card.linkedCustomerId)
    : null;

  return (
    <article className="hunt-card" data-testid="hunt-hypothesis-card">
      <header className="hunt-card__head">
        <div>
          <p className="eyebrow">Формулировка гипотезы</p>
          <h2 data-testid="hunt-card-statement">{card.statement}</h2>
        </div>
        <StatusBadge spec={huntStatus(card.status)} testId="hunt-card-status" />
      </header>

      <dl className="hunt-meta">
        <div className="hunt-meta__cell">
          <dt>ATT&amp;CK</dt>
          <dd>
            <code data-testid="hunt-card-technique">{card.techniqueId}</code>
          </dd>
        </div>
        <div className="hunt-meta__cell">
          <dt>Лог-источник</dt>
          <dd data-testid="hunt-card-log-source">{card.logSourceType}</dd>
        </div>
        <div className="hunt-meta__cell">
          <dt>Admiralty</dt>
          <dd data-testid="hunt-card-admiralty">
            <span className="hunt-code">источник {admiralty.sourceReliability ?? "—"}</span>
            <span className="hunt-code">
              достоверность {admiralty.informationCredibility ?? "—"}
            </span>
            <span className="hunt-code">
              уверенность {CONFIDENCE_LABELS[admiralty.confidence]} ({admiralty.confidence})
            </span>
          </dd>
        </div>
      </dl>

      <section className="hunt-section" data-testid="hunt-card-evidence">
        <h3>Цитаты из репорта</h3>
        <p className="muted hunt-section__hint">
          Каждая цитата сверена кодом с одобренной ревизией репорта.
        </p>
        <ul className="hunt-evidence">
          {card.evidence.map((item) => (
            <li
              key={`${item.reportRevisionId}:${item.quote}`}
              className="hunt-quote"
              data-testid="hunt-evidence-quote"
            >
              <blockquote>«{item.quote}»</blockquote>
              <div className="hunt-quote__meta">
                <span className="pill pill--match" data-testid="hunt-evidence-verified">
                  Проверено кодом
                </span>
                <span className="muted">цитата из одобренной ревизии отчёта</span>
              </div>
              <TechnicalDetails summary="Ревизия и digest цитаты">
                <CopyValue
                  value={item.reportRevisionId}
                  label="ID ревизии отчёта"
                  display={`ревизия ${shortId(item.reportRevisionId)}`}
                />
                <CopyValue
                  value={item.reportDigest}
                  label="digest отчёта"
                  display={`digest ${shortId(item.reportDigest)}`}
                />
              </TechnicalDetails>
            </li>
          ))}
        </ul>
      </section>

      <section className="hunt-section" data-testid="hunt-card-aql">
        <div className="row spread hunt-section__head">
          <h3>Черновик AQL</h3>
          <span
            className={
              aqlDraft.staticCheck === "PASS" ? "pill pill--match" : "pill pill--no_match"
            }
            data-testid="hunt-aql-static-check"
          >
            static-check: {aqlDraft.staticCheck}
          </span>
        </div>
        <pre className="code-block" data-testid="hunt-aql-query">
          {aqlDraft.query}
        </pre>
        {aqlDraft.note ? <p className="muted">{aqlDraft.note}</p> : null}

        <div className="table-scroll">
          <table className="hunt-table" data-testid="hunt-aql-mapping">
            <thead>
              <tr>
                <th scope="col">Поле Sigma</th>
                <th scope="col">Поле QRadar</th>
                <th scope="col">Источник маппинга</th>
              </tr>
            </thead>
            <tbody>
              {mapping.length === 0 ? (
                <tr>
                  <td colSpan={3} className="muted">
                    Маппинг полей не сформирован.
                  </td>
                </tr>
              ) : (
                mapping.map((row) => (
                  <tr
                    key={`${row.sigmaField}:${row.qradarField}:${row.source}`}
                    data-testid="hunt-aql-mapping-row"
                  >
                    <td className="mono">{row.sigmaField}</td>
                    <td className="mono">{row.qradarField}</td>
                    <td>
                      <span
                        className={
                          row.source === "DETERMINISTIC"
                            ? "pill pill--match"
                            : "pill pill--unknown"
                        }
                      >
                        {row.source}
                      </span>
                      <small className="muted"> {SOURCE_LABELS[row.source]}</small>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <p className="muted">
          Запрос не выполняется в QRadar; это черновик для проверки аналитиком.
        </p>
      </section>

      {hasReviewDetails ? (
        <section className="hunt-section" data-testid="hunt-card-review">
          <h3>Решение ревью</h3>
          <dl className="hunt-review-meta">
            <div>
              <dt>Заметка</dt>
              <dd>{card.note ?? "—"}</dd>
            </div>
            <div>
              <dt>Привязанный клиент</dt>
              <dd>{linkedCustomerName ?? "—"}</dd>
            </div>
            <div>
              <dt>Актив</dt>
              <dd>
                {card.linkedAsset
                  ? `${card.linkedAsset.name} · ${card.linkedAsset.scope}`
                  : "—"}
              </dd>
            </div>
          </dl>
        </section>
      ) : null}

      <footer className="hunt-card__foot muted">
        создана {card.createdAt}
      </footer>
      <TechnicalDetails summary="Технические детали" testId="hunt-card-technical">
        <CopyValue
          value={card.id}
          label="ID гипотезы"
          display={`id ${shortId(card.id)}`}
        />
        <CopyValue
          value={card.contentDigest}
          label="digest гипотезы"
          display={`digest ${shortId(card.contentDigest)}`}
        />
      </TechnicalDetails>
    </article>
  );
}
