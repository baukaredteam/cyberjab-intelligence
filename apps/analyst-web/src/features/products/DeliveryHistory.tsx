import { useState } from "react";

const API = "/api/analyst/v1";

type ExportOut = {
  id: string;
  revision_id: string;
  content_digest: string;
  format: "md" | "json";
  created_at: string;
};

type FeedbackOut = {
  id: string;
  delivery_id: string;
  status: "DRAFT";
  due_at: string;
  occurred_at: string;
};

type DeliveryOut = {
  id: string;
  export_id: string;
  actor_id: string;
  channel_code: "HUMAN_RECORDED";
  occurred_at: string;
  note: string | null;
  feedback: FeedbackOut;
};

type Me = { id: string };

type Props = {
  productId: string;
  revisionId: string;
  devEmail?: string;
};

function headers(devEmail?: string, json = false): Record<string, string> {
  const result: Record<string, string> = { Accept: "application/json" };
  if (json) result["Content-Type"] = "application/json";
  if (import.meta.env.DEV && devEmail) result["X-Dev-User"] = devEmail;
  return result;
}

async function failure(response: Response): Promise<string> {
  const body = (await response.json().catch(() => null)) as
    | { code?: string; message?: string }
    | null;
  return body?.message ?? body?.code ?? `Ошибка ${response.status}`;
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

export function DeliveryHistory({ productId, revisionId, devEmail }: Props) {
  const [loaded, setLoaded] = useState(false);
  const [actorId, setActorId] = useState<string | null>(null);
  const [exports, setExports] = useState<ExportOut[] | null>(null);
  const [deliveries, setDeliveries] = useState<DeliveryOut[] | null>(null);
  const [exportId, setExportId] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function load(): Promise<void> {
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
    } catch (cause: unknown) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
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
        body: JSON.stringify({
          revision_id: revisionId,
          export_id: exportId,
          actor_id: actorId,
          expected_revision_id: revisionId,
          note: note.trim() === "" ? null : note,
        }),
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

  return (
    <section className="delivery-history" data-testid="delivery-history">
      <h3>История доставки</h3>
      <p className="muted">
        Доставка фиксируется человеком. Рассылка не выполняется: задача обратной
        связи открывается в статусе DRAFT.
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
              <small className="muted">
                {" "}
                · обратная связь {delivery.feedback.status}, срок{" "}
                {when(delivery.feedback.due_at)}
              </small>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
