import { useState } from "react";
import { Link } from "react-router";

import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import type { HuntDecisionRequest } from "../features/hunt-hypotheses/api";
import { HuntReviewDetail } from "../features/hunt-hypotheses/HuntReviewDetail";
import {
  useDecideHuntHypothesis,
  useHuntQueue,
} from "../features/hunt-hypotheses/hooks";
import { CONFIDENCE_LABELS, STATUS_PILL } from "../features/hunt-hypotheses/labels";
import { useWorkspace } from "../workspace";

export function HuntReviewQueuePage() {
  const { customerId, identity, devEmail, roles, customers } = useWorkspace();
  const context = { identity, devEmail };
  const queue = useHuntQueue(customerId, context);
  const decide = useDecideHuntHypothesis(context);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [linkedCustomerId, setLinkedCustomerId] = useState(customerId ?? "");
  const [assetName, setAssetName] = useState("");
  const [assetScope, setAssetScope] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const rows = queue.data ?? [];
  const selected = rows.find((row) => row.id === selectedId) ?? null;
  const canDecide = roles.includes("REVIEWER");

  const select = (id: string) => {
    setSelectedId(id);
    setNote("");
    setAssetName("");
    setAssetScope("");
    setLinkedCustomerId(customerId ?? "");
    setNotice(null);
    setFormError(null);
    decide.reset();
  };

  const submit = (decision: "ACCEPT" | "REJECT") => {
    if (!selected || !customerId) {
      return;
    }
    setFormError(null);
    setNotice(null);
    const hasAssetName = assetName.trim() !== "";
    const hasAssetScope = assetScope.trim() !== "";
    if (hasAssetName !== hasAssetScope) {
      setFormError("Укажите и имя актива, и его область — или оставьте оба поля пустыми.");
      return;
    }
    const body: HuntDecisionRequest = {
      expectedRevisionId: selected.revisionId,
      decision,
      note: note.trim() === "" ? null : note.trim(),
      linkedCustomerId: linkedCustomerId === "" ? null : linkedCustomerId,
      linkedAsset:
        hasAssetName && hasAssetScope
          ? { name: assetName.trim(), scope: assetScope.trim() }
          : null,
    };
    decide.mutate(
      { customerId, hypothesisId: selected.id, body },
      {
        onSuccess: (out) => {
          setNotice(
            out.decision === "ACCEPT"
              ? `Гипотеза принята. Few-shot: ${out.fewShotExample?.sector ?? "сектор"} · ${out.fewShotExample?.techniqueId ?? out.card.techniqueId}.`
              : "Гипотеза отклонена. Заметка и решение записаны в аудит.",
          );
          setSelectedId(null);
          setNote("");
          setAssetName("");
          setAssetScope("");
        },
        onError: (cause) => {
          setFormError(cause.message);
        },
      },
    );
  };

  return (
    <div className="page" data-testid="hunt-review-queue-page">
      <header className="page-head">
        <div>
          <h1>Очередь на ревью</h1>
          <p className="muted">
            Человек принимает или отклоняет карточку, добавляет заметку и привязку к
            клиенту/активу. Автор не может ревьюировать свою гипотезу; принятые карточки
            становятся few-shot для следующих генераций.
          </p>
        </div>
      </header>

      {notice ? (
        <p className="notice" data-testid="hunt-review-notice" role="status">
          {notice}
        </p>
      ) : null}
      {formError ? <ErrorBanner error={new Error(formError)} /> : null}
      {decide.error && !formError ? <ErrorBanner error={decide.error} /> : null}

      <div className="hunt-layout">
        <aside className="hunt-queue-panel" aria-label="Гипотезы на ревью">
          <div className="hunt-queue-panel__head">
            <h2>На ревью</h2>
            <small className="muted">PROPOSED / IN_REVIEW · {rows.length}</small>
          </div>
          {queue.status === "pending" ? <LoadingState label="Загрузка очереди…" /> : null}
          {queue.status === "error" ? <ErrorBanner error={queue.error} /> : null}
          {queue.status === "success" && rows.length === 0 ? (
            <div data-testid="hunt-review-empty">
              <EmptyState
                title="Очередь пуста"
                hint="Новые гипотезы появятся здесь после генерации и проверки цитат."
              />
            </div>
          ) : null}
          {rows.length > 0 ? (
            <ul className="hunt-queue-list" data-testid="hunt-review-queue">
              {rows.map((row) => (
                <li key={row.id}>
                  <button
                    type="button"
                    data-testid="hunt-review-item"
                    className={
                      row.id === selectedId
                        ? "hunt-list-item hunt-list-item--active"
                        : "hunt-list-item"
                    }
                    aria-pressed={row.id === selectedId}
                    onClick={() => select(row.id)}
                  >
                    <span className="hunt-list-item__top">
                      <span className="mono">{row.techniqueId}</span>
                      <span className={STATUS_PILL[row.status]}>
                        {row.status === "IN_REVIEW" ? "На ревью" : "На рассмотрении"}
                      </span>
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

        <section className="hunt-sheet" aria-label="Решение ревью">
          {selected ? (
            <>
              <div className="row spread">
                <small className="muted">
                  Карточка гипотезы целиком — на отдельном листе.
                </small>
                <Link
                  to={`/hunt-hypotheses/${selected.id}`}
                  className="button-link"
                  data-testid="hunt-review-open-card"
                >
                  Открыть карточку
                </Link>
              </div>
              <HuntReviewDetail
                card={selected}
                note={note}
                onNoteChange={setNote}
                linkedCustomerId={linkedCustomerId}
                customers={customers}
                onLinkedCustomerChange={setLinkedCustomerId}
                assetName={assetName}
                onAssetNameChange={setAssetName}
                assetScope={assetScope}
                onAssetScopeChange={setAssetScope}
                canDecide={canDecide}
                busy={decide.isPending}
                onDecide={submit}
              />
            </>
          ) : (
            <EmptyState
              title="Выберите гипотезу из очереди"
              hint="Слева — карточки, ожидающие решения ревьюера."
            />
          )}
        </section>
      </div>
    </div>
  );
}
