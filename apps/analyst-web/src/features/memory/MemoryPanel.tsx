import { useCallback, useEffect, useState } from "react";

import { postJson, request } from "../../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { useWorkspace } from "../../workspace";

const BASE = "/api/analyst/v1";

export type EpistemicClass =
  | "SOURCE_ASSERTION"
  | "HYPOTHESIS"
  | "OBSERVATION"
  | "DECISION"
  | "UNKNOWN";

export type LinkType =
  | "DERIVED_FROM"
  | "SUPPORTS"
  | "CONTRADICTS"
  | "SUPERSEDES"
  | "RELATES_TO";

export type Uncertainty = "LOW" | "MODERATE" | "HIGH";

export type RecordOutcome = "KNOWN" | "UNKNOWN";

export interface MemorySourceRef {
  entity: string;
  revisionId: string;
  digest: string;
}

export interface MemoryLink {
  type: LinkType;
  toId: string;
  toRevisionId: string;
  toDigest: string;
}

export interface MemoryRecord {
  id: string;
  customerId: string | null;
  scopeKey: string;
  entityType: string;
  entityId: string;
  revisionId: string;
  contentDigest: string;
  epistemicClass: EpistemicClass;
  status: string;
  statement: string;
  uncertainty: Uncertainty;
  rationale: string;
  sourceRefs: MemorySourceRef[];
  links: MemoryLink[];
  occurredAt: string;
  retentionUntil: string;
  needsContext: boolean;
  outcome: RecordOutcome;
  unknownFactors: string[];
}

const CLASSES: readonly EpistemicClass[] = [
  "SOURCE_ASSERTION",
  "HYPOTHESIS",
  "OBSERVATION",
  "DECISION",
  "UNKNOWN",
];

const DEFAULT_SCOPE = "shared";

type Draft = {
  entityType: "HYPOTHESIS" | "CLAIM";
  entityId: string;
  revisionId: string;
  digest: string;
  expectedRevisionId: string;
  epistemicClass: EpistemicClass;
  statement: string;
  uncertainty: Uncertainty;
  rationale: string;
};

const EMPTY_DRAFT: Draft = {
  entityType: "HYPOTHESIS",
  entityId: "",
  revisionId: "",
  digest: "",
  expectedRevisionId: "",
  epistemicClass: "DECISION",
  statement: "",
  uncertainty: "LOW",
  rationale: "",
};

function classLabel(value: EpistemicClass): string {
  switch (value) {
    case "SOURCE_ASSERTION":
      return "утверждение источника";
    case "HYPOTHESIS":
      return "гипотеза";
    case "OBSERVATION":
      return "наблюдение";
    case "DECISION":
      return "решение";
    default:
      return "неизвестно";
  }
}

function tenantLabel(customerId: string | null): string {
  return customerId === null ? "shared" : `customer ${customerId.slice(0, 8)}…`;
}

