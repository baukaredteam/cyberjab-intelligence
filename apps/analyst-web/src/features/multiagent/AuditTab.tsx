import { StatusBadge } from "../../components/StatusBadge";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { shortId } from "../harness/mappers";
import type { CandidateRunDetailOut } from "./contracts";
import { useRunDetail, useRunStream, type MultiagentQueryContext } from "./hooks";
import { CONSOLIDATION_STRATEGY_LABELS, label, ROLE_SPECIALTY_LABELS, workerTaskStatus } from "./labels";
import { RunStream } from "./RunsTab";

export function AuditPanel({ detail }: { readonly detail: CandidateRunDetailOut }) {
  const { modelCalls, tasks, consolidation } = detail;
  return (
    <div className="multiagent-audit" data-testid="multiagent-audit">
      <section className="multiagent-section" aria-label="Вызовы модели">
        <h3>Вызовы модели</h3>
        <div
          className="multiagent-audit__grid"
          data-testid="multiagent-audit-modelcalls"
        >
          <span>Вызовов: {modelCalls.count}</span>
          <span>Токенов запроса: {modelCalls.promptTokens}</span>
          <span>Токенов ответа: {modelCalls.completionTokens}</span>
          <span>Оценка стоимости: {modelCalls.costEstimate}</span>
          <span className="multiagent-wrap">Статусы: {modelCalls.statuses.join(", ") || "—"}</span>
        </div>
      </section>

      <section className="multiagent-section" aria-label="Задачи воркеров">
        <h3>Задачи воркеров</h3>
        {tasks.length === 0 ? (
          <EmptyState title="Задач нет" hint="Запуск не породил задач воркеров." />
        ) : (
          <ul className="multiagent-task-list" data-testid="multiagent-audit-tasks">
            {tasks.map((task) => (
              <li key={task.id} className="multiagent-task" data-testid={`multiagent-task-${task.id}`}>
                <StatusBadge spec={workerTaskStatus(task.status)} />
                <span>{label(ROLE_SPECIALTY_LABELS, task.roleSpecialty)}</span>
                <span className="muted">токенов: {task.tokens}</span>
                <span className="muted">стоимость: {task.cost}</span>
                {task.reasonCode ? <span className="mono">{task.reasonCode}</span> : null}
                {task.resultDigest ? (
                  <span className="mono muted">дайджест: {shortId(task.resultDigest)}</span>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="multiagent-section" aria-label="Консолидация">
        <h3>Консолидация</h3>
        {consolidation ? (
          <div className="multiagent-audit__grid" data-testid="multiagent-audit-consolidation">
            <span>
              Стратегия: {label(CONSOLIDATION_STRATEGY_LABELS, consolidation.strategy)}
            </span>
            <span>Выбрано: {consolidation.selected.length}</span>
            <span>Отклонено: {consolidation.rejected.length}</span>
            <span className="multiagent-wrap">
              Заметки: {consolidation.reasonNotes.join("; ") || "—"}
            </span>
            <span className="mono muted multiagent-wrap">
              дайджест: {shortId(consolidation.outputDigest)}
            </span>
          </div>
        ) : (
          <EmptyState title="Консолидации нет" hint="Консолидация появляется после сбора кандидатов." />
        )}
      </section>
    </div>
  );
}

export function AuditTab({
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
  const streamQuery = useRunStream(customerId, selectedRunId, context);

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
    <div className="multiagent-tab-panel" data-testid="multiagent-audit-panel">
      <div className="row spread">
        <h2>Аудит</h2>
        {runIds.length > 0 ? (
          <ul className="multiagent-run-list">
            {runIds.map((runId) => (
              <li key={runId}>
                <button
                  type="button"
                  className={runId === selectedRunId ? "chip chip--active" : "chip"}
                  data-testid={`multiagent-audit-run-${runId}`}
                  onClick={() => onSelectRun(runId)}
                >
                  {shortId(runId)}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      {!selectedRunId ? (
        <EmptyState
          title="Запуск не выбран"
          hint="Аудит собирается из выбранного запуска: вызовы модели, задачи и консолидация."
        />
      ) : null}
      {detailQuery.status === "pending" && selectedRunId ? (
        <LoadingState label="Загрузка аудита…" />
      ) : null}
      {detailQuery.status === "error" ? <ErrorBanner error={detailQuery.error} /> : null}
      {detailQuery.data ? <AuditPanel detail={detailQuery.data} /> : null}
      {selectedRunId ? (
        <section className="multiagent-section" aria-label="Поток событий">
          <h3>Поток событий</h3>
          {streamQuery.status === "error" ? <ErrorBanner error={streamQuery.error} /> : null}
          {streamQuery.status === "pending" ? <LoadingState label="Загрузка потока…" /> : null}
          {streamQuery.data ? <RunStream events={streamQuery.data} /> : null}
        </section>
      ) : null}
    </div>
  );
}
