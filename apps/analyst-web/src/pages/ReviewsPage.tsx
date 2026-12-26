import { useEffect, useState } from "react";

import { decide, fetchReviewQueue, type Decision, type ReviewQueueItem } from "../api/review";
import { CopyValue } from "../components/CopyValue";
import { StatusBadge } from "../components/StatusBadge";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { reviewQueueStatus } from "../components/status";
import { useWorkspace } from "../workspace";

const DECISIONS: { key: Decision; label: string }[] = [
  { key: "APPROVE", label: "Утвердить" },
  { key: "REQUEST_CHANGES", label: "Нужны изменения" },
  { key: "REJECT", label: "Отклонить" },
];

export function ReviewsPage() {
  const { identity, devEmail } = useWorkspace();
  const [items, setItems] = useState<ReviewQueueItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setItems(null);
    setError(null);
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
    <div className="page">
      <h1>Ревью анализа</h1>
      <p className="muted">
        Независимая проверка ревизий. Автор не может утвердить свою гипотезу. Роль: {identity}.
      </p>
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
                  <span className="review-card__meta">
                    <StatusBadge spec={reviewQueueStatus()} />
                    <small className="muted">Ревизия {item.revision_no}</small>
                  </span>
                  <strong>{item.report_title ?? "Материал"}</strong>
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
                <header className="drawer__head">
                  <div>
                    <small>Ревизия {current.revision_no}</small>
                    <h2>{current.report_title ?? "Материал"}</h2>
                  </div>
                </header>
                <div className="drawer__body">
                  <h3>Формулировка</h3>
                  <p>{current.statement}</p>
                  <h3>Обоснование</h3>
                  <p>{current.rationale}</p>
                  <TechnicalDetails summary="Технические детали">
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
                  <label className="field">
                    Комментарий ревьюера
                    <textarea
                      data-testid="review-rationale"
                      value={rationale}
                      onChange={(event) => setRationale(event.target.value)}
                    />
                  </label>
                </div>
                <footer className="drawer__foot">
                  <div className="row">
                    {DECISIONS.map((entry) => (
                      <button
                        key={entry.key}
                        type="button"
                        data-testid={`review-${entry.key.toLowerCase()}`}
                        className={entry.key === "APPROVE" ? "primary" : undefined}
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
