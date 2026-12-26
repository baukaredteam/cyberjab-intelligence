import { useCallback, useEffect, useMemo, useState } from "react";

import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { agentDefinitionStatus } from "../components/status";
import { AnalystKeyCard } from "../features/agent-studio/AnalystKeyCard";
import {
  createDefinition,
  createDefinitionVersion,
  definitionEnabled,
  listDefinitions,
  setDefinitionEnabled,
  type AgentDefinition,
  type AgentDefinitionIn,
} from "../features/agent-studio/agents-api";
import { isCopilotCapableRole } from "../features/copilot/labels";
import { useWorkspace } from "../workspace";

const ROLES: readonly AgentDefinitionIn["role"][] = [
  "intel_ingest_triager",
  "field_onboarding",
  "hypothesis_generator",
  "hunt_planner",
  "log_parser",
  "field_mapper",
];

const ROLE_LABELS: Record<AgentDefinitionIn["role"], string> = {
  intel_ingest_triager: "Триаж фидов",
  field_onboarding: "Онбординг полей",
  hypothesis_generator: "Генератор гипотез",
  hunt_planner: "Планировщик охоты",
  log_parser: "Парсер логов",
  field_mapper: "Сопоставление полей",
};

type Group = {
  readonly id: string;
  readonly latest: AgentDefinition;
  readonly versions: readonly AgentDefinition[];
};

export type AgentRegistryGroup = Group;

export type AgentRegistryCardProps = {
  readonly group: AgentRegistryGroup;
  readonly isEnabled: boolean;
  readonly busy: boolean;
  readonly canToggle: boolean;
  readonly onToggle: (group: AgentRegistryGroup, next: boolean) => void;
  readonly onVersion: (latest: AgentDefinition) => void;
};

export function AgentRegistryCard({
  group,
  isEnabled,
  busy,
  canToggle,
  onToggle,
  onVersion,
}: AgentRegistryCardProps) {
  const showCopilotBadge =
    group.latest.status === "APPROVED" &&
    isEnabled &&
    isCopilotCapableRole(group.latest.role);
  return (
    <article className="intel-card" data-testid="agent-registry-row">
      <div className="row-tight">
        <StatusBadge spec={agentDefinitionStatus(group.latest.status)} />
        <span className="muted">v{group.latest.version}</span>
      </div>
      <div className="row-tight">
        <span
          className={isEnabled ? "secondary-chip secondary-chip--info" : "secondary-chip"}
          data-testid={`agent-enabled-${group.id}`}
        >
          {isEnabled ? "включён" : "выключен"}
        </span>
        {showCopilotBadge && (
          <span
            className="secondary-chip secondary-chip--info"
            data-testid={`agent-copilot-badge-${group.id}`}
            title="Роль доступна в селекторе Copilot (APPROVED + включён)"
          >
            Доступен в Copilot
          </span>
        )}
      </div>
      <strong>{group.latest.name}</strong>
      <span className="intel-card__summary muted">
        {ROLE_LABELS[group.latest.role]} · модель {group.latest.model}
      </span>
      <small className="mono muted">
        версии: {group.versions.map((row) => `v${row.version}`).join(", ")}
      </small>
      <small className="mono muted">
        tools: {group.latest.toolAllowlist.join(", ")}
      </small>
      <div className="row">
        <button
          type="button"
          className="secondary"
          data-testid={`agent-toggle-${group.id}`}
          disabled={busy || !canToggle}
          title={
            canToggle ? undefined : "Только роль REVIEWER может менять доступность"
          }
          onClick={() => onToggle(group, !isEnabled)}
        >
          {isEnabled ? "Выключить" : "Включить"}
        </button>
        <button
          type="button"
          className="secondary"
          data-testid={`agent-new-version-${group.id}`}
          onClick={() => onVersion(group.latest)}
        >
          Новая версия
        </button>
      </div>
    </article>
  );
}

function groupDefinitions(rows: readonly AgentDefinition[]): Group[] {
  const byId = new Map<string, AgentDefinition[]>();
  for (const row of rows) {
    const group = byId.get(row.id);
    if (group) {
      group.push(row);
    } else {
      byId.set(row.id, [row]);
    }
  }
  return [...byId.entries()].map(([id, versions]) => {
    const ordered = [...versions].sort((left, right) => left.version - right.version);
    return { id, versions: ordered, latest: ordered[ordered.length - 1]! };
  });
}

function emptyDraft(customerId: string): AgentDefinitionIn {
  return {
    name: "",
    role: "intel_ingest_triager",
    systemPrompt: "",
    model: "neutral-analyst-model",
    toolAllowlist: ["read_feed_item"],
    customerScope: customerId,
    guardrails: {},
    outputSchema: { type: "object", additionalProperties: false, properties: {} },
  };
}

function versionDraft(latest: AgentDefinition): AgentDefinitionIn {
  return {
    name: latest.name,
    role: latest.role,
    systemPrompt: latest.systemPrompt,
    model: latest.model,
    skills: latest.skills ?? [],
    toolAllowlist: latest.toolAllowlist,
    customerScope: latest.customerScope,
    guardrails: latest.guardrails,
    outputSchema: latest.outputSchema,
  };
}

