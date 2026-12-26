import { Link, useNavigate, useParams } from "react-router";

import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { huntStatus } from "../components/status";
import { CopilotEntryButton } from "../features/copilot/CopilotEntryButton";
import { copilotTitle } from "../features/copilot/api";
import { HuntHypothesisCardView } from "../features/hunt-hypotheses/HuntHypothesisCardView";
import { useHuntHypothesis, useHuntQueue } from "../features/hunt-hypotheses/hooks";
import { CONFIDENCE_LABELS, shortId } from "../features/hunt-hypotheses/labels";
import { useWorkspace } from "../workspace";

export function HuntHypothesisPage() {
  const { customerId, identity, devEmail, customers } = useWorkspace();
  const params = useParams<{ hypothesisId?: string }>();
  const navigate = useNavigate();
  const context = { identity, devEmail };
  const queue = useHuntQueue(customerId, context);
  const rows = queue.data ?? [];
  const selectedId = params.hypothesisId ?? rows[0]?.id ?? null;
  const detail = useHuntHypothesis(customerId, selectedId, context);
  const customerNames = new Map(customers.map((customer) => [customer.id, customer.name]));
  const queuedCard = rows.find((row) => row.id === selectedId) ?? null;
  const card = detail.data ?? queuedCard;

  return (
    <div className="page" data-testid="hunt-hypothesis-page">
      <header className="page-head">
        <div>
          <h1>Карточка гипотезы</h1>
          <p className="muted">
            Проверяемая хант-гипотеза из репорта: цитаты сверены кодом, поля AQL — по
            инвентарю клиента. Черновик запроса в QRadar не выполняется.
          </p>
        </div>
      </header>

      <div className="hunt-layout">
        <aside className="hunt-queue-panel" aria-label="Очередь гипотез">
          <div className="hunt-queue-panel__head">
            <h2>Очередь гипотез</h2>
            <small className="muted">
              Только PROPOSED / IN_REVIEW · {rows.length}
            </small>
          </div>
          {queue.status === "pending" ? <LoadingState label="Загрузка очереди…" /> : null}
          {queue.status === "error" ? <ErrorBanner error={queue.error} /> : null}
          {queue.status === "success" && rows.length === 0 ? (
            <EmptyState
              title="Очередь гипотез пуста"
              hint="Когда ИИ предложит гипотезу по релевантному отчёту, она появится здесь."
            />
          ) : null}
          {rows.length > 0 ? (
            <ul className="hunt-queue-list" data-testid="hunt-hypothesis-list">
              {rows.map((row) => (
                <li key={row.id}>
                  <button
                    type="button"
                    data-testid="hunt-hypothesis-item"
                    className={
                      row.id === selectedId
                        ? "hunt-list-item hunt-list-item--active"
                        : "hunt-list-item"
                    }
                    aria-pressed={row.id === selectedId}
                    onClick={() => navigate(`/hunt-hypotheses/${row.id}`)}
                  >
                    <span className="hunt-list-item__top">
                      <span className="mono">{row.techniqueId}</span>
                      <StatusBadge spec={huntStatus(row.status)} />
                    </span>
                    <strong>{row.statement}</strong>
                    <small className="muted">
                      {row.logSourceType} · уверенность{" "}
                      {CONFIDENCE_LABELS[row.admiralty.confidence]}
                    </small>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </aside>

        <section
          className="hunt-sheet"
          data-testid="hunt-hypothesis-sheet"
          aria-label="Карточка гипотезы"
        >
          {!selectedId && queue.status === "success" ? (
            <EmptyState
              title="Выберите гипотезу"
              hint="Слева — гипотезы, ожидающие решения ревьюера."
            />
          ) : null}
          {selectedId && detail.status === "pending" && !queuedCard ? (
            <LoadingState label="Загрузка карточки…" />
          ) : null}
          {selectedId && detail.status === "error" ? (
            <ErrorBanner error={detail.error} />
          ) : null}
          {card ? (
            <>
              <HuntHypothesisCardView card={card} customerNames={customerNames} />
              {card.status === "PROPOSED" || card.status === "IN_REVIEW" ? (
                <div className="row hunt-sheet__actions">
                  <Link
                    to="/hunt-reviews"
                    className="button-link"
                    data-testid="hunt-card-open-review"
                  >
                    Перейти в очередь ревью
                  </Link>
                  <CopilotEntryButton
                    context={{ kind: "HUNT_HYPOTHESIS", huntHypothesisId: card.id }}
                    title={copilotTitle(`Гипотеза: ${card.statement.slice(0, 60)}`)}
                  />
                  <small className="muted">
                    id {shortId(card.id)} · решение принимает REVIEWER
                  </small>
                </div>
              ) : null}
            </>
          ) : null}
        </section>
      </div>
    </div>
  );
}
