import { useCallback, useMemo, useState } from "react";
import { Link } from "react-router";

import { StatusBadge } from "../../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { FilterChips } from "../../components/uistacks/filter-chips";
import { shortId } from "../harness/mappers";
import type { CandidateOut } from "./contracts";
import { usePromoteRun, useRunDetail, type MultiagentQueryContext } from "./hooks";
import { candidateValidationStatus, HYPOTHESIS_CLASS_LABELS, label } from "./labels";

const SELECTABLE: ReadonlySet<CandidateOut["validationStatus"]> = new Set([
  "PENDING",
  "PASS",
  "PROMOTED",
]);

export type CandidateCardProps = {
  readonly candidate: CandidateOut;
  readonly selected: boolean;
  readonly onToggle: (candidateId: string) => void;
};

export function CandidateCard({ candidate, selected, onToggle }: CandidateCardProps) {
  const isFail = candidate.validationStatus === "FAIL";
  const selectable = SELECTABLE.has(candidate.validationStatus);
  return (
    <article
      className="intel-card multiagent-candidate"
      data-testid={`multiagent-candidate-${candidate.id}`}
    >
      <div className="row-tight">
        <StatusBadge
          spec={candidateValidationStatus(candidate.validationStatus)}
          testId={`multiagent-candidate-status-${candidate.id}`}
        />
        <span className="secondary-chip">
          {label(HYPOTHESIS_CLASS_LABELS, candidate.hypothesisClass)}
        </span>
        <span className="mono muted">{candidate.techniqueId}</span>
      </div>
      <p className="multiagent-wrap">{candidate.statement}</p>
      {candidate.quoteSpans.length > 0 ? (
        <ul className="multiagent-quotes" aria-label="Цитаты">
          {candidate.quoteSpans.map((quote, index) => (
            <li key={`${candidate.id}-${index}`} className="multiagent-wrap">
              {quote}
            </li>
          ))}
        </ul>
      ) : null}
      {candidate.reasonCodes.length > 0 ? (
        <div
          className="multiagent-reasons"
          data-testid={`multiagent-candidate-reasons-${candidate.id}`}
        >
          <span className="muted">Коды причин</span>
          <ul>
            {candidate.reasonCodes.map((code) => (
              <li key={code} className="mono">
                {code}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {!isFail && candidate.promotedArtifactId ? (
        <Link
          to="/hunt-reviews"
          className="multiagent-promoted"
          data-testid={`multiagent-candidate-promoted-${candidate.id}`}
        >
          Promoted-артефакт {shortId(candidate.promotedArtifactId)} → очередь H1
        </Link>
      ) : null}
      {selectable ? (
        <label className="multiagent-check">
          <input
            type="checkbox"
            checked={selected}
            onChange={() => onToggle(candidate.id)}
            data-testid={`multiagent-candidate-select-${candidate.id}`}
          />
          Выбрать для промоушена
        </label>
      ) : null}
    </article>
  );
}

export function CandidatesTab({
  customerId,
  context,
  runIds,
  selectedRunId,
  onSelectRun,
}: {
  readonly customerId: string | null;
  readonly context: MultiagentQueryContext;
  readonly runIds: readonly string[];
  readonly selectedRunId: string | null;
  readonly onSelectRun: (runId: string) => void;
}) {
  const detailQuery = useRunDetail(customerId, selectedRunId, context);
  const promote = usePromoteRun(context);
  const [statuses, setStatuses] = useState<string[]>([]);
  const [selected, setSelected] = useState<string[]>([]);

  const candidates = detailQuery.data?.candidates ?? [];
  const counts = useMemo(() => {
    const result: Record<string, number> = {};
    for (const candidate of candidates) {
      result[candidate.validationStatus] = (result[candidate.validationStatus] ?? 0) + 1;
    }
    return result;
  }, [candidates]);
  const visible = useMemo(
    () =>
      statuses.length === 0
        ? candidates
        : candidates.filter((candidate) => statuses.includes(candidate.validationStatus)),
    [candidates, statuses],
  );

  const toggle = useCallback((candidateId: string) => {
    setSelected((previous) =>
      previous.includes(candidateId)
        ? previous.filter((value) => value !== candidateId)
        : [...previous, candidateId],
    );
  }, []);

  const submitPromotion = useCallback(() => {
    if (!customerId || !selectedRunId || !detailQuery.data || selected.length === 0) {
      return;
    }
    promote.mutate({
      customerId,
      runId: selectedRunId,
      body: { expectedRunDigest: detailQuery.data.yamlSnapshotDigest, candidateIds: selected },
    });
  }, [customerId, detailQuery.data, promote, selected, selectedRunId]);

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
    <div className="multiagent-tab-panel" data-testid="multiagent-candidates-panel">
      <div className="row spread">
        <h2>Кандидаты</h2>
        {runIds.length > 0 ? (
          <ul className="multiagent-run-list">
            {runIds.map((runId) => (
              <li key={runId}>
                <button
                  type="button"
                  className={runId === selectedRunId ? "chip chip--active" : "chip"}
                  data-testid={`multiagent-candidates-run-${runId}`}
                  onClick={() => onSelectRun(runId)}
                >
                  {shortId(runId)}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      {detailQuery.status === "pending" && selectedRunId ? (
        <LoadingState label="Загрузка кандидатов…" />
      ) : null}
      {detailQuery.status === "error" ? <ErrorBanner error={detailQuery.error} /> : null}
      {!selectedRunId ? (
        <EmptyState
          title="Запуск не выбран"
          hint="Выберите запуск на вкладке «Запуски» или откройте его по ID."
        />
      ) : null}
      {detailQuery.status === "success" && candidates.length === 0 ? (
        <EmptyState title="Кандидатов нет" hint="Запуск не породил гипотез-кандидатов." />
      ) : null}
      {candidates.length > 0 ? (
        <>
          <div data-testid="multiagent-candidates-filter">
            <FilterChips
              options={Object.entries(counts).map(([status, count]) => ({
                value: status,
                label: candidateValidationStatus(status).label,
                count,
              }))}
              value={statuses}
              onValueChange={setStatuses}
              all="Все"
              clearLabel="Сбросить"
              locale="ru-RU"
              aria-label="Фильтр кандидатов"
            />
          </div>
          <div className="intel-list" data-testid="multiagent-candidates-list">
            {visible.map((candidate) => (
              <CandidateCard
                key={candidate.id}
                candidate={candidate}
                selected={selected.includes(candidate.id)}
                onToggle={toggle}
              />
            ))}
          </div>
          <div className="row">
            <button
              type="button"
              className="primary"
              data-testid="multiagent-promote-submit"
              disabled={selected.length === 0 || promote.isPending}
              onClick={submitPromotion}
            >
              Промоушен кандидатов
            </button>
            <span className="muted">
              Промоушен готовит S2-артефакт и не является решением H1.
            </span>
          </div>
          {promote.error ? <ErrorBanner error={promote.error} /> : null}
          {promote.data ? (
            <p className="notice" data-testid="multiagent-promotion-result" role="status">
              Промоушен: {promote.data.promotedCount} кандидатов → артефакт{" "}
              <span className="mono" data-testid="multiagent-promotion-artifact">
                {promote.data.artifactId}
              </span>
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
