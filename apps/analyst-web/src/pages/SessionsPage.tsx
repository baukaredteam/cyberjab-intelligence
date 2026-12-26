import { useEffect, useMemo, useState } from "react";

import { CopyValue } from "../components/CopyValue";
import { StatusBadge } from "../components/StatusBadge";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { sessionStatus } from "../components/status";
import {
  analystKeyStatus,
  listDefinitions,
  listSessions,
  type AgentDefinition,
  type AgentSession,
  type AnalystKeyStatus,
} from "../features/agent-studio/agents-api";
import { useWorkspace } from "../workspace";

function agentNames(definitions: readonly AgentDefinition[]): Map<string, string> {
  const names = new Map<string, string>();
  for (const definition of definitions) {
    const current = names.get(definition.id);
    if (!current) {
      names.set(definition.id, `${definition.name} v${definition.version}`);
      continue;
    }
    const [, version] = current.split(" v");
    if (Number(version) < definition.version) {
      names.set(definition.id, `${definition.name} v${definition.version}`);
    }
  }
  return names;
}

function short(id: string): string {
  return `${id.slice(0, 8)}…`;
}

function created(value: string): string {
  return new Date(value).toLocaleString("ru-RU");
}

export function SessionRow({
  session,
  names,
}: {
  readonly session: AgentSession;
  readonly names: Map<string, string>;
}) {
  return (
    <article className="intel-card" data-testid="session-row">
      <StatusBadge spec={sessionStatus(session.status)} testId="session-status" />
      <strong data-testid="session-agent">
        {names.get(session.agentId) ?? short(session.agentId)}
      </strong>
      <small className="mono muted" data-testid="session-tokens">
        токены: {session.costTokens}
      </small>
      <small className="mono muted" data-testid="session-created">
        создано: {created(session.createdAt)}
      </small>
      <TechnicalDetails summary="Технические детали">
        <small className="mono muted" data-testid="session-user">
          пользователь {short(session.userId)}
        </small>
        <CopyValue
          value={session.userId}
          label="ID пользователя"
          display={`пользователь ${short(session.userId)}`}
        />
        <small className="mono muted" data-testid="session-ref">
          ссылка ключа: {session.apiKeyRefPresent ? "есть" : "нет"}
        </small>
        <small className="mono muted" data-testid="session-output">
          output: {session.outputDigest ? `${session.outputDigest.slice(0, 12)}…` : "нет"}
        </small>
        {session.outputDigest ? (
          <CopyValue
            value={session.outputDigest}
            label="digest выхода"
            display={`digest ${session.outputDigest.slice(0, 12)}…`}
          />
        ) : null}
        <CopyValue
          value={session.id}
          label="ID сессии"
          display={`сессия ${short(session.id)}`}
        />
        <CopyValue
          value={session.agentId}
          label="ID агента"
          display={`агент ${short(session.agentId)}`}
        />
        <CopyValue
          value={session.runId}
          label="ID запуска"
          display={`run ${short(session.runId)}`}
        />
      </TechnicalDetails>
    </article>
  );
}

export function SessionsPage() {
  const { customerId, devEmail } = useWorkspace();
  const [sessions, setSessions] = useState<AgentSession[] | null>(null);
  const [definitions, setDefinitions] = useState<AgentDefinition[]>([]);
  const [keyStatus, setKeyStatus] = useState<AnalystKeyStatus | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!customerId) {
      setSessions([]);
      return;
    }
    let cancelled = false;
    setSessions(null);
    setError(null);
    Promise.all([
      listSessions({ devEmail }, customerId),
      listDefinitions({ devEmail }, customerId),
      analystKeyStatus({ devEmail }, customerId),
    ])
      .then(([nextSessions, nextDefinitions, nextKeyStatus]) => {
        if (cancelled) return;
        setSessions(nextSessions);
        setDefinitions(nextDefinitions);
        setKeyStatus(nextKeyStatus);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause);
      });
    return () => {
      cancelled = true;
    };
  }, [customerId, devEmail, reloadKey]);

  const names = useMemo(() => agentNames(definitions), [definitions]);

  return (
    <div className="page" data-testid="sessions-page">
      <h1>Сессии</h1>
      {error != null && <ErrorBanner error={error} />}
      {!customerId && (
        <EmptyState
          title="Организация не выбрана"
          hint="Выберите организацию в верхней панели."
          chips={["выберите организацию"]}
        />
      )}
      {customerId && (
        <p className="muted" data-testid="sessions-key">
          Ключ аналитика:{" "}
          {keyStatus?.apiKeyRefPresent ? "настроен" : "не настроен"}
          {keyStatus?.keyMask ? ` · маска ${keyStatus.keyMask}` : ""}
        </p>
      )}
      {customerId && !sessions && error == null && (
        <LoadingState label="Загрузка сессий…" />
      )}
      {customerId && sessions && (
        <section aria-label="Сессии агентов">
          <div className="row spread">
            <h2>Журнал сессий</h2>
            <button
              type="button"
              className="secondary"
              data-testid="sessions-refresh"
              onClick={() => setReloadKey((value) => value + 1)}
            >
              Обновить
            </button>
          </div>
          <p className="muted">
            Одна сессия на запуск: токены, статус и результат. Ключ не отображается.
          </p>
          {sessions.length === 0 ? (
            <EmptyState
              title="Сессий пока нет"
              hint="Запустите агента на вкладке «Агенты»."
              chips={["агенты", "тестовый запуск"]}
            />
          ) : (
            <div className="intel-list" data-testid="sessions-list">
              {sessions.map((session) => (
                <SessionRow key={session.id} session={session} names={names} />
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
