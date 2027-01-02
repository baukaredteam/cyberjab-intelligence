import { useCallback, useState } from "react";

import { useMe } from "../../api/hooks";
import { StatusBadge } from "../../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { useWorkspace } from "../../workspace";
import { AgentProfileDecideBar, type ProfileDecision } from "./AgentProfileDecideBar";
import type { AgentProfileIn, AgentProfileOut, AgentProfileWithAuthor } from "./contracts";
import {
  useCreateProfile,
  useDecideProfile,
  useProfiles,
  useProviderKeys,
  useTools,
  type MultiagentQueryContext,
} from "./hooks";
import {
  agentProfileStatus,
  label,
  PROVIDER_ALIAS_LABELS,
  ROLE_SPECIALTY_LABELS,
  TOOL_LABELS,
} from "./labels";

export type AgentCardProps = {
  readonly profile: AgentProfileOut;
  readonly canDecide: boolean;
  readonly authorId: string | null;
  readonly meId: string | null;
  readonly pending: boolean;
  readonly error?: unknown;
  readonly onDecide: (decision: ProfileDecision, rationale: string) => void;
};

export function AgentCard({
  profile,
  canDecide,
  authorId,
  meId,
  pending,
  error,
  onDecide,
}: AgentCardProps) {
  return (
    <article className="intel-card multiagent-agent" data-testid={`multiagent-agent-${profile.id}`}>
      <div className="row-tight">
        <StatusBadge
          spec={agentProfileStatus(profile.status)}
          testId={`multiagent-agent-status-${profile.id}`}
        />
        <span className="muted">v{profile.version}</span>
      </div>
      <strong className="multiagent-wrap">{profile.name}</strong>
      <span className="intel-card__meta">
        {label(ROLE_SPECIALTY_LABELS, profile.roleSpecialty)} ·{" "}
        {label(PROVIDER_ALIAS_LABELS, profile.providerAlias)}
      </span>
      {profile.approvedBy ? (
        <small className="mono muted multiagent-wrap">Одобрил: {profile.approvedBy}</small>
      ) : null}
      <AgentProfileDecideBar
        profile={profile}
        canDecide={canDecide}
        authorId={authorId}
        meId={meId}
        pending={pending}
        error={error}
        onDecide={onDecide}
      />
    </article>
  );
}

const SPECIALTIES: readonly AgentProfileIn["roleSpecialty"][] = [
  "cti_analyst",
  "threat_hunter",
  "detection_engineer",
  "soc_lead",
];

const PROVIDERS: readonly AgentProfileIn["providerAlias"][] = [
  "in_contour",
  "opencode",
  "openrouter",
  "openai",
  "anthropic",
];

function emptyDraft(): AgentProfileIn {
  return {
    name: "",
    definitionId: "",
    definitionVersion: 1,
    roleSpecialty: "cti_analyst",
    providerAlias: "in_contour",
    routingPolicy: {},
    memoryPolicy: {},
  };
}

