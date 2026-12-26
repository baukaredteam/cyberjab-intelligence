import { useState } from "react";

import type { ApiError, RequestContext } from "../../api/client";
import {
  describeError,
  formatApiFailure,
  isAlreadyTriaged,
  triageFeedback,
  type DeliveryOut,
  type ErrorBody,
  type FeedbackOut,
  type FeedbackTriageRequest,
  type TriageVerdict,
} from "../../api/deliverables";
import { ErrorBanner } from "../../components/states";

const API = "/api/analyst/v1";

type ExportOut = {
  id: string;
  revision_id: string;
  content_digest: string;
  format: "md" | "json";
  created_at: string;
};

type Me = { id: string };

type Props = {
  productId: string;
  revisionId: string;
  devEmail?: string | undefined;
};

export type TriageDraft = {
  readonly verdict: TriageVerdict;
  readonly note: string;
};

const DEFAULT_TRIAGE_DRAFT: TriageDraft = { verdict: "USEFUL", note: "" };

const VERDICT_LABELS: Record<TriageVerdict, string> = {
  USEFUL: "Полезно",
  NOT_USEFUL: "Бесполезно",
  NEEDS_FOLLOWUP: "Нужно уточнить/продолжить",
};

export type TriageOutcome = {
  readonly ok: boolean;
  readonly deliveries: DeliveryOut[];
  readonly error: ApiError | null;
  readonly shouldReload: boolean;
};

function headers(devEmail?: string, json = false): Record<string, string> {
  const result: Record<string, string> = { Accept: "application/json" };
  if (json) result["Content-Type"] = "application/json";
  if (import.meta.env.DEV && devEmail) result["X-Dev-User"] = devEmail;
  return result;
}

async function failure(response: Response): Promise<string> {
  const body = (await response.json().catch(() => null)) as ErrorBody | null;
  return formatApiFailure(response.status, body, "Ошибка доставки");
}

