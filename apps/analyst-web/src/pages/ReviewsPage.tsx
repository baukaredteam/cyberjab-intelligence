import { useEffect, useState } from "react";

import { decide, fetchReviewQueue, type Decision, type ReviewQueueItem } from "../api/review";
import { CopyValue } from "../components/CopyValue";
import { StatusBadge } from "../components/StatusBadge";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { reviewQueueStatus } from "../components/status";
import { useWorkspace } from "../workspace";

const DECISIONS: { key: Decision; label: string; className: string }[] = [
  { key: "APPROVE", label: "Утвердить", className: "primary" },
  { key: "REQUEST_CHANGES", label: "Нужны изменения", className: "ghost" },
  { key: "REJECT", label: "Отклонить", className: "ghost review__danger" },
];

export function ReviewsPage() {
  const { devEmail } = useWorkspace();
  const [items, setItems] = useState<ReviewQueueItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setItems(null);
    setError(null);
    setSelected(null);
    setRationale("");
    fetchReviewQueue({ devEmail })
      .then((rows) => {
        if (!cancelled) setItems(rows);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Ошибка");
      });
    return () => {
      cancelled = true;
    };
  }, [devEmail]);

  const current = items?.find((item) => item.revision_id === selected) ?? null;

  const submit = async (decision: Decision) => {
    if (!current) return;
    setBusy(true);
    setError(null);
    try {
      await decide({ devEmail }, current.analysis_id, current.revision_id, decision, rationale);
      setItems((rows) => rows?.filter((row) => row.revision_id !== current.revision_id) ?? null);
      setSelected(null);
      setRationale("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page" data-testid="reviews-page">
      <header className="page-head">
        <div>
          <h1>Ревью анализа</h1>
          <p className="muted">
            Независимая проверка ревизий. Автор не может утвердить свою гипотезу.
          </p>
        </div>
      </header>
      {error && <ErrorBanner error={new Error(error)} />}
      {!items && !error && <LoadingState />}
      {items && items.length === 0 && (
        <EmptyState
          title="Очередь пуста"
          hint="Переданные на ревью ревизии появятся здесь."
          chips={["ревизия", "решение ревьюера"]}
        />
      )}
      {items && items.length > 0 && (
        <div className="workspace workspace--with-drawer">
          <section className="library" aria-label="Очередь ревью">
            <div className="intel-list" data-testid="review-queue">
              {items.map((item) => (
                <button
                  key={item.revision_id}
                  type="button"
                  data-testid="review-queue-item"
                  className={`intel-card${selected === item.revision_id ? " intel-card--selected" : ""}`}
                  onClick={() => setSelected(item.revision_id)}
                >
                  <span className="review-card__meta muted">
                    <span>Ревизия {item.revision_no}</span>
                    <span aria-hidden="true">·</span>
                    <StatusBadge spec={reviewQueueStatus()} showCode={false} />
                  </span>
                  <span className="review-queue-title">{item.report_title ?? "Материал"}</span>
                  <span className="intel-card__summary">{item.statement}</span>
                </button>
              ))}
            </div>
          </section>
          <aside className="drawer" aria-label="Решение ревью" data-testid="review-drawer">
            {!current && (
              <EmptyState
                title="Выберите ревизию"
                hint="Слева — ревизии, ожидающие решения."
                chips={["выберите ревизию"]}
              />
            )}
            {current && (
              <>
                <header className="review-sheet__head">
                  <h2>{current.report_title ?? "Материал"}</h2>
                  <p className="review-sheet__meta">
                    <span>Ревизия {current.revision_no}</span>
                    <span aria-hidden="true">·</span>
                    <StatusBadge spec={reviewQueueStatus()} showCode={false} />
                  </p>
                </header>
                <div className="drawer__body">
                  <h3>Формулировка</h3>
                  <p>{current.statement}</p>
                  <TechnicalDetails
                    summary="Комментарий и привязка"
                    testId="review-comment-details"
                  >
                    <h3>Обоснование</h3>
                    <p className="muted">{current.rationale}</p>
                    <label className="field">
                      Комментарий ревьюера
                      <textarea
                        data-testid="review-rationale"
                        value={rationale}
                        onChange={(event) => setRationale(event.target.value)}
                      />
                    </label>
                  </TechnicalDetails>
                  <TechnicalDetails summary="Подробности" testId="review-technical-details">
                    <CopyValue
                      value={current.content_digest}
                      label="digest ревизии"
                      display={`digest: ${current.content_digest.slice(0, 12)}…`}
                    />
                    <CopyValue
                      value={current.revision_id}
                      label="ID ревизии"
                      display={`ревизия ${current.revision_id.slice(0, 8)}…`}
                    />
                  </TechnicalDetails>
                </div>
                <footer className="drawer__foot">
                  <div className="row review-sheet__actions">
                    {DECISIONS.map((entry) => (
                      <button
                        key={entry.key}
                        type="button"
                        data-testid={`review-${entry.key.toLowerCase()}`}
                        className={entry.className}
                        disabled={busy || rationale.trim().length === 0}
                        onClick={() => submit(entry.key)}
                      >
                        {entry.label}
                      </button>
                    ))}
                  </div>
                </footer>
              </>
            )}
          </aside>
        </div>
      )}
    </div>
  );
}
