import { useMemo, useState } from "react";

import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { shortId } from "../harness/mappers";
import type { AgentMemoryOut } from "./contracts";
import { useMemory, useProfiles, type MultiagentQueryContext } from "./hooks";
import { label, MEMORY_ENTRY_LABELS, ROLE_SPECIALTY_LABELS } from "./labels";

export function MemoryList({ entries }: { readonly entries: readonly AgentMemoryOut[] }) {
  if (entries.length === 0) {
    return <EmptyState title="Память пуста" hint="Записей для выбранной версии профиля нет." />;
  }
  return (
    <ul className="multiagent-memory" data-testid="multiagent-memory-list">
      {entries.map((entry) => (
        <li
          key={entry.id}
          className="intel-card multiagent-memory__item"
          data-testid={`multiagent-memory-${entry.id}`}
        >
          <div className="row-tight">
            <span className="secondary-chip">{label(MEMORY_ENTRY_LABELS, entry.entryType)}</span>
            <span className="mono muted">{entry.entryType}</span>
            <span className="muted">v{entry.profileVersion}</span>
          </div>
          <small className="mono muted multiagent-wrap">дайджест: {shortId(entry.contentDigest)}</small>
          <span className="mono muted multiagent-wrap multiagent-payload">
            {JSON.stringify(entry.payload)}
          </span>
          <small className="muted">{entry.createdAt}</small>
        </li>
      ))}
    </ul>
  );
}

export function MemoryTab({
  customerId,
  context,
}: {
  readonly customerId: string | null;
  readonly context: MultiagentQueryContext;
}) {
  const profilesQuery = useProfiles(customerId, context);
  const profiles = profilesQuery.data ?? [];
  const [profileId, setProfileId] = useState("");
  const selection = useMemo(() => {
    const profile = profiles.find((row) => row.id === profileId);
    return profile ? { id: profile.id, version: profile.version } : null;
  }, [profileId, profiles]);
  const memoryQuery = useMemory(customerId, selection, context);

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
    <div className="multiagent-tab-panel" data-testid="multiagent-memory-panel">
      <h2>Память агента</h2>
      <label className="field">
        Профиль
        <select
          value={profileId}
          aria-label="Профиль для памяти"
          data-testid="multiagent-memory-profile"
          onChange={(event) => setProfileId(event.target.value)}
        >
          <option value="">Выберите профиль…</option>
          {profiles.map((profile) => (
            <option key={profile.id} value={profile.id}>
              {profile.name} · v{profile.version} ·{" "}
              {label(ROLE_SPECIALTY_LABELS, profile.roleSpecialty)}
            </option>
          ))}
        </select>
      </label>
      {profilesQuery.status === "error" ? <ErrorBanner error={profilesQuery.error} /> : null}
      {!selection ? (
        <EmptyState
          title="Профиль не выбран"
          hint="Память читается только для конкретной версии профиля."
        />
      ) : null}
      {memoryQuery.status === "pending" && selection ? (
        <LoadingState label="Загрузка памяти…" />
      ) : null}
      {memoryQuery.status === "error" ? <ErrorBanner error={memoryQuery.error} /> : null}
      {memoryQuery.data ? <MemoryList entries={memoryQuery.data} /> : null}
    </div>
  );
}
