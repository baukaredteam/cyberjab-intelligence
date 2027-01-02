import { useCallback, useState } from "react";

import { StatusBadge } from "../../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { Timeline, type TimelineEvent } from "../../components/uistacks/timeline";
import { shortId } from "../harness/mappers";
import type { BudgetLimits, CandidateRunIn, ExecutionEvent } from "./contracts";
import {
  useCreateRun,
  useProfiles,
  useRunDetail,
  useRunStream,
  type MultiagentQueryContext,
} from "./hooks";
import { EXECUTION_EVENT_TYPE_LABELS, label, multiagentRunStatus } from "./labels";

const DEFAULT_BUDGET: BudgetLimits = {
  maxTokens: 2000,
  maxCost: 1,
  maxToolCalls: 60,
  maxDurationSeconds: 600,
};

export function RunStream({ events }: { readonly events: readonly ExecutionEvent[] }) {
  if (events.length === 0) {
    return (
      <EmptyState
        title="Поток пуст"
        hint="События появятся, когда запуск начнёт выполняться."
      />
    );
  }
  const items: TimelineEvent[] = events.map((event) => ({
    id: event.id,
    title: `${label(EXECUTION_EVENT_TYPE_LABELS, event.eventType)} · ${event.status}`,
    time: event.createdAt.slice(0, 16).replace("T", " "),
    dateTime: event.createdAt,
    body:
      event.reasonCode || event.digest ? (
        <span className="multiagent-wrap">
          {event.reasonCode ? `Код: ${event.reasonCode}` : ""}
          {event.reasonCode && event.digest ? " · " : ""}
          {event.digest ? `Дайджест: ${shortId(event.digest)}` : ""}
        </span>
      ) : undefined,
  }));
  return (
    <div data-testid="multiagent-run-stream">
      <Timeline events={items} aria-label="Поток выполнения" />
    </div>
  );
}