function when(value: string): string {
  return new Date(value).toLocaleString("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

async function getJson<T>(path: string, devEmail?: string): Promise<T> {
  const response = await fetch(`${API}${path}`, { headers: headers(devEmail) });
  if (!response.ok) {
    throw new Error(await failure(response));
  }
  return (await response.json()) as T;
}

export function buildTriageBody(
  verdict: TriageVerdict,
  note: string,
): FeedbackTriageRequest {
  const trimmed = note.trim();
  return {
    verdict,
    note: trimmed === "" ? null : trimmed.slice(0, 2000),
  };
}

export function buildDeliveryRequest(
  revisionId: string,
  exportId: string,
  actorId: string,
  note: string,
): {
  revision_id: string;
  export_id: string;
  actor_id: string;
  expected_revision_id: string;
  note: string | null;
} {
  return {
    revision_id: revisionId,
    export_id: exportId,
    actor_id: actorId,
    expected_revision_id: revisionId,
    note: note.trim() === "" ? null : note,
  };
}

export function triageStatusText(feedback: FeedbackOut): string {
  const verdict = feedback.verdict ? VERDICT_LABELS[feedback.verdict] : "—";
  return `TRIAGED · ${verdict} · ${
    feedback.triaged_at ? when(feedback.triaged_at) : "—"
  } · ${feedback.triaged_by ?? "—"}`;
}

export function replaceFeedback(
  deliveries: DeliveryOut[],
  feedbackId: string,
  updated: FeedbackOut,
): DeliveryOut[] {
  return deliveries.map((delivery) =>
    delivery.feedback.id === feedbackId
      ? { ...delivery, feedback: updated }
      : delivery,
  );
}

export async function runFeedbackTriage(params: {
  deliveries: DeliveryOut[];
  feedbackId: string;
  verdict: TriageVerdict;
  note: string;
  context: RequestContext;
  triage?: (
    context: RequestContext,
    feedbackId: string,
    body: FeedbackTriageRequest,
  ) => Promise<FeedbackOut>;
  reload?: () => Promise<DeliveryOut[] | null>;
}): Promise<TriageOutcome> {
  const triage = params.triage ?? triageFeedback;
  try {
    const updated = await triage(
      params.context,
      params.feedbackId,
      buildTriageBody(params.verdict, params.note),
    );
    return {
      ok: true,
      deliveries: replaceFeedback(params.deliveries, params.feedbackId, updated),
      error: null,
      shouldReload: false,
    };
  } catch (cause) {
    const shouldReload = isAlreadyTriaged(cause);
    let deliveries = params.deliveries;
    if (shouldReload && params.reload) {
      try {
        const refreshed = await params.reload();
        if (refreshed) deliveries = refreshed;
      } catch {
        // Keep the local list when the refresh itself fails.
      }
    }
    return {
      ok: false,
      deliveries,
      error: describeError(cause, "Ошибка триажа"),
      shouldReload,
    };
  }
}

export type FeedbackTriageBlockProps = {
  readonly feedback: FeedbackOut;
  readonly draft: TriageDraft;
  readonly busy: boolean;
  readonly error?: ApiError | null;
  readonly onDraftChange: (draft: TriageDraft) => void;
  readonly onSubmit: () => void;
};

export function FeedbackTriageBlock({
  feedback,
  draft,
  busy,
  error = null,
  onDraftChange,
  onSubmit,
}: FeedbackTriageBlockProps) {
  const triaged = feedback.status === "TRIAGED";
  return (
    <div className="triage-block">
      {triaged ? (
        <small className="muted triage-status" data-testid="triage-status">
          {triageStatusText(feedback)}
        </small>
      ) : (
        <>
          <small className="muted">
            обратная связь {feedback.status}, срок {when(feedback.due_at)}
          </small>
          <form
            className="triage-form"
            data-testid="triage-form"
            onSubmit={(event) => {
              event.preventDefault();
              onSubmit();
            }}
          >
            <label className="field">
              Вердикт
              <select
                data-testid="triage-verdict"
                value={draft.verdict}
                disabled={busy}
                onChange={(event) =>
                  onDraftChange({
                    ...draft,
                    verdict: event.target.value as TriageVerdict,
                  })
                }
              >
                <option value="USEFUL">{VERDICT_LABELS.USEFUL}</option>
                <option value="NOT_USEFUL">{VERDICT_LABELS.NOT_USEFUL}</option>
                <option value="NEEDS_FOLLOWUP">{VERDICT_LABELS.NEEDS_FOLLOWUP}</option>
              </select>
            </label>
            <label className="field">
              Комментарий к триажу
              <textarea
                data-testid="triage-note"
                maxLength={2000}
                value={draft.note}
                disabled={busy}
                onChange={(event) =>
                  onDraftChange({ ...draft, note: event.target.value })
                }
              />
            </label>
            <button
              type="submit"
              className="primary"
              data-testid="triage-submit"
              disabled={busy}
            >
              {busy ? "Сохранение…" : "Зафиксировать триаж"}
            </button>
          </form>
        </>
      )}
      {error && (
        <div data-testid="triage-error">
          <ErrorBanner error={error} />
        </div>
      )}
    </div>
  );
}

export function DeliveryHistory({ productId, revisionId, devEmail }: Props) {
  const [loaded, setLoaded] = useState(false);
  const [actorId, setActorId] = useState<string | null>(null);
  const [exports, setExports] = useState<ExportOut[] | null>(null);
  const [deliveries, setDeliveries] = useState<DeliveryOut[] | null>(null);
  const [exportId, setExportId] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [triageDrafts, setTriageDrafts] = useState<Record<string, TriageDraft>>({});
  const [triageBusyId, setTriageBusyId] = useState<string | null>(null);
  const [triageErrors, setTriageErrors] = useState<Record<string, ApiError>>({});

  async function load(): Promise<DeliveryOut[] | null> {
    setBusy(true);
    setError(null);
    try {
      const [me, artifacts, history] = await Promise.all([
        getJson<Me>("/me", devEmail),
        getJson<ExportOut[]>(`/products/${productId}/exports`, devEmail),
        getJson<DeliveryOut[]>(`/products/${productId}/deliveries`, devEmail),
      ]);
      setActorId(me.id);
      setExports(artifacts);
      setDeliveries(history);
      setExportId(artifacts[0]?.id ?? "");
      setLoaded(true);
      return history;
    } catch (cause: unknown) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function record(): Promise<void> {
    if (!actorId || !exportId) return;
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(`${API}/products/${productId}/deliveries`, {
        method: "POST",
        headers: headers(devEmail, true),
        body: JSON.stringify(
          buildDeliveryRequest(revisionId, exportId, actorId, note),
        ),
      });
      if (!response.ok) {
        setError(await failure(response));
        return;
      }
      setNote("");
      setDeliveries(
        await getJson<DeliveryOut[]>(
          `/products/${productId}/deliveries`,
          devEmail,
        ),
      );
    } catch (cause: unknown) {
      setError(cause instanceof Error ? cause.message : "Ошибка доставки");
    } finally {
      setBusy(false);
    }
  }

  async function submitTriage(feedbackId: string): Promise<void> {
    if (!deliveries || triageBusyId) return;
    const draft = triageDrafts[feedbackId] ?? DEFAULT_TRIAGE_DRAFT;
    setTriageBusyId(feedbackId);
    setTriageErrors((prev) => {
      if (!(feedbackId in prev)) return prev;
      const next = { ...prev };
      delete next[feedbackId];
      return next;
    });
    try {
      const outcome = await runFeedbackTriage({
        deliveries,
        feedbackId,
        verdict: draft.verdict,
        note: draft.note,
        context: devEmail ? { devEmail } : {},
        reload: load,
      });
      setDeliveries(outcome.deliveries);
      if (!outcome.ok && outcome.error) {
        const triageError = outcome.error;
        setTriageErrors((prev) => ({ ...prev, [feedbackId]: triageError }));
      } else if (outcome.ok) {
        setTriageDrafts((prev) => {
          if (!(feedbackId in prev)) return prev;
          const next = { ...prev };
          delete next[feedbackId];
          return next;
        });
      }
    } finally {
      setTriageBusyId(null);
    }
  }

  return (
    <section className="delivery-history" data-testid="delivery-history">
      <h3>История доставки</h3>
      <p className="muted">
        Доставка фиксируется человеком. Рассылка не выполняется: задача обратной
        связи открывается в статусе DRAFT и закрывается триажем.
      </p>
      {!loaded && (
        <button
          type="button"
          data-testid="delivery-load"
          disabled={busy}
          onClick={() => {
            void load();
          }}
        >
          {busy ? "Загрузка…" : "Показать историю"}
        </button>
      )}
      {loaded && exports && exports.length === 0 && (
        <p className="muted" data-testid="delivery-no-export">
          Сначала создай экспорт этой ревизии.
        </p>
      )}
      {loaded && (
        <>
          <label htmlFor={`delivery-export-${productId}`}>Экспорт</label>
          <select
            id={`delivery-export-${productId}`}
            data-testid="delivery-export"
            value={exportId}
            disabled={!exports || exports.length === 0}
            onChange={(event) => setExportId(event.target.value)}
          >
            {exports?.map((artifact) => (
              <option key={artifact.id} value={artifact.id}>
                {artifact.format} · {artifact.content_digest.slice(0, 12)}…
              </option>
            ))}
          </select>
          <label htmlFor={`delivery-note-${productId}`}>Заметка</label>
          <textarea
            id={`delivery-note-${productId}`}
            data-testid="delivery-note"
            maxLength={2000}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
          <button
            type="button"
            data-testid="delivery-record"
            disabled={busy || !exportId}
            onClick={() => {
              void record();
            }}
          >
            Зафиксировать доставку
          </button>
        </>
      )}
      {error && (
        <small className="muted" data-testid="delivery-error" role="alert">
          {error}
        </small>
      )}
      {loaded && deliveries && deliveries.length === 0 && (
        <p className="muted" data-testid="delivery-empty">
          Доставок пока нет.
        </p>
      )}
      {loaded && deliveries && deliveries.length > 0 && (
        <ul className="delivery-list" data-testid="delivery-list">
          {deliveries.map((delivery) => (
            <li key={delivery.id} data-testid="delivery-row">
              <small>
                {when(delivery.occurred_at)} · {delivery.channel_code}
              </small>
              {delivery.note && <span> · {delivery.note}</span>}
              <FeedbackTriageBlock
                feedback={delivery.feedback}
                draft={triageDrafts[delivery.feedback.id] ?? DEFAULT_TRIAGE_DRAFT}
                busy={triageBusyId !== null}
                error={triageErrors[delivery.feedback.id] ?? null}
                onDraftChange={(draft) =>
                  setTriageDrafts((prev) => ({
                    ...prev,
                    [delivery.feedback.id]: draft,
                  }))
                }
                onSubmit={() => {
                  void submitTriage(delivery.feedback.id);
                }}
              />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