export function AgentsTab({
  customerId,
  context,
}: {
  readonly customerId: string | null;
  readonly context: MultiagentQueryContext;
}) {
  const { roles } = useWorkspace();
  const meQuery = useMe(context);
  const meId = meQuery.data?.id ?? null;
  const canDecide = roles.includes("REVIEWER");
  const profilesQuery = useProfiles(customerId, context);
  const keysQuery = useProviderKeys(customerId, context);
  const toolsQuery = useTools(customerId, context);
  const createProfile = useCreateProfile(context);
  const decide = useDecideProfile(context);
  const [draft, setDraft] = useState<AgentProfileIn | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const profiles = profilesQuery.data ?? [];

  const submitDraft = useCallback(() => {
    if (!customerId || !draft) {
      return;
    }
    setNotice(null);
    createProfile.mutate(
      { customerId, body: draft },
      {
        onSuccess: () => {
          setDraft(null);
          setNotice("Профиль предложен и ждёт решения ревьюера.");
        },
      },
    );
  }, [customerId, createProfile, draft]);

  const decideProfile = useCallback(
    (profile: AgentProfileOut, decision: ProfileDecision, rationale: string) => {
      if (!customerId) {
        return;
      }
      setBusyId(profile.id);
      setNotice(null);
      decide.mutate(
        {
          customerId,
          profileId: profile.id,
          body: { expectedVersion: profile.version, decision, rationale },
        },
        {
          onSuccess: (out) => {
            setNotice(
              out.status === "APPROVED" ? "Профиль одобрен." : "Решение записано: отклонено.",
            );
          },
          onSettled: () => setBusyId(null),
        },
      );
    },
    [customerId, decide],
  );

  if (!customerId) {
    return (
      <EmptyState
        title="Организация не выбрана"
        hint="Выберите организацию в верхней панели."
        chips={["выберите организацию"]}
      />
    );
  }

  return (
    <div className="multiagent-tab-panel" data-testid="multiagent-agents-panel">
      <div className="row spread">
        <h2>Профили агентов</h2>
        <button
          type="button"
          className="secondary"
          data-testid="multiagent-agent-new"
          onClick={() => setDraft(emptyDraft())}
        >
          Новый профиль
        </button>
      </div>
      {notice ? (
        <p className="notice" data-testid="multiagent-agents-notice" role="status">
          {notice}
        </p>
      ) : null}
      {profilesQuery.status === "error" ? <ErrorBanner error={profilesQuery.error} /> : null}
      {createProfile.error ? <ErrorBanner error={createProfile.error} /> : null}
      {decide.error ? <ErrorBanner error={decide.error} /> : null}
      {profilesQuery.status === "pending" ? (
        <LoadingState label="Загрузка профилей…" />
      ) : null}
      {profilesQuery.status === "success" && profiles.length === 0 ? (
        <EmptyState
          title="Профилей пока нет"
          hint="Предложите первый профиль над одобренным определением."
          chips={["новый профиль", "approval ревьюера"]}
        />
      ) : null}
      {profiles.length > 0 ? (
        <div className="intel-list" data-testid="multiagent-agents-list">
          {profiles.map((profile) => (
            <AgentCard
              key={profile.id}
              profile={profile}
              canDecide={canDecide}
              authorId={(profile as AgentProfileWithAuthor).createdBy ?? null}
              meId={meId}
              pending={busyId === profile.id}
              onDecide={(decision, rationale) => decideProfile(profile, decision, rationale)}
            />
          ))}
        </div>
      ) : null}

      <section className="multiagent-section" aria-label="Ключи провайдеров">
        <h3>Ключи провайдеров</h3>
        <p className="muted">
          Видны только наличие ссылки и маска ключа; сам ключ не покидает хранилище.
        </p>
        {keysQuery.status === "error" ? <ErrorBanner error={keysQuery.error} /> : null}
        {keysQuery.status === "pending" ? <LoadingState label="Загрузка ключей…" /> : null}
        {keysQuery.status === "success" && (keysQuery.data?.entries.length ?? 0) === 0 ? (
          <EmptyState title="Ключей нет" hint="Ключ добавляется вне этой панели." />
        ) : null}
        {keysQuery.data && keysQuery.data.entries.length > 0 ? (
          <ul className="multiagent-key-list" data-testid="multiagent-keys-list">
            {keysQuery.data.entries.map((entry) => (
              <li
                key={entry.providerAlias}
                className="multiagent-key"
                data-testid={`multiagent-key-${entry.providerAlias}`}
              >
                <strong>{label(PROVIDER_ALIAS_LABELS, entry.providerAlias)}</strong>
                <span className="mono muted multiagent-wrap">
                  {entry.apiKeyRefPresent ? entry.keyMask : "ссылка не задана"}
                </span>
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      <section className="multiagent-section" aria-label="Инструменты">
        <h3>Инструменты</h3>
        {toolsQuery.status === "error" ? <ErrorBanner error={toolsQuery.error} /> : null}
        {toolsQuery.status === "pending" ? <LoadingState label="Загрузка инструментов…" /> : null}
        {toolsQuery.data && toolsQuery.data.length > 0 ? (
          <ul className="multiagent-tool-list" data-testid="multiagent-tools-list">
            {toolsQuery.data.map((tool) => (
              <li key={tool.name} className="multiagent-tool" data-testid={`multiagent-tool-${tool.name}`}>
                <span className="mono">{tool.name}</span>
                <span>{label(TOOL_LABELS, tool.name)}</span>
                <span className="muted">роли: {tool.roles.join(", ")}</span>
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {draft ? (
        <section
          className="panel multiagent-draft"
          aria-label="Новый профиль"
          data-testid="multiagent-agent-draft"
        >
          <h2>Новый профиль</h2>
          <label className="field">
            Имя
            <input
              value={draft.name}
              aria-label="Имя профиля"
              data-testid="multiagent-agent-name"
              onChange={(event) => setDraft({ ...draft, name: event.target.value })}
            />
          </label>
          <label className="field">
            ID определения
            <input
              value={draft.definitionId}
              aria-label="ID определения"
              data-testid="multiagent-agent-definition"
              onChange={(event) => setDraft({ ...draft, definitionId: event.target.value })}
            />
          </label>
          <label className="field">
            Версия определения
            <input
              type="number"
              min={1}
              value={draft.definitionVersion}
              aria-label="Версия определения"
              data-testid="multiagent-agent-definition-version"
              onChange={(event) =>
                setDraft({ ...draft, definitionVersion: Number(event.target.value) || 1 })
              }
            />
          </label>
          <label className="field">
            Специальность
            <select
              value={draft.roleSpecialty}
              aria-label="Специальность"
              data-testid="multiagent-agent-specialty"
              onChange={(event) =>
                setDraft({
                  ...draft,
                  roleSpecialty: event.target.value as AgentProfileIn["roleSpecialty"],
                })
              }
            >
              {SPECIALTIES.map((specialty) => (
                <option key={specialty} value={specialty}>
                  {label(ROLE_SPECIALTY_LABELS, specialty)}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Провайдер
            <select
              value={draft.providerAlias}
              aria-label="Провайдер"
              data-testid="multiagent-agent-provider"
              onChange={(event) =>
                setDraft({
                  ...draft,
                  providerAlias: event.target.value as AgentProfileIn["providerAlias"],
                })
              }
            >
              {PROVIDERS.map((provider) => (
                <option key={provider} value={provider}>
                  {label(PROVIDER_ALIAS_LABELS, provider)}
                </option>
              ))}
            </select>
          </label>
          <div className="row">
            <button
              type="button"
              className="primary"
              data-testid="multiagent-agent-submit"
              disabled={createProfile.isPending || draft.name.trim() === "" || draft.definitionId.trim() === ""}
              onClick={submitDraft}
            >
              Предложить профиль
            </button>
            <button
              type="button"
              className="secondary"
              data-testid="multiagent-agent-cancel"
              onClick={() => setDraft(null)}
            >
              Отмена
            </button>
          </div>
        </section>
      ) : null}
    </div>
  );
}
