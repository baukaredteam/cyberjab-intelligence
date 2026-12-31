import { TechnicalDetails } from "../../components/TechnicalDetails";
import {
  COVERAGE_STATUS_LABELS,
  SCORE_BAND_LABELS,
  type HypothesisAssessment,
  type StarterHunt,
} from "./hypothesis-assessment";

export type HarnessHypothesisAssessmentProps = {
  readonly assessment: HypothesisAssessment;
  readonly starterHunt: StarterHunt | null;
};

function shortId(value: string): string {
  return value.length > 16 ? `${value.slice(0, 12)}…` : value;
}

function PlainList({ values, testId }: { readonly values: readonly string[]; readonly testId?: string | undefined }) {
  return (
    <ul className="m14-list" data-testid={testId}>
      {values.map((value, index) => (
        <li key={`${index}-${value}`} className="m14-list__item">
          {value}
        </li>
      ))}
    </ul>
  );
}

/**
 * Read-only v2 assessment panel for H1 review. Renders parsed artifact fields as
 * plain text only; never issues network requests and never interprets HTML.
 */
export function HarnessHypothesisAssessment({
  assessment,
  starterHunt,
}: HarnessHypothesisAssessmentProps) {
  const { score, coverage, novelty, able, quality } = assessment;
  const threshold = novelty.threshold.toFixed(2);

  return (
    <section
      className="m14-assessment"
      data-testid="m14-assessment"
      aria-label="Оценка гипотезы v2"
    >
      <div className="m14-assessment__head">
        <div className="m14-score">
          <span className="m14-score__caption">Приоритет в очереди</span>
          <strong className="m14-score__value" data-testid="m14-score-value">
            {score.value} / 100
          </strong>
          <span className="m14-score__band" data-testid="m14-score-band">
            {SCORE_BAND_LABELS[score.band]}
          </span>
        </div>
        <dl className="m14-components" data-testid="m14-score-components">
          <div className="m14-components__item">
            <dt>Релевантность 0–20</dt>
            <dd>{score.components.relevance} / 20</dd>
          </div>
          <div className="m14-components__item">
            <dt>Покрытие 0–55</dt>
            <dd>{score.components.coverage} / 55</dd>
          </div>
          <div className="m14-components__item">
            <dt>Новизна 0–25</dt>
            <dd>{score.components.novelty} / 25</dd>
          </div>
        </dl>
      </div>

      <p className="m14-disclaimer" data-testid="m14-score-disclaimer">
        <strong>Приоритет очереди, не вероятность</strong>
        <span className="m14-disclaimer__en" lang="en">
          workflow priority, not probability
        </span>
      </p>

      {typeof assessment.modelScoreAudit === "number" ? (
        <p className="m14-audit" data-testid="m14-model-score-audit">
          Оценка модели: только аудит, не влияет на приоритет · {assessment.modelScoreAudit}
        </p>
      ) : null}

      {score.reasons.length > 0 ? (
        <TechnicalDetails summary="Основания оценки" testId="m14-score-reasons">
          <PlainList values={score.reasons} />
        </TechnicalDetails>
      ) : null}

      <div className="m14-sections">
        <section className="m14-section" aria-label="ABLE" data-testid="m14-able">
          <h4>ABLE</h4>
          <dl className="m14-able">
            <div className="m14-able__row">
              <dt>Актор (Actor)</dt>
              <dd>
                <span>{able.actor.text}</span>
                <span className="m14-tag">{able.actor.basis}</span>
                {able.actor.quoteIndexes.length > 0 ? (
                  <span className="m14-tag">цитаты: {able.actor.quoteIndexes.join(", ")}</span>
                ) : null}
              </dd>
            </div>
            <div className="m14-able__row">
              <dt>Поведение (Behavior)</dt>
              <dd>
                <span>{able.behavior.text}</span>
                <span className="m14-tag">{able.behavior.basis}</span>
                {able.behavior.quoteIndexes.length > 0 ? (
                  <span className="m14-tag">цитаты: {able.behavior.quoteIndexes.join(", ")}</span>
                ) : null}
              </dd>
            </div>
            <div className="m14-able__row">
              <dt>Локация (Location)</dt>
              <dd>
                <span>{able.location.text}</span>
                <span className="m14-tag">{able.location.basis}</span>
                {able.location.quoteIndexes.length > 0 ? (
                  <span className="m14-tag">цитаты: {able.location.quoteIndexes.join(", ")}</span>
                ) : null}
              </dd>
            </div>
            <div className="m14-able__row">
              <dt>Что искать (Evidence to look for)</dt>
              <dd>
                <span>{able.evidenceToLookFor.text}</span>
                <span className="m14-tag">{able.evidenceToLookFor.basis}</span>
                {able.evidenceToLookFor.quoteIndexes.length > 0 ? (
                  <span className="m14-tag">
                    цитаты: {able.evidenceToLookFor.quoteIndexes.join(", ")}
                  </span>
                ) : null}
              </dd>
            </div>
          </dl>
        </section>

        <section className="m14-section" aria-label="Почему и легитимный контраст">
          <h4>Почему и легитимный контраст</h4>
          <TechnicalDetails summary="Why" testId="m14-why">
            <p className="m14-text">{assessment.why}</p>
          </TechnicalDetails>
          <TechnicalDetails summary="Legitimate contrast" testId="m14-contrast">
            <p className="m14-text">{assessment.legitimateContrast}</p>
          </TechnicalDetails>
        </section>

        <section className="m14-section" aria-label="Требуемые данные" data-testid="m14-data-required">
          <h4>Требуемые данные</h4>
          {assessment.dataRequired.length === 0 ? (
            <p className="m14-text">Требования к данным не определены.</p>
          ) : (
            <ul className="m14-cards">
              {assessment.dataRequired.map((item, index) => (
                <li key={`${index}-${item.source}`} className="m14-card">
                  <div className="m14-card__head">
                    <code className="m14-code">{item.source}</code>
                    <span className="m14-tag">{item.purpose}</span>
                  </div>
                  <PlainList values={item.fields} />
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="m14-section" aria-label="Покрытие" data-testid="m14-coverage">
          <h4>Покрытие</h4>
          <p className="m14-text">
            Статус: <strong>{COVERAGE_STATUS_LABELS[coverage.status]}</strong> (
            {coverage.status}) · требуемых полей: {coverage.requiredFieldCount} · сопоставлено:{" "}
            {coverage.matchedFieldCount} · ревизия инвентаря:{" "}
            <code className="m14-code">{shortId(coverage.inventoryRevisionId)}</code>
          </p>
          {coverage.gapCodes.length > 0 ? (
            <div>
              <span className="m14-label">Пробелы покрытия</span>
              <PlainList values={coverage.gapCodes} />
            </div>
          ) : null}
          {coverage.requirements.length > 0 ? (
            <ul className="m14-cards">
              {coverage.requirements.map((item, index) => (
                <li key={`${index}-${item.source}`} className="m14-card">
                  <div className="m14-card__head">
                    <code className="m14-code">{item.source}</code>
                    <span className="m14-tag">{COVERAGE_STATUS_LABELS[item.status]}</span>
                  </div>
                  <p className="m14-text">
                    Источник в инвентаре:{" "}
                    <code className="m14-code">{item.matchedSource ?? "—"}</code>
                  </p>
                  {item.requiredFields.length > 0 ? (
                    <p className="m14-text">
                      Требуемые поля: {item.requiredFields.join(", ")}
                    </p>
                  ) : null}
                  {item.matchedFields.length > 0 ? (
                    <p className="m14-text">Сопоставленные поля: {item.matchedFields.join(", ")}</p>
                  ) : null}
                  {item.missingFields.length > 0 ? (
                    <p className="m14-text">Отсутствующие поля: {item.missingFields.join(", ")}</p>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
        </section>

        <section className="m14-section" aria-label="Новизна" data-testid="m14-novelty">
          <h4>Новизна</h4>
          <p className="m14-text">
            Максимальное сходство: {novelty.maxSimilarity} · порог: {threshold} · корпус:{" "}
            <code className="m14-code">{novelty.corpus}</code> · окно: {novelty.windowDays} дн.
          </p>
          {novelty.matchedHypothesisIds.length > 0 ? (
            <p className="m14-text">
              Совпадения в ledger: {novelty.matchedHypothesisIds.join(", ")}
            </p>
          ) : null}
          {novelty.lowNovelty ? (
            <p className="m14-warning" role="status" data-testid="m14-novelty-warning">
              Похожая гипотеза уже была в ledger: максимальное сходство {novelty.maxSimilarity} при
              пороге {threshold}
              {novelty.matchedHypothesisIds.length > 0
                ? ` · совпадения: ${novelty.matchedHypothesisIds.join(", ")}`
                : ""}
              . Это предупреждение, а не блокировка решения H1.
            </p>
          ) : null}
        </section>

        <section className="m14-section" aria-label="Различия" data-testid="m14-discriminators">
          <h4>Различия (Discriminators)</h4>
          <TechnicalDetails summary={`Различия: ${assessment.discriminators.length}`} testId="m14-discriminators-list">
            <ul className="m14-cards">
              {assessment.discriminators.map((item, index) => (
                <li key={`${index}-${item.code}`} className="m14-card">
                  <div className="m14-card__head">
                    <code className="m14-code">{item.code}</code>
                    <span className="m14-tag">атомы: {item.atomIndexes.join(", ") || "—"}</span>
                  </div>
                  <p className="m14-text">{item.statement}</p>
                </li>
              ))}
            </ul>
          </TechnicalDetails>
        </section>

        <section className="m14-section" aria-label="Атомы доказательств" data-testid="m14-atoms">
          <h4>Атомы доказательств (Evidence atoms)</h4>
          <TechnicalDetails summary={`Атомы: ${assessment.evidenceAtoms.length}`} testId="m14-atoms-list">
            <ul className="m14-cards">
              {assessment.evidenceAtoms.map((item, index) => (
                <li key={`${index}-${item.quoteIndex}-${item.value}`} className="m14-card">
                  <div className="m14-card__head">
                    <span className="m14-tag">{item.kind}</span>
                    <span className="m14-tag">цитата: {item.quoteIndex}</span>
                  </div>
                  <p className="m14-text m14-text--code">{item.value}</p>
                </li>
              ))}
            </ul>
          </TechnicalDetails>
        </section>

        <section className="m14-section" aria-label="Стартовая охота" data-testid="m14-starter-hunt">
          <h4>Стартовая охота</h4>
          {starterHunt ? (
            <TechnicalDetails summary="Краткий план" testId="m14-starter-hunt-details">
              <p className="m14-text">{starterHunt.summary}</p>
            </TechnicalDetails>
          ) : (
            <p className="m14-text">—</p>
          )}
        </section>

        <section className="m14-section" aria-label="Версии каталогов и правил" data-testid="m14-catalog-versions">
          <h4>Версии каталогов и правил</h4>
          <TechnicalDetails summary="Пины и версии" testId="m14-catalog-versions-details">
            <dl className="m14-able">
              <div className="m14-able__row">
                <dt>ATT&CK</dt>
                <dd>
                  <code className="m14-code">{assessment.attackCatalogVersion || "—"}</code>
                </dd>
              </div>
              <div className="m14-able__row">
                <dt>Телеметрия</dt>
                <dd>
                  <code className="m14-code">{assessment.telemetryCatalogVersion || "—"}</code>
                </dd>
              </div>
              <div className="m14-able__row">
                <dt>Правило оценки</dt>
                <dd>
                  <code className="m14-code">{score.ruleVersion}</code>
                </dd>
              </div>
              <div className="m14-able__row">
                <dt>Правило качества</dt>
                <dd>
                  <code className="m14-code">{quality.ruleVersion}</code>
                </dd>
              </div>
              <div className="m14-able__row">
                <dt>Ревизия профиля</dt>
                <dd>
                  <code className="m14-code">{shortId(assessment.profileRevisionId)}</code>
                </dd>
              </div>
              <div className="m14-able__row">
                <dt>Ревизия инвентаря</dt>
                <dd>
                  <code className="m14-code">{shortId(coverage.inventoryRevisionId)}</code>
                </dd>
              </div>
            </dl>
          </TechnicalDetails>
        </section>
      </div>
    </section>
  );
}
