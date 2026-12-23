import { useCallback, useEffect, useRef, useState } from "react";

import { useMe } from "../../api/hooks";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { useWorkspace } from "../../workspace";
import {
  confirmHuntRedaction,
  decideHuntSuggestion,
  fetchHuntSuggestionPreview,
  proposeHuntFields,
  uploadHuntLog,
  type HuntLogStructureOut,
  type HuntSuggestionOut,
  type HuntSuggestionPreviewOut,
} from "./api";
import { HuntLogStructureView, HuntSuggestionView } from "./HuntLogOnboardingViews";

function encodeBase64(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary);
}

function errorText(cause: unknown): string {
  return cause instanceof Error ? cause.message : "Неизвестная ошибка";
}

export function HuntLogOnboardingPanel() {
  const { identity, devEmail, customerId, roles } = useWorkspace();
  const me = useMe({ identity, devEmail });
  const context = { identity, devEmail };
  const [logSourceType, setLogSourceType] = useState("Linux Server Auth Logs");
  const [rawLog, setRawLog] = useState("");
  const [structure, setStructure] = useState<HuntLogStructureOut | null>(null);
  const [suggestion, setSuggestion] = useState<HuntSuggestionOut | null>(null);
  const [preview, setPreview] = useState<HuntSuggestionPreviewOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const previousCustomer = useRef<string | null>(null);

  useEffect(() => {
    if (!customerId) {
      return;
    }
    const previous = previousCustomer.current;
    if (previous && previous !== customerId) {
      setStructure(null);
      setSuggestion(null);
      setPreview(null);
      setNotice(null);
      setError(null);
      setRawLog("");
    }
    previousCustomer.current = customerId;
  }, [customerId]);

  const resetMessages = () => {
    setError(null);
    setNotice(null);
  };

  const upload = useCallback(async () => {
    if (!customerId || rawLog.trim() === "" || logSourceType.trim() === "") {
      return;
    }
    const raw = rawLog;
    // The raw log never lingers in the DOM after the analyst submits it.
    setRawLog("");
    resetMessages();
    setBusy(true);
    try {
      const out = await uploadHuntLog(
        customerId,
        {
          filename: `hunt-${Date.now()}.log`,
          contentType: "text/plain",
          contentBase64: encodeBase64(raw),
          logSourceType: logSourceType.trim(),
        },
        context,
      );
      setStructure(out);
      setSuggestion(null);
      setPreview(null);
      setNotice("Лог отредактирован кодом: ИИ и интерфейс видят только структуру.");
    } catch (cause) {
      setError(errorText(cause));
    } finally {
      setBusy(false);
    }
  }, [context, customerId, logSourceType, rawLog]);

  const confirm = useCallback(async () => {
    if (!customerId || !structure || !me.data?.id) {
      return;
    }
    resetMessages();
    setBusy(true);
    try {
      const out = await confirmHuntRedaction(
        customerId,
        structure.uploadId,
        {
          reviewerId: me.data.id,
          expectedSourceDigest: structure.sourceDigest,
          rationale: "Редакция проверена ревьюером в интерфейсе.",
        },
        context,
      );
      setStructure(out);
      setNotice("Редакция подтверждена: можно запросить предложение полей.");
    } catch (cause) {
      setError(errorText(cause));
    } finally {
      setBusy(false);
    }
  }, [context, customerId, me.data, structure]);

  const propose = useCallback(async () => {
    if (!customerId || !structure) {
      return;
    }
    resetMessages();
    setBusy(true);
    try {
      const created = await proposeHuntFields(customerId, structure.uploadId, context);
      setSuggestion(created);
      const nextPreview = await fetchHuntSuggestionPreview(customerId, created.id, context);
      setPreview(nextPreview);
      setNotice("Поля предложены по структуре; проверьте превью перед решением.");
    } catch (cause) {
      setError(errorText(cause));
    } finally {
      setBusy(false);
    }
  }, [context, customerId, structure]);

  const decide = useCallback(
    async (decision: "ACCEPT" | "REJECT") => {
      if (!customerId || !suggestion || !me.data?.id) {
        return;
      }
      resetMessages();
      setBusy(true);
      try {
        const out = await decideHuntSuggestion(
          customerId,
          suggestion.id,
          {
            suggestionId: suggestion.id,
            expectedRevisionId: suggestion.id,
            decision,
            reviewerId: me.data.id,
            rationale: "",
          },
          context,
        );
        setSuggestion(null);
        setPreview(null);
        setNotice(
          decision === "ACCEPT"
            ? `Решение ACCEPTED: инвентарь обновлён (ревизия ${out.inventoryRevisionId ?? "создана"}).`
            : "Решение REJECTED: предложение отклонено, инвентарь не изменён.",
        );
      } catch (cause) {
        setError(errorText(cause));
      } finally {
        setBusy(false);
      }
    },
    [context, customerId, me.data, suggestion],
  );

  const canConfirm = roles.includes("REVIEWER") && Boolean(me.data?.id);
  const canPropose = roles.includes("CUSTOMER_STEWARD");
  const canDecide = roles.includes("REVIEWER") && Boolean(me.data?.id);

  return (
    <section className="page" data-testid="hunt-log-onboarding">
      <h1>Онбординг логов QRadar</h1>
      <p className="muted">
        Ручная загрузка по типу источника: код маскирует PII и секреты до сохранения,
        ревьюер подтверждает редакцию, ИИ получает только структуру (имена полей, типы,
        «***»), а ревизию инвентаря создаёт одобрение человека.
      </p>
      {error ? <ErrorBanner error={new Error(error)} /> : null}

      {!customerId ? (
        <EmptyState
          title="Организация не выбрана"
          hint="Выберите организацию в верхней панели."
        />
      ) : (
        <>
          <section aria-label="Загрузка сырого лога QRadar">
            <h2>Сырой лог</h2>
            <div className="hunt-log-form">
              <label className="field" htmlFor="hunt-log-source">
                Тип источника лога (QRadar)
                <input
                  id="hunt-log-source"
                  data-testid="hunt-log-source"
                  type="text"
                  maxLength={120}
                  value={logSourceType}
                  onChange={(event) => setLogSourceType(event.target.value)}
                />
              </label>
              <label className="field" htmlFor="hunt-log-raw">
                Сырой лог (маскируется кодом; поле очищается после отправки)
                <textarea
                  id="hunt-log-raw"
                  data-testid="hunt-log-raw"
                  className="mono"
                  rows={8}
                  value={rawLog}
                  placeholder='eventName="User Login" srcip=… action=success'
                  onChange={(event) => setRawLog(event.target.value)}
                />
              </label>
              <div className="row">
                <button
                  type="button"
                  className="primary"
                  data-testid="hunt-log-upload"
                  disabled={
                    busy ||
                    rawLog.trim() === "" ||
                    logSourceType.trim() === ""
                  }
                  onClick={() => void upload()}
                >
                  {busy ? "Обработка…" : "Загрузить и отредактировать"}
                </button>
                {structure ? (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      setStructure(null);
                      setSuggestion(null);
                      setPreview(null);
                      resetMessages();
                    }}
                  >
                    Новый лог
                  </button>
                ) : null}
              </div>
            </div>
          </section>

          {busy && !structure ? <LoadingState label="Редакция и разбор лога…" /> : null}

          {structure ? (
            <>
              <HuntLogStructureView
                structure={structure}
                canConfirm={canConfirm}
                busy={busy}
                onConfirm={() => void confirm()}
              />
              <HuntSuggestionView
                structure={structure}
                suggestion={suggestion}
                preview={preview}
                canPropose={canPropose}
                canDecide={canDecide}
                busy={busy}
                notice={notice}
                onPropose={() => void propose()}
                onDecide={(decision) => void decide(decision)}
              />
            </>
          ) : notice ? (
            <p className="notice" data-testid="hunt-log-notice" role="status">
              {notice}
            </p>
          ) : null}
        </>
      )}
    </section>
  );
}
