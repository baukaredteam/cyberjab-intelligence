import { useCallback, useEffect, useState } from "react";

import { postJson, request } from "../../api/client";
import type { components } from "../../api/generated";
import { useMe } from "../../api/hooks";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { CopilotEntryButton } from "../copilot/CopilotEntryButton";
import { useWorkspace } from "../../workspace";

const BASE = "/api/analyst/v1";

type Thread = components["schemas"]["ThreadOut"];
type Message = components["schemas"]["MessageOut"];
type Upload = components["schemas"]["UploadedFileOut"];
type Suggestion = components["schemas"]["FieldSuggestionOut"];
type Preview = components["schemas"]["SuggestionPreviewOut"];
type DecisionOut = components["schemas"]["OnboardingDecisionOut"];
type FieldSuggestion = components["schemas"]["SuggestedField"];
type PreviewEntry = components["schemas"]["PreviewEntry"];

export type FieldSuggestionView = {
  readonly id: string;
  readonly sourceCategory: string;
  readonly product: string;
  readonly rationale: string | null;
  readonly status: string | null;
  readonly fields: readonly FieldSuggestion[];
};

export type FieldOnboardingViewProps = {
  readonly suggestion: FieldSuggestionView | null;
  readonly preview: readonly PreviewEntry[];
  readonly canDecide: boolean;
  readonly busy: boolean;
  readonly notice: string | null;
  readonly inputName: string;
  readonly inputExample: string;
  readonly onInputName: (value: string) => void;
  readonly onInputExample: (value: string) => void;
  readonly canAnalyze: boolean;
  readonly onAnalyze: () => void;
  readonly onDecide: (decision: "ACCEPT" | "REJECT") => void;
};

function fieldExamples(field: FieldSuggestion): string {
  const examples = field.examples ?? [];
  return examples.length > 0 ? examples.join(", ") : "—";
}

/**
 * The model only proposes a field set. Approval creates the inventory revision
 * and the ADEF declaration; the assistant never writes them itself.
 */