export function AgentsPage() {
  const { customerId, devEmail, roles } = useWorkspace();
  const canToggle = roles.includes("REVIEWER");
  const [definitions, setDefinitions] = useState<AgentDefinition[] | null>(null);
  const [enabled, setEnabled] = useState<Record<string, boolean>>({});
  const [draft, setDraft] = useState<AgentDefinitionIn | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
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
    listDefinitions({ devEmail }, customerId)
      .then(async (rows) => {
        const ids = [...new Set(rows.map((row) => row.id))];
        const states = await Promise.all(
          ids.map((id) => definitionEnabled({ devEmail }, customerId, id)),
        );
        if (cancelled) return;
        setDefinitions(rows);
        setEnabled(
          Object.fromEntries(states.map((state) => [state.definitionId, state.enabled])),
        );
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause);
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail, reloadKey]);

  const groups = useMemo(() => groupDefinitions(definitions ?? []), [definitions]);

  const openNew = useCallback(() => {
    if (!customerId) return;
    setEditingId(null);
    setDraft(emptyDraft(customerId));
  }, [customerId]);

  const openVersion = useCallback((latest: AgentDefinition) => {
    setEditingId(latest.id);
    setDraft(versionDraft(latest));
  }, []);

  const submitDraft = useCallback(async () => {
    if (!customerId || !draft) return;
    setBusyId(editingId ?? "new");
    setError(null);
    setNotice(null);
    try {
      if (editingId) {
        await createDefinitionVersion({ devEmail }, customerId, editingId, draft);
      } else {
        await createDefinition({ devEmail }, customerId, draft);
      }
      setDraft(null);
      setEditingId(null);
      setNotice("Версия отправлена на approval человеку.");
      setReloadKey((value) => value + 1);
    } catch (cause) {
      setError(cause);
    } finally {
      setBusyId(null);
    }
  }, [customerId, devEmail, draft, editingId]);

  const toggle = useCallback(
    async (group: Group, next: boolean) => {
      if (!customerId) return;
      setBusyId(group.id);
      setError(null);
      setNotice(null);
      try {
        const out = await setDefinitionEnabled({ devEmail }, customerId, group.id, next);
        setEnabled((previous) => ({ ...previous, [out.definitionId]: out.enabled }));
        setNotice(out.enabled ? "Агент включён." : "Агент выключен.");
      } catch (cause) {
        setError(cause);
      } finally {
        setBusyId(null);
      }
    },
    [customerId, devEmail],
  );

  return (
    <div className="page" data-testid="agents-page">
      <h1>Агенты</h1>
      {error != null && <ErrorBanner error={error} />}
      {!customerId && (
        <EmptyState
          title="Организация не выбрана"
          hint="Выберите организацию в верхней панели."
          chips={["выберите организацию"]}
        />
      )}
      {customerId && (
        <AnalystKeyCard customerId={customerId} devEmail={devEmail} />
      )}
      {customerId && !definitions && error == null && (
        <LoadingState label="Загрузка агентов…" />
      )}
      {customerId && definitions && (
        <section aria-label="Реестр агентов">
          <div className="row spread">
            <h2>Реестр</h2>
            <button
              type="button"
              className="secondary"
              data-testid="agent-registry-new"
              onClick={openNew}
            >
              Новый агент
            </button>
          </div>
          {notice && (
            <p className="muted" data-testid="agent-registry-notice">
              {notice}
            </p>
          )}
          {groups.length === 0 ? (
            <EmptyState
              title="Агентов пока нет"
              hint="Создайте первую версию определения."
              chips={["новый агент", "approval"]}
            />
          ) : (
            <div className="intel-list" data-testid="agent-registry-list">
              {groups.map((group) => (
                <AgentRegistryCard
                  key={group.id}
                  group={group}
                  isEnabled={enabled[group.id] ?? false}
                  busy={busyId === group.id}
                  canToggle={canToggle}
                  onToggle={(target, next) => void toggle(target, next)}
                  onVersion={openVersion}
                />
              ))}
            </div>
          )}
        </section>
      )}
      {draft && customerId && (
        <section
          className="panel"
          aria-label="Версия агента"
          data-testid="agent-registry-draft"
        >
          <h2>{editingId ? "Новая версия" : "Новый агент"}</h2>
          <label className="field">
            Имя
            <input
              value={draft.name}
              aria-label="Имя агента"
              onChange={(event) => setDraft({ ...draft, name: event.target.value })}
            />
          </label>
          <label className="field">
            Роль
            <select
              value={draft.role}
              aria-label="Роль агента"
              onChange={(event) =>
                setDraft({ ...draft, role: event.target.value as AgentDefinitionIn["role"] })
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
              onChange={(event) => setDraft({ ...draft, systemPrompt: event.target.value })}
            />
          </label>
          <label className="field">
            Модель (нейтральное имя)
            <input
              value={draft.model}
              aria-label="Модель"
              onChange={(event) => setDraft({ ...draft, model: event.target.value })}
            />
          </label>
          <label className="field">
            Разрешённые инструменты (через запятую)
            <input
              value={draft.toolAllowlist.join(", ")}
              aria-label="Инструменты"
              onChange={(event) =>
                setDraft({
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
              data-testid="agent-registry-submit"
              disabled={busyId !== null}
              onClick={() => void submitDraft()}
            >
              Отправить на approval
            </button>
            <button type="button" className="secondary" onClick={() => setDraft(null)}>
              Отмена
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