export function RunsTab({
  customerId,
  context,
  runIds,
  selectedRunId,
  onSelectRun,
  onRunCreated,
}: {
  readonly customerId: string | null;
  readonly context: MultiagentQueryContext;
  readonly runIds: readonly string[];
  readonly selectedRunId: string | null;
  readonly onSelectRun: (runId: string) => void;
  readonly onRunCreated: (runId: string) => void;
}) {
  const profilesQuery = useProfiles(customerId, context);
  const createRun = useCreateRun(context);
  const detailQuery = useRunDetail(customerId, selectedRunId, context);
  const streamQuery = useRunStream(customerId, selectedRunId, context);
  const [reportRevisionId, setReportRevisionId] = useState("");
  const [inventoryRevisionId, setInventoryRevisionId] = useState("");
  const [pirRevisionId, setPirRevisionId] = useState("");
  const [profileIds, setProfileIds] = useState<string[]>([]);
  const [budget, setBudget] = useState<BudgetLimits>(DEFAULT_BUDGET);
  const [lookup, setLookup] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const profiles = profilesQuery.data ?? [];

  const toggleProfile = (profileId: string) => {
    setProfileIds((previous) =>
      previous.includes(profileId)
        ? previous.filter((value) => value !== profileId)
        : [...previous, profileId],
    );
  };

  const submit = useCallback(() => {
    if (!customerId) {
      return;
    }
    setNotice(null);
    const body: CandidateRunIn = {
      reportRevisionId,
      inventoryRevisionId,
      pirRevisionId,
      profileIds,
      budgetLimits: budget,
    };
    createRun.mutate(
      { customerId, body },
      {
        onSuccess: (out) => {
          onRunCreated(out.id);
          onSelectRun(out.id);
          setNotice(`Запуск создан: ${shortId(out.id)} (${out.status}).`);
        },
      },
    );
  }, [
    budget,
    createRun,
    customerId,
    inventoryRevisionId,
    onRunCreated,
    onSelectRun,
    pirRevisionId,
    profileIds,
    reportRevisionId,
  ]);

  if (!customerId) {
    return (
      <EmptyState
        title="Организация не выбрана"
        hint="Выберите организацию в верхней панели."
        chips={["выберите организацию"]}
      />
    );
  }

  const ready =
    reportRevisionId.trim() !== "" &&
    inventoryRevisionId.trim() !== "" &&
    pirRevisionId.trim() !== "" &&
    profileIds.length > 0;

  return (
    <div className="multiagent-tab-panel" data-testid="multiagent-runs-panel">
      <section className="panel" aria-label="Новый запуск">
        <h2>Новый запуск</h2>
        <label className="field">
          ID ревизии отчёта
          <input
            value={reportRevisionId}
            aria-label="ID ревизии отчёта"
            data-testid="multiagent-run-report"
            onChange={(event) => setReportRevisionId(event.target.value)}
          />
        </label>
        <label className="field">
          ID ревизии инвентаря
          <input
            value={inventoryRevisionId}
            aria-label="ID ревизии инвентаря"
            data-testid="multiagent-run-inventory"
            onChange={(event) => setInventoryRevisionId(event.target.value)}
          />
        </label>
        <label className="field">
          ID ревизии PIR
          <input
            value={pirRevisionId}
            aria-label="ID ревизии PIR"
            data-testid="multiagent-run-pir"
            onChange={(event) => setPirRevisionId(event.target.value)}
          />
        </label>
        <fieldset className="multiagent-profiles" data-testid="multiagent-run-profiles">
          <legend>Профили (1–4)</legend>
          {profiles.length === 0 ? (
            <p className="muted">Сначала предложите хотя бы один профиль на вкладке «Агенты».</p>
          ) : null}
          {profiles.map((profile) => (
            <label key={profile.id} className="multiagent-check">
              <input
                type="checkbox"
                checked={profileIds.includes(profile.id)}
                onChange={() => toggleProfile(profile.id)}
                data-testid={`multiagent-run-profile-${profile.id}`}
              />
              {profile.name}
            </label>
          ))}
        </fieldset>
        <div className="multiagent-budget" data-testid="multiagent-run-budget">
          <label className="field">
            Макс. токенов
            <input
              type="number"
              min={1}
              value={budget.maxTokens}
              aria-label="Макс. токенов"
              data-testid="multiagent-run-maxtokens"
              onChange={(event) =>
                setBudget({ ...budget, maxTokens: Number(event.target.value) || 1 })
              }
            />
          </label>
          <label className="field">
            Макс. стоимость
            <input
              type="number"
              min={0}
              step="0.1"
              value={budget.maxCost}
              aria-label="Макс. стоимость"
              data-testid="multiagent-run-maxcost"
              onChange={(event) =>
                setBudget({ ...budget, maxCost: Number(event.target.value) || 0 })
              }
            />
          </label>
          <label className="field">
            Макс. вызовов инструментов
            <input
              type="number"
              min={1}
              value={budget.maxToolCalls}
              aria-label="Макс. вызовов инструментов"
              data-testid="multiagent-run-maxtoolcalls"
              onChange={(event) =>
                setBudget({ ...budget, maxToolCalls: Number(event.target.value) || 1 })
              }
            />
          </label>
          <label className="field">
            Макс. длительность, с
            <input
              type="number"
              min={1}
              value={budget.maxDurationSeconds}
              aria-label="Макс. длительность"
              data-testid="multiagent-run-maxduration"
              onChange={(event) =>
                setBudget({ ...budget, maxDurationSeconds: Number(event.target.value) || 1 })
              }
            />
          </label>
        </div>
        <div className="row">
          <button
            type="button"
            className="primary"
            data-testid="multiagent-run-submit"
            disabled={!ready || createRun.isPending}
            onClick={submit}
          >
            Создать запуск
          </button>
        </div>
        {createRun.error ? <ErrorBanner error={createRun.error} /> : null}
        {notice ? (
          <p className="notice" data-testid="multiagent-runs-notice" role="status">
            {notice}
          </p>
        ) : null}
      </section>

      <section className="multiagent-section" aria-label="Мои запуски">
        <h3>Мои запуски</h3>
        {runIds.length === 0 ? (
          <EmptyState title="Запусков нет" hint="Создайте запуск или откройте по ID." />
        ) : (
          <ul className="multiagent-run-list" data-testid="multiagent-runs-list">
            {runIds.map((runId) => (
              <li key={runId}>
                <button
                  type="button"
                  className={runId === selectedRunId ? "chip chip--active" : "chip"}
                  data-testid={`multiagent-run-${runId}`}
                  onClick={() => onSelectRun(runId)}
                >
                  {shortId(runId)}
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="row">
          <label className="field multiagent-lookup">
            Открыть запуск по ID
            <input
              value={lookup}
              aria-label="Открыть запуск по ID"
              data-testid="multiagent-run-lookup"
              onChange={(event) => setLookup(event.target.value)}
            />
          </label>
          <button
            type="button"
            className="secondary"
            data-testid="multiagent-run-open"
            disabled={lookup.trim() === ""}
            onClick={() => {
              const runId = lookup.trim();
              onRunCreated(runId);
              onSelectRun(runId);
              setLookup("");
            }}
          >
            Открыть
          </button>
        </div>
      </section>

      {selectedRunId ? (
        <section className="multiagent-section" aria-label="Запуск">
          <div className="row spread">
            <h3 className="multiagent-wrap">Запуск {shortId(selectedRunId)}</h3>
            {detailQuery.data ? (
              <StatusBadge
                spec={multiagentRunStatus(detailQuery.data.status)}
                testId="multiagent-run-status"
              />
            ) : null}
          </div>
          {detailQuery.status === "pending" ? <LoadingState label="Загрузка запуска…" /> : null}
          {detailQuery.status === "error" ? <ErrorBanner error={detailQuery.error} /> : null}
          {detailQuery.data ? (
            <p className="mono muted multiagent-wrap">
              digest снимка: {detailQuery.data.yamlSnapshotDigest}
            </p>
          ) : null}
          {streamQuery.status === "error" ? <ErrorBanner error={streamQuery.error} /> : null}
          {streamQuery.status === "pending" ? (
            <LoadingState label="Загрузка потока…" />
          ) : null}
          {streamQuery.data ? <RunStream events={streamQuery.data} /> : null}
        </section>
      ) : null}
    </div>
  );
}