export function FieldOnboardingView({
  suggestion,
  preview,
  canDecide,
  busy,
  notice,
  inputName,
  inputExample,
  onInputName,
  onInputExample,
  canAnalyze,
  onAnalyze,
  onDecide,
}: FieldOnboardingViewProps) {
  return (
    <>
      <p className="muted">
        Загрузка ограничена по размеру; секреты маскируются до хранения. ИИ
        предлагает поля, а ревизию инвентаря и декларацию среды создаёт только
        одобрение человека.
      </p>
      {notice && (
        <p className="muted" data-testid="onboarding-notice">
          {notice}
        </p>
      )}
      <section aria-label="Загрузка сырого лога">
        <h2>Сырой лог</h2>
        <div className="row">
          <label className="field">
            Имя поля
            <input
              value={inputName}
              aria-label="Имя поля"
              onChange={(event) => onInputName(event.target.value)}
            />
          </label>
          <label className="field">
            Пример значения
            <input
              value={inputExample}
              aria-label="Пример значения"
              onChange={(event) => onInputExample(event.target.value)}
            />
          </label>
        </div>
        <button
          type="button"
          className="primary"
          data-testid="onboarding-analyze"
          disabled={!canAnalyze || busy}
          onClick={onAnalyze}
        >
          Предложить поля
        </button>
      </section>
      <section aria-label="Предложенные поля">
        <h2>Предложение полей</h2>
        {!suggestion ? (
          <EmptyState
            title="Предложения ещё нет"
            hint="Загрузите пример лога и запустите анализ."
            chips={["пример лога", "анализ"]}
          />
        ) : (
          <div className="panel" data-testid="onboarding-suggestion">
            <div className="row spread">
              <div>
                <strong>{suggestion.sourceCategory}</strong>
                <small className="muted"> · {suggestion.product}</small>
              </div>
              <span
                className={
                  suggestion.status === "ACCEPTED" ? "pill pill--match" : "pill pill--unknown"
                }
              >
                {suggestion.status ?? "PROPOSED"}
              </span>
            </div>
            {suggestion.rationale && <p className="muted">{suggestion.rationale}</p>}
            <table className="pir-table">
              <thead>
                <tr>
                  <th scope="col">Поле</th>
                  <th scope="col">Тип</th>
                  <th scope="col">Примеры</th>
                  <th scope="col">PII</th>
                </tr>
              </thead>
              <tbody>
                {suggestion.fields.map((field) => (
                  <tr key={field.name} data-testid="onboarding-field">
                    <td className="mono">{field.name}</td>
                    <td className="mono">{field.type}</td>
                    <td className="mono">{fieldExamples(field)}</td>
                    <td>{field.pii ? "да" : "нет"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {preview.length > 0 && (
              <section aria-label="Превью ревизии">
                <h3>Превью ревизии</h3>
                <ul className="muted" data-testid="onboarding-preview">
                  {preview.map((entry) => (
                    <li key={`${entry.op}:${entry.field}`}>
                      {entry.op} · <span className="mono">{entry.field}</span>
                      {entry.before ? ` (${entry.before} → ${entry.after ?? "—"})` : ""}
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {canDecide && (
              <div className="row">
                <button
                  type="button"
                  className="primary"
                  data-testid="onboarding-accept"
                  disabled={busy}
                  onClick={() => onDecide("ACCEPT")}
                >
                  ACCEPT
                </button>
                <button
                  type="button"
                  data-testid="onboarding-reject"
                  disabled={busy}
                  onClick={() => onDecide("REJECT")}
                >
                  REJECT
                </button>
              </div>
            )}
          </div>
        )}
      </section>
    </>
  );
}

function encodeBase64(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary);
}

export function FieldOnboardingHeader({ threadId }: { readonly threadId?: string | null }) {
  return (
    <header className="page-head onboarding-thread" data-testid="onboarding-thread">
      <h1>Онбординг логов</h1>
      {threadId ? (
        <CopilotEntryButton
          context={{ kind: "FIELD_ONBOARDING", onboardingThreadId: threadId }}
          title="Онбординг логов"
        />
      ) : null}
    </header>
  );
}

export function FieldOnboardingPanel() {
  const { identity, devEmail, customerId, roles } = useWorkspace();
  const me = useMe({ identity, devEmail });
  const [thread, setThread] = useState<Thread | null>(null);
  const [suggestion, setSuggestion] = useState<Suggestion | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [inputName, setInputName] = useState("srcip");
  const [inputExample, setInputExample] = useState("192.0.2.10");
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!customerId) {
      setThread(null);
      return;
    }
    let cancelled = false;
    setError(null);
    request<Thread[]>(`${BASE}/customers/${customerId}/onboarding/threads`, { devEmail })
      .then((threads) => {
        if (!cancelled) setThread(threads[0] ?? null);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Ошибка");
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail, reloadKey]);

  const ensureThread = useCallback(async (): Promise<Thread | null> => {
    if (!customerId) return null;
    if (thread) return thread;
    const created = await postJson<Thread>(
      `${BASE}/customers/${customerId}/onboarding/threads`,
      { devEmail },
      { title: "Онбординг логов" },
    );
    setThread(created);
    return created;
  }, [customerId, devEmail, thread]);

  const analyze = useCallback(async () => {
    if (!customerId || inputName.trim() === "") return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const target = await ensureThread();
      if (!target) return;
      const message = await postJson<Message>(
        `${BASE}/customers/${customerId}/onboarding/threads/${target.id}/messages`,
        { devEmail },
        { threadId: target.id, role: "user", content: `Поле ${inputName}` },
      );
      const content = `${inputName}=${inputExample}\n`;
      const upload = await postJson<Upload>(
        `${BASE}/customers/${customerId}/onboarding/threads/${target.id}/messages/${message.id}/uploads`,
        { devEmail },
        {
          filename: "synthetic-sample.log",
          contentType: "text/plain",
          contentBase64: encodeBase64(content),
        },
      );
      const created = await postJson<Suggestion>(
        `${BASE}/customers/${customerId}/onboarding/threads/${target.id}/uploads/${upload.id}/suggestions`,
        { devEmail },
        { sourceCategory: "firewall", product: null, maskIps: false, maskUsernames: false },
      );
      setSuggestion(created);
      const nextPreview = await request<Preview>(
        `${BASE}/customers/${customerId}/onboarding/suggestions/${created.id}/preview`,
        { devEmail },
      );
      setPreview(nextPreview);
      setNotice("Предложение полей готово к решению человека.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  }, [customerId, devEmail, ensureThread, inputExample, inputName]);

  const decide = useCallback(
    async (decision: "ACCEPT" | "REJECT") => {
      if (!customerId || !suggestion) return;
      setBusy(true);
      setError(null);
      setNotice(null);
      try {
        const body = {
          suggestionId: suggestion.id,
          expectedRevisionId: suggestion.id,
          decision,
          reviewerId: me.data?.id ?? null,
          rationale: "",
        };
        await postJson<DecisionOut>(
          `${BASE}/customers/${customerId}/onboarding/suggestions/${suggestion.id}/decisions`,
          { devEmail },
          body,
        );
        setNotice(
          decision === "ACCEPT"
            ? "Принято: созданы ревизия инвентаря и декларация среды."
            : "Предложение отклонено человеком.",
        );
        setSuggestion(null);
        setPreview(null);
        setReloadKey((value) => value + 1);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Ошибка");
      } finally {
        setBusy(false);
      }
    },
    [customerId, devEmail, me.data, suggestion],
  );

  return (
    <div className="page" data-testid="field-onboarding-panel">
      <FieldOnboardingHeader threadId={thread?.id ?? null} />
      {error && <ErrorBanner error={new Error(error)} />}
      {!customerId && (
        <EmptyState
          title="Организация не выбрана"
          hint="Выберите организацию в верхней панели."
          chips={["выберите организацию"]}
        />
      )}
      {customerId && !thread && !error && <LoadingState label="Загрузка тредов…" />}
      {customerId && (
        <FieldOnboardingView
          suggestion={
            suggestion
              ? {
                  id: suggestion.id,
                  sourceCategory: suggestion.sourceCategory,
                  product: suggestion.product,
                  rationale: suggestion.rationale ?? null,
                  status: suggestion.status ?? null,
                  fields: suggestion.fields,
                }
              : null
          }
          preview={preview?.entries ?? []}
          canDecide={roles.includes("REVIEWER")}
          busy={busy}
          notice={notice}
          inputName={inputName}
          inputExample={inputExample}
          onInputName={setInputName}
          onInputExample={setInputExample}
          canAnalyze={inputName.trim() !== ""}
          onAnalyze={() => void analyze()}
          onDecide={(decision) => void decide(decision)}
        />
      )}
    </div>
  );
}
