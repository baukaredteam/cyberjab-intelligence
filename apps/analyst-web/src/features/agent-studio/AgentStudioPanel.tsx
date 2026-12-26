import { useCallback, useEffect, useMemo, useState } from "react";

import { postJson, request } from "../../api/client";
import type { components } from "../../api/generated";
import { CopyValue } from "../../components/CopyValue";
import { StatusBadge } from "../../components/StatusBadge";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { agentDefinitionStatus, agentRunStatus } from "../../components/status";
import { useWorkspace } from "../../workspace";

const BASE = "/api/analyst/v1";

type Definition = components["schemas"]["AgentDefinitionOut"];
type DefinitionIn = components["schemas"]["AgentDefinitionIn"];
type DefinitionDecisionRequest = components["schemas"]["DefinitionDecisionRequest"];
type Worker = components["schemas"]["WorkerOut"];
type Run = components["schemas"]["AgentRunOut"];
type RunRequest = components["schemas"]["RunRequest"];

const ROLES: readonly DefinitionIn["role"][] = [
  "intel_ingest_triager",
  "field_onboarding",
  "hypothesis_generator",
  "hunt_planner",
];

const ROLE_LABELS: Record<DefinitionIn["role"], string> = {
  intel_ingest_triager: "Триаж фидов",
  field_onboarding: "Онбординг полей",
  hypothesis_generator: "Генератор гипотез",
  hunt_planner: "Планировщик охоты",
  log_parser: "Парсер логов",
  field_mapper: "Сопоставление полей",
};

/** Counts only: the UI never shows a provider name or model rollout. */
export function summarizeVersionDiff(
  previous: string,
  next: string,
): { readonly added: number; readonly removed: number } {
  const before = new Set(previous.split("\n"));
  const after = new Set(next.split("\n"));
  let added = 0;
  let removed = 0;
  for (const line of after) {
    if (!before.has(line)) added += 1;
  }
  for (const line of before) {
    if (!after.has(line)) removed += 1;
  }
  return { added, removed };
}

export type AgentVersionView = {
  readonly id: string;
  readonly version: number;
  readonly name: string;
  readonly role: DefinitionIn["role"];
  readonly model: string;
  readonly status: string;
  readonly systemPrompt: string;
  readonly toolAllowlist: readonly string[];
};

export type AgentRunView = {
  readonly id: string;
  readonly status: string;
  readonly model: string;
  readonly tokens: number;
  readonly cost: number;
  readonly inputDigest: string;
  readonly reason: string;
};

export type AgentWorkerView = {
  readonly id: string;
  readonly trigger: string;
  readonly status: string;
  readonly definitionId: string;
  readonly definitionVersion: number;
};

export type AgentStudioViewProps = {
  readonly versions: readonly AgentVersionView[];
  readonly workers: readonly AgentWorkerView[];
  readonly runs: readonly AgentRunView[];
  readonly canDecide: boolean;
  readonly busyId: string | null;
  readonly notice: string | null;
  readonly draft: DefinitionIn | null;
  readonly onDraft: (draft: DefinitionIn | null) => void;
  readonly onCreateVersion: (definitionId: string | null) => void;
  readonly onSubmitDraft: () => void;
  readonly onDecide: (version: AgentVersionView, decision: "ACCEPT" | "REJECT") => void;
  readonly onTestRun: (worker: AgentWorkerView) => void;
};

function groupVersions(versions: readonly AgentVersionView[]): AgentVersionView[][] {
  const byId = new Map<string, AgentVersionView[]>();
  for (const version of versions) {
    const group = byId.get(version.id);
    if (group) {
      group.push(version);
    } else {
      byId.set(version.id, [version]);
    }
  }
  return [...byId.values()].map((group) =>
    [...group].sort((left, right) => left.version - right.version),
  );
}

