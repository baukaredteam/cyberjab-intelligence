import { useCallback, useEffect, useState } from "react";

import { ErrorBanner } from "../../components/states";
import {
  analystKeyStatus,
  writeAnalystKey,
  type AnalystKeyStatus,
} from "./agents-api";

type Props = {
  readonly customerId: string;
  readonly devEmail: string;
  readonly onSaved?: (status: AnalystKeyStatus) => void;
};

/**
 * The secure key card: a mask-only input posts once to the narrow endpoint.
 * The raw value is cleared from state before the request resolves and is never
 * rendered, logged or kept after the write.
 */
export function AnalystKeyCard({ customerId, devEmail, onSaved }: Props) {
  const [status, setStatus] = useState<AnalystKeyStatus | null>(null);
  const [value, setValue] = useState("");
  const [mask, setMask] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    analystKeyStatus({ devEmail }, customerId)
      .then((next) => {
        if (!cancelled) {
          setStatus(next);
          setMask(next.keyMask ?? null);
        }
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause);
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail]);

  const submit = useCallback(async () => {
    if (!customerId || value.length < 8) return;
    const raw = value;
    setValue("");
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const out = await writeAnalystKey({ devEmail }, customerId, raw);
      setMask(out.keyMask);
      const next = await analystKeyStatus({ devEmail }, customerId);
      setStatus(next);
      onSaved?.(next);
      setNotice("Ключ сохранён. Значение не отображается.");
    } catch (cause) {
      setError(cause);
    } finally {
      setBusy(false);
    }
  }, [customerId, devEmail, onSaved, value]);

  return (
    <section
      className="panel"
      aria-label="Ключ аналитика"
      data-testid="analyst-key-card"
    >
      <h2>Ключ аналитика</h2>
      <p className="muted">
        Ключ пишется в защищённое хранилище и возвращается только ссылкой и
        маской. Сырое значение никогда не показывается.
      </p>
      <p className="muted" data-testid="analyst-key-status">
        {status?.apiKeyRefPresent ? "Ключ настроен" : "Ключ не настроен"}
        {mask ? ` · маска ${mask}` : ""}
      </p>
      <label className="field">
        Новый ключ (ввод скрыт)
        <input
          type="password"
          autoComplete="off"
          spellCheck={false}
          aria-label="Новый ключ аналитика"
          data-testid="analyst-key-input"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </label>
      <div className="row">
        <button
          type="button"
          className="primary"
          data-testid="analyst-key-save"
          disabled={busy || value.length < 8}
          onClick={() => void submit()}
        >
          Сохранить ключ
        </button>
      </div>
      {notice && (
        <p className="muted" data-testid="analyst-key-notice">
          {notice}
        </p>
      )}
      {error != null && <ErrorBanner error={error} />}
    </section>
  );
}
