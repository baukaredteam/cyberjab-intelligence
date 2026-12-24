import type { HuntOutcome } from "./api";
import { TYPED_OUTCOME_LABELS, VERDICT_LABELS } from "./labels";

export function HarnessOutcomeResult({ outcome }: { readonly outcome: HuntOutcome }) {
  const counts = outcome.validation.dispositionCounts;
  const firstOutcome = outcome.typedOutcomes[0];
  return (
    <section className="harness-outcome-result" data-testid="harness-outcome-result">
      {outcome.escalate ? (
        <div
          className="harness-escalation"
          data-testid="harness-outcome-escalation"
          role="alert"
        >
          <strong>Эскалация: SUSPICIOUS_SECURITY_EVENT</strong>
          <span>
            TP или UNDETERMINED требуют эскалации в SOC; эта строка идёт первой в
            отчёте S7.
          </span>
        </div>
      ) : null}

      <div className="harness-result-grid">
        <div>
          <span className="harness-meta-label">Вердикт</span>
          <strong data-testid="harness-outcome-verdict">
            {VERDICT_LABELS[outcome.verdict] ?? outcome.verdict}
          </strong>
        </div>
        <div>
          <span className="harness-meta-label">Покрытие</span>
          <strong>{outcome.coverageConfirmed ? "подтверждено" : "не подтверждено"}</strong>
        </div>
        <div>
          <span className="harness-meta-label">Окно в retention</span>
          <strong>{outcome.validation.windowWithinRetention ? "да" : "нет"}</strong>
        </div>
        <div>
          <span className="harness-meta-label">Все истории</span>
          <strong>{outcome.validation.allStoriesExecuted ? "выполнены" : "не все"}</strong>
        </div>
      </div>

      <dl className="harness-counts" aria-label="Диспозиции hits">
        <div>
          <dt>TP</dt>
          <dd data-testid="harness-count-TP">{counts.TP}</dd>
        </div>
        <div>
          <dt>FP</dt>
          <dd>{counts.FP}</dd>
        </div>
        <div>
          <dt>BENIGN</dt>
          <dd>{counts.BENIGN}</dd>
        </div>
        <div>
          <dt>UNDETERMINED</dt>
          <dd data-testid="harness-count-UNDETERMINED">{counts.UNDETERMINED}</dd>
        </div>
        <div>
          <dt>Неразмеченные hits</dt>
          <dd>{outcome.validation.untriagedHits}</dd>
        </div>
      </dl>

      <div>
        <span className="harness-meta-label">Typed outcomes (порядок из gate)</span>
        {outcome.typedOutcomes.length === 0 ? (
          <p className="muted">Типизированные исходы не выбраны.</p>
        ) : (
          <ol className="harness-typed-outcomes">
            {outcome.typedOutcomes.map((item, index) => (
              <li key={item} data-testid="harness-typed-outcome-item">
                <code>{item}</code>
                <span>{TYPED_OUTCOME_LABELS[item]}</span>
                {index === 0 && outcome.escalate && item === firstOutcome ? (
                  <span className="pill pill--no_match">первая строка</span>
                ) : null}
              </li>
            ))}
          </ol>
        )}
      </div>

      {outcome.validation.reasonCodes.length > 0 ? (
        <p className="muted">
          Коды причины:{" "}
          <code data-testid="harness-outcome-reason-codes">
            {outcome.validation.reasonCodes.join(", ")}
          </code>
        </p>
      ) : null}
    </section>
  );
}