export function AgentStudioView({
  versions,
  workers,
  runs,
  canDecide,
  busyId,
  notice,
  draft,
  onDraft,
  onCreateVersion,
  onSubmitDraft,
  onDecide,
  onTestRun,
}: AgentStudioViewProps) {
  const groups = useMemo(() => groupVersions(versions), [versions]);
  return (
    <>
      <p className="muted">
        Версия определения неизменяема: новая версия — новая строка, а решение
        об одобрении принимает человек. Агент не получает прямой доступ к SQL и
        файлам, а каждый запуск хранит digest входа, версию промпта, модель и
        бюджет.
      </p>
      {notice && (
        <p className="muted" data-testid="agent-notice">
          {notice}
        </p>
      )}
      <section aria-label="Определения агентов">
        <div className="row spread">
          <h2>Агенты</h2>
          <button
            type="button"
            className="secondary"
            data-testid="agent-new-version"
            onClick={() => onCreateVersion(null)}
          >
            Новый агент
          </button>
        </div>
        {groups.length === 0 ? (
          <EmptyState title="Агентов пока нет" hint="Создайте первую версию определения." />
        ) : (
          <div className="intel-list" data-testid="agent-definition-list">
            {groups.map((group) => {
              const latest = group[group.length - 1]!;
              const previous = group.length > 1 ? group[group.length - 2]! : null;
              const diff = previous
                ? summarizeVersionDiff(previous.systemPrompt, latest.systemPrompt)
                : null;
              return (
                <article
                  key={latest.id}
                  className="intel-card"
                  data-testid="agent-definition"
                >
                  <div className="row-tight">
                    <StatusBadge spec={agentDefinitionStatus(latest.status)} />
                    <span className="muted">v{latest.version}</span>
                  </div>
                  <strong>{latest.name}</strong>
                  <span className="intel-card__summary muted">
                    {ROLE_LABELS[latest.role]} · модель {latest.model}
                  </span>
                  <small className="mono muted">
                    версии: {group.map((version) => `v${version.version}`).join(", ")}
                    {diff ? ` · diff +${diff.added}/-${diff.removed}` : ""}
                  </small>
                  <small className="mono muted">
                    tools: {latest.toolAllowlist.join(", ")}
                  </small>
                  <div className="row">
                    {canDecide && latest.status === "PROPOSED" && (
                      <>
                        <button
                          type="button"
                          className="primary"
                          data-testid={`agent-accept-${latest.id}`}
                          disabled={busyId === latest.id}
                          onClick={() => onDecide(latest, "ACCEPT")}
                        >
                          ACCEPT
                        </button>
                        <button
                          type="button"
                          data-testid={`agent-reject-${latest.id}`}
                          disabled={busyId === latest.id}
                          onClick={() => onDecide(latest, "REJECT")}
                        >
                          REJECT
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      className="secondary"
                      data-testid={`agent-new-version-${latest.id}`}
                      onClick={() => onCreateVersion(latest.id)}
                    >
                      Новая версия
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>
      {draft && (
        <section aria-label="Редактор версии" className="panel" data-testid="agent-draft">
          <h2>Версия определения</h2>
          <label className="field">
            Имя
            <input
              value={draft.name}
              aria-label="Имя агента"
              onChange={(event) => onDraft({ ...draft, name: event.target.value })}
            />
          </label>
          <label className="field">
            Роль
            <select
              value={draft.role}
              aria-label="Роль агента"
              onChange={(event) =>
                onDraft({ ...draft, role: event.target.value as DefinitionIn["role"] })
              }
            >
              {ROLES.map((role) => (
                <option key={role} value={role}>
                  {ROLE_LABELS[role]}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Системный промпт
            <textarea
              value={draft.systemPrompt}
              aria-label="Системный промпт"
              onChange={(event) => onDraft({ ...draft, systemPrompt: event.target.value })}
            />
          </label>
          <label className="field">
            Модель (нейтральное имя)
            <input
              value={draft.model}
              aria-label="Модель"
              onChange={(event) => onDraft({ ...draft, model: event.target.value })}
            />
          </label>
          <label className="field">
            Разрешённые инструменты (через запятую)
            <input
              value={draft.toolAllowlist.join(", ")}
              aria-label="Инструменты"
              onChange={(event) =>
                onDraft({
                  ...draft,
                  toolAllowlist: event.target.value
                    .split(",")
                    .map((tool) => tool.trim())
                    .filter((tool) => tool !== ""),
                })
              }
            />
          </label>
          <div className="row">
            <button
              type="button"
              className="primary"
              data-testid="agent-submit-version"
              onClick={onSubmitDraft}
            >
              Отправить на approval
            </button>
            <button type="button" className="secondary" onClick={() => onDraft(null)}>
              Отмена
            </button>
          </div>
        </section>
      )}
      <section aria-label="Воркеры">
        <h2>Воркеры</h2>
        {workers.length === 0 ? (
          <p className="muted">Воркеров нет.</p>
        ) : (
          <div className="intel-list" data-testid="agent-worker-list">
            {workers.map((worker) => (
              <article key={worker.id} className="intel-card">
                <div className="row-tight">
                  <StatusBadge
                    spec={{ code: worker.status, label: worker.status, tone: "neutral" }}
                  />
                  <small className="muted">{worker.trigger}</small>
                </div>
                <TechnicalDetails summary="Технические детали">
                  <small className="mono muted">
                    definition {worker.definitionId} v{worker.definitionVersion}
                  </small>
                  <CopyValue
                    value={worker.definitionId}
                    label="ID определения"
                    display={`definition ${worker.definitionId.slice(0, 8)}…`}
                  />
                  <CopyValue
                    value={worker.id}
                    label="ID воркера"
                    display={`worker ${worker.id.slice(0, 8)}…`}
                  />
                </TechnicalDetails>
                <button
                  type="button"
                  className="secondary"
                  data-testid={`agent-test-run-${worker.id}`}
                  disabled={busyId === worker.id}
                  onClick={() => onTestRun(worker)}
                >
                  Тестовый запуск
                </button>
              </article>
            ))}
          </div>
        )}
      </section>
      <section aria-label="Журнал запусков">
        <h2>Журнал запусков</h2>
        {runs.length === 0 ? (
          <p className="muted">Запусков пока нет.</p>
        ) : (
          <div className="intel-list" data-testid="agent-run-list">
            {runs.map((run) => (
              <article key={run.id} className="intel-card">
                <StatusBadge spec={agentRunStatus(run.status)} />
                <small className="mono muted">
                  {run.model} · {run.tokens} токенов · {run.cost} · {run.reason}
                </small>
                <TechnicalDetails summary="Технические детали">
                  <small className="mono muted">input {run.inputDigest.slice(0, 12)}…</small>
                  <CopyValue
                    value={run.inputDigest}
                    label="digest входа"
                    display={`digest ${run.inputDigest.slice(0, 12)}…`}
                  />
                  <CopyValue
                    value={run.id}
                    label="ID запуска"
                    display={`run ${run.id.slice(0, 8)}…`}
                  />
                </TechnicalDetails>
              </article>
            ))}
          </div>
        )}
      </section>
    </>
  );
}

const EMPTY_DRAFT: DefinitionIn = {
  name: "",
  role: "intel_ingest_triager",
  systemPrompt: "",
  model: "neutral-analyst-model",
  toolAllowlist: ["read_feed_item"],
  customerScope: "",
  guardrails: {},
  outputSchema: { type: "object", additionalProperties: false, properties: {} },
};

function newVersionDraft(latest: Definition | null, customerId: string): DefinitionIn {
  if (!latest) {
    return { ...EMPTY_DRAFT, customerScope: customerId };
  }
  return {
    name: latest.name,
    role: latest.role,
    systemPrompt: latest.systemPrompt,
    model: latest.model,
    toolAllowlist: latest.toolAllowlist,
    customerScope: latest.customerScope,
    guardrails: latest.guardrails,
    outputSchema: latest.outputSchema,
  };
}

export function AgentStudioPanel() {
  const { devEmail, customerId, roles } = useWorkspace();
  const [definitions, setDefinitions] = useState<Definition[] | null>(null);
  const [workers, setWorkers] = useState<Worker[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [draft, setDraft] = useState<DefinitionIn | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!customerId) {
      setDefinitions([]);
      return;
    }
    let cancelled = false;
    setDefinitions(null);
    setError(null);
    Promise.all([
      request<Definition[]>(`${BASE}/customers/${customerId}/agents/definitions`, { devEmail }),
      request<Worker[]>(`${BASE}/customers/${customerId}/agents/workers`, { devEmail }),
      request<Run[]>(`${BASE}/customers/${customerId}/agents/runs`, { devEmail }),
    ])
      .then(([nextDefinitions, nextWorkers, nextRuns]) => {
        if (cancelled) return;
        setDefinitions(nextDefinitions);
        setWorkers(nextWorkers);
        setRuns(nextRuns);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : "Ошибка");
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail, reloadKey]);

  const openDraft = useCallback(
    (definitionId: string | null) => {
      if (!customerId) return;
      const latest = definitionId
        ? (definitions ?? [])
            .filter((row) => row.id === definitionId)
            .sort((left, right) => left.version - right.version)
            .pop() ?? null
        : null;
      setEditingId(definitionId);
      setDraft(newVersionDraft(latest, customerId));
    },
    [customerId, definitions],
  );

  const submitDraft = useCallback(async () => {
    if (!customerId || !draft) return;
    setBusyId(editingId ?? "new");
    setError(null);
    setNotice(null);
    try {
      const path = editingId
        ? `${BASE}/customers/${customerId}/agents/definitions/${editingId}/versions`
        : `${BASE}/customers/${customerId}/agents/definitions`;
      await postJson<Definition>(path, { devEmail }, draft);
      setDraft(null);
      setEditingId(null);
      setNotice("Версия отправлена на approval человеку.");
      setReloadKey((value) => value + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusyId(null);
    }
  }, [customerId, devEmail, draft, editingId]);

  const decide = useCallback(
    async (version: AgentVersionView, decision: "ACCEPT" | "REJECT") => {
      if (!customerId) return;
      setBusyId(version.id);
      setError(null);
      setNotice(null);
      try {
        const body: DefinitionDecisionRequest = {
          expectedVersion: version.version,
          decision,
          rationale: "",
        };
        await postJson<Definition>(
          `${BASE}/customers/${customerId}/agents/definitions/${version.id}/decisions`,
          { devEmail },
          body,
        );
        setNotice(decision === "ACCEPT" ? "Версия одобрена человеком." : "Версия отклонена человеком.");
        setReloadKey((value) => value + 1);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Ошибка");
      } finally {
        setBusyId(null);
      }
    },
    [customerId, devEmail],
  );

  const testRun = useCallback(
    async (worker: AgentWorkerView) => {
      if (!customerId) return;
      setBusyId(worker.id);
      setError(null);
      setNotice(null);
      try {
        const body: RunRequest = {
          workerId: worker.id,
          inputDigest: "a".repeat(64),
          expectedDefinitionVersion: worker.definitionVersion,
        };
        const run = await postJson<Run>(
          `${BASE}/customers/${customerId}/agents/workers/${worker.id}/test-run`,
          { devEmail },
          body,
        );
        setNotice(`Тестовый запуск: ${run.status} (${run.tokens} токенов).`);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "Ошибка");
      } finally {
        setBusyId(null);
      }
    },
    [customerId, devEmail],
  );

  const versionViews = useMemo<AgentVersionView[]>(
    () =>
      (definitions ?? []).map((row) => ({
        id: row.id,
        version: row.version,
        name: row.name,
        role: row.role,
        model: row.model,
        status: row.status,
        systemPrompt: row.systemPrompt,
        toolAllowlist: row.toolAllowlist,
      })),
    [definitions],
  );
  const workerViews = useMemo<AgentWorkerView[]>(
    () =>
      workers.map((worker) => ({
        id: worker.id,
        trigger: worker.trigger,
        status: worker.status,
        definitionId: worker.definitionId,
        definitionVersion: worker.definitionVersion,
      })),
    [workers],
  );
  const runViews = useMemo<AgentRunView[]>(
    () =>
      runs.map((run) => ({
        id: run.id,
        status: run.status,
        model: run.model,
        tokens: run.tokens,
        cost: run.cost,
        inputDigest: run.inputDigest,
        reason: run.reason,
      })),
    [runs],
  );

  return (
    <div className="page" data-testid="agent-studio-panel">
      <h1>Agent Studio</h1>
      {error && <ErrorBanner error={new Error(error)} />}
      {!customerId && (
        <EmptyState title="Организация не выбрана" hint="Выберите организацию в верхней панели." />
      )}
      {customerId && !definitions && !error && <LoadingState label="Загрузка агентов…" />}
      {customerId && definitions && (
        <>
          <AgentStudioView
            versions={versionViews}
            workers={workerViews}
            runs={runViews}
            canDecide={roles.includes("REVIEWER")}
            busyId={busyId}
            notice={notice}
            draft={draft}
            onDraft={setDraft}
            onCreateVersion={openDraft}
            onSubmitDraft={() => void submitDraft()}
            onDecide={(version, decision) => void decide(version, decision)}
            onTestRun={(worker) => void testRun(worker)}
          />
        </>
      )}
    </div>
  );
}