export function MemoryPanel() {
  const { devEmail } = useWorkspace();
  const [scope, setScope] = useState(DEFAULT_SCOPE);
  const [records, setRecords] = useState<MemoryRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setRecords(null);
    setError(null);
    request<MemoryRecord[]>(`${BASE}/memory/history`, { devEmail }, { scope })
      .then((rows) => {
        if (!cancelled) setRecords(rows);
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(cause instanceof Error ? cause.message : "Ошибка");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [devEmail, scope, reloadKey]);

  const update = useCallback(
    <Key extends keyof Draft>(key: Key, value: Draft[Key]) => {
      setDraft((current) => ({ ...current, [key]: value }));
    },
    [],
  );

  const submit = async () => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await postJson<MemoryRecord>(`${BASE}/memory/records`, { devEmail }, {
        entityRef: {
          type: draft.entityType,
          id: draft.entityId,
          revisionId: draft.revisionId,
        },
        scopeKey: scope,
        epistemicClass: draft.epistemicClass,
        sourceRefs: [
          {
            entity: draft.entityType,
            revisionId: draft.revisionId,
            digest: draft.digest,
          },
        ],
        statement: draft.statement,
        uncertainty: draft.uncertainty,
        rationale: draft.rationale,
        expectedRevisionId: draft.expectedRevisionId,
        links: [],
      });
      setDraft(EMPTY_DRAFT);
      setNotice("Решение принято и привязано к точной ревизии.");
      setReloadKey((value) => value + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Ошибка");
    } finally {
      setBusy(false);
    }
  };

  const canSubmit =
    !busy &&
    draft.entityId.trim().length > 0 &&
    draft.revisionId.trim().length > 0 &&
    draft.expectedRevisionId.trim().length > 0 &&
    draft.digest.trim().length > 0 &&
    draft.statement.trim().length > 0 &&
    draft.rationale.trim().length > 0;

  return (
    <div className="workspace workspace--with-drawer">
      <section className="library" aria-label="Память решений">
        <div className="row">
          <label className="field">
            Scope истории
            <input
              data-testid="memory-scope"
              value={scope}
              onChange={(event) => setScope(event.target.value)}
            />
          </label>
          <button
            type="button"
            onClick={() => setReloadKey((value) => value + 1)}
          >
            Обновить
          </button>
        </div>
        {error && <ErrorBanner error={new Error(error)} />}
        {notice && <p className="muted" data-testid="memory-notice">{notice}</p>}
        {!records && !error && <LoadingState />}
        {records && records.length === 0 && (
          <EmptyState
            title="История пуста"
            hint="Принятые решения по этому scope появятся здесь."
          />
        )}
        {records && records.length > 0 && (
          <div className="intel-list" data-testid="memory-history">
            {records.map((record) => (
              <article
                key={record.id}
                className="intel-card"
                data-testid="memory-record"
              >
                <span className="pill pill--unknown">
                  {classLabel(record.epistemicClass)}
                </span>
                {record.needsContext && (
                  <span className="pill pill--unknown">needs-context</span>
                )}
                <strong>{record.statement}</strong>
                <span className="intel-card__summary">
                  {tenantLabel(record.customerId)} · {record.status} ·{" "}
                  {record.entityType}
                </span>
                <small className="mono muted">
                  rev {record.revisionId.slice(0, 8)}… · digest{" "}
                  {record.contentDigest.slice(0, 12)}…
                </small>
                {record.links.length > 0 && (
                  <small className="mono muted">
                    links:{" "}
                    {record.links
                      .map((link) => `${link.type}→${link.toId.slice(0, 8)}…`)
                      .join(", ")}
                  </small>
                )}
                {record.unknownFactors.length > 0 && (
                  <small className="muted">
                    UNKNOWN: {record.unknownFactors.join(", ")}
                  </small>
                )}
              </article>
            ))}
          </div>
        )}
      </section>
      <aside className="drawer" aria-label="Принять решение" data-testid="memory-accept">
        <header className="drawer__head">
          <div>
            <small>Human review</small>
            <h2>Принять решение</h2>
          </div>
        </header>
        <div className="drawer__body">
          <label className="field">
            Тип сущности
            <select
              value={draft.entityType}
              onChange={(event) =>
                update("entityType", event.target.value as Draft["entityType"])
              }
            >
              <option value="HYPOTHESIS">HYPOTHESIS</option>
              <option value="CLAIM">CLAIM</option>
            </select>
          </label>
          <label className="field">
            ID сущности
            <input
              value={draft.entityId}
              onChange={(event) => update("entityId", event.target.value)}
            />
          </label>
          <label className="field">
            Точная ревизия
            <input
              value={draft.revisionId}
              onChange={(event) => update("revisionId", event.target.value)}
            />
          </label>
          <label className="field">
            Digest ревизии
            <input
              value={draft.digest}
              onChange={(event) => update("digest", event.target.value)}
            />
          </label>
          <label className="field">
            Ожидаемая head-ревизия
            <input
              value={draft.expectedRevisionId}
              onChange={(event) => update("expectedRevisionId", event.target.value)}
            />
          </label>
          <label className="field">
            Эпистемический класс
            <select
              value={draft.epistemicClass}
              onChange={(event) =>
                update(
                  "epistemicClass",
                  event.target.value as EpistemicClass,
                )
              }
            >
              {CLASSES.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            Уверенность
            <select
              value={draft.uncertainty}
              onChange={(event) =>
                update("uncertainty", event.target.value as Uncertainty)
              }
            >
              <option value="LOW">LOW</option>
              <option value="MODERATE">MODERATE</option>
              <option value="HIGH">HIGH</option>
            </select>
          </label>
          <label className="field">
            Утверждение
            <textarea
              value={draft.statement}
              onChange={(event) => update("statement", event.target.value)}
            />
          </label>
          <label className="field">
            Обоснование
            <textarea
              value={draft.rationale}
              onChange={(event) => update("rationale", event.target.value)}
            />
          </label>
        </div>
        <footer className="drawer__foot">
          <button
            type="button"
            className="primary"
            data-testid="memory-submit"
            disabled={!canSubmit}
            onClick={() => void submit()}
          >
            Принять
          </button>
        </footer>
      </aside>
    </div>
  );
}
