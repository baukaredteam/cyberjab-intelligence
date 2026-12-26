import { Fragment } from "react";

import { CopyValue } from "../../components/CopyValue";
import { StatusBadge } from "../../components/StatusBadge";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { artifactStatus, gateStatus, runStatus } from "../../components/status";
import type { RunTimelineView, RunView } from "./api";
import { ARTIFACT_TYPE_LABELS, EVENT_TYPE_LABELS, STAGE_LABELS } from "./labels";
import {
  allowlistedEventDetails,
  artifactSummary,
  sortArtifacts,
  sortedEvents,
  sortedGates,
} from "./mappers";

export const FLOW_STAGES = ["S0", "S1", "S2", "S3", "S4", "H1", "S6", "H2", "S7", "H3"] as const;

export type FlowStage = (typeof FLOW_STAGES)[number];

export function stageState(
  stage: FlowStage,
  timeline: RunTimelineView,
): "current" | "passed" | "waiting" {
  if (timeline.run.currentStage === stage) {
    return "current";
  }
  const touched = timeline.artifacts.some((artifact) => artifact.stage === stage);
  const evented = timeline.events.some((event) => event.stage === stage);
  if (touched || evented) {
    return "passed";
  }
  return "waiting";
}

export function harnessTimelineStats(timeline: RunTimelineView): {
  readonly stages: number;
  readonly artifacts: number;
  readonly events: number;
} {
  return {
    stages: FLOW_STAGES.filter((stage) => stageState(stage, timeline) !== "waiting").length,
    artifacts: timeline.artifacts.length,
    events: timeline.events.length,
  };
}

export function HarnessRunSummary({
  run,
  reportTitle,
}: {
  readonly run: RunView;
  readonly reportTitle?: string | undefined;
}) {
  const title =
    reportTitle && reportTitle.trim() !== "" ? reportTitle : "Run без отчёта";
  const stageLabel = STAGE_LABELS[run.currentStage] ?? run.currentStage;
  return (
    <section
      className="harness-run-summary"
      data-testid="harness-run-summary"
      data-run-id={run.id}
    >
      <div className="harness-run-summary__head">
        <div className="harness-run-summary__title">
          <p className="eyebrow">Run охоты</p>
          <h2 data-testid="harness-run-title">{title}</h2>
        </div>
        <div className="harness-run-summary__pills">
          <StatusBadge
            spec={runStatus(run.status, run.currentStage)}
            testId="harness-run-status"
          />
          <span className="harness-stage-label" data-testid="harness-run-stage">
            <strong>{run.currentStage}</strong> · {stageLabel}
          </span>
        </div>
      </div>
      <p className="harness-run-summary__line" data-testid="harness-run-summary-line">
        Этап: {run.currentStage} · {stageLabel} · Этапов: {run.budgetSpent.maxStages} из{" "}
        {run.budgetLimits.maxStages} · Инструментов: {run.budgetSpent.maxToolCalls} из{" "}
        {run.budgetLimits.maxToolCalls}
      </p>
      <TechnicalDetails summary="Технические детали" testId="harness-run-technical">
        <dl className="harness-meta">
          <div className="harness-meta__cell">
            <dt>ID run</dt>
            <dd>
              <CopyValue
                value={run.id}
                label="ID run"
                display={`run ${run.id.slice(0, 8)}…`}
              />
            </dd>
          </div>
          <div className="harness-meta__cell">
            <dt>Триггер</dt>
            <dd>
              <code>{run.triggerKind}</code>
            </dd>
          </div>
          <div className="harness-meta__cell">
            <dt>Отчёт (id / ревизия)</dt>
            <dd>
              <code>{run.triggerRef.reportId ?? "—"}</code>
              <br />
              <code>{run.triggerRef.reportRevisionId ?? "—"}</code>
            </dd>
          </div>
          <div className="harness-meta__cell">
            <dt>idempotency key</dt>
            <dd>
              <code className="harness-wrap">{run.idempotencyKey}</code>
            </dd>
          </div>
          <div className="harness-meta__cell">
            <dt>Бюджет (стадии / tools)</dt>
            <dd>
              {run.budgetSpent.maxStages} / {run.budgetLimits.maxStages} ·{" "}
              {run.budgetSpent.maxToolCalls} / {run.budgetLimits.maxToolCalls}
            </dd>
          </div>
        </dl>
      </TechnicalDetails>
    </section>
  );
}

export function HarnessTimeline({ timeline }: { readonly timeline: RunTimelineView }) {
  const artifacts = sortArtifacts(timeline.artifacts);
  const gates = sortedGates(timeline.gateResults);
  const events = sortedEvents(timeline.events);

  return (
    <div className="harness-timeline" data-testid="harness-timeline">
      <section className="harness-panel" aria-labelledby="harness-stage-rail-title">
        <div className="harness-panel__head">
          <h3 id="harness-stage-rail-title">Стадии и гейты</h3>
          <small className="muted">S0–S7 · G0–G5 · H1–H3</small>
        </div>
        <ol className="harness-stage-rail" data-testid="harness-stage-rail">
          {FLOW_STAGES.map((stage) => {
            const state = stageState(stage, timeline);
            return (
              <Fragment key={stage}>
                {stage === "H1" ? (
                  <li className="harness-stage-sep" aria-hidden="true">
                    Ревью человека
                  </li>
                ) : null}
                <li
                  className={`harness-stage harness-stage--${state}${
                    stage.startsWith("H") ? " harness-stage--human" : ""
                  }`}
                  data-testid="harness-stage-item"
                  data-stage={stage}
                  data-state={state}
                >
                  <strong>{stage}</strong>
                  <span>{STAGE_LABELS[stage]}</span>
                  <small>
                    {state === "current"
                      ? "текущая"
                      : state === "passed"
                        ? "пройдена"
                        : "ожидает"}
                  </small>
                </li>
              </Fragment>
            );
          })}
        </ol>
        <ul className="harness-gate-list">
          {gates.map((gate) => (
            <li
              key={gate.id}
              className="harness-gate-item"
              data-testid="harness-gate-item"
              data-gate={gate.gate}
              data-outcome={gate.outcome}
            >
              <span className="mono">{gate.gate}</span>
              <StatusBadge spec={gateStatus(gate.outcome)} />
              {gate.reasonCode ? <small className="muted">{gate.reasonCode}</small> : null}
              {gate.details["memoryDeferred"] === true ? (
                <small className="harness-warning">MEMORY_CANDIDATE_DEFERRED</small>
              ) : null}
            </li>
          ))}
        </ul>
      </section>

      <section className="harness-panel" aria-labelledby="harness-artifacts-title">
        <div className="harness-panel__head">
          <h3 id="harness-artifacts-title">Артефакты</h3>
          <small className="muted">{artifacts.length} артефактов</small>
        </div>
        {artifacts.length === 0 ? (
          <p className="muted">Артефактов пока нет: выполните S0.</p>
        ) : (
          <ul className="harness-artifact-list">
            {artifacts.map((artifact) => (
              <li
                key={artifact.id}
                className="harness-artifact-item"
                data-testid="harness-artifact-item"
                data-artifact-type={artifact.artifactType}
                data-artifact-id={artifact.id}
              >
                <div className="harness-artifact-item__top">
                  <strong>{ARTIFACT_TYPE_LABELS[artifact.artifactType]}</strong>
                  <span className="row-tight">
                    <small className="muted">{artifact.stage}</small>
                    <StatusBadge
                      spec={artifactStatus(
                        artifact.status,
                        artifact.artifactType === "HUNT_HYPOTHESIS_CARD_VIEW",
                      )}
                    />
                  </span>
                </div>
                <p className="muted">{artifactSummary(artifact)}</p>
                <TechnicalDetails summary="ID и digest артефакта">
                  <CopyValue
                    value={artifact.id}
                    label="ID артефакта"
                    display={`id ${artifact.id.slice(0, 8)}…`}
                  />
                  <CopyValue
                    value={artifact.digest}
                    label="digest артефакта"
                    display={`digest ${artifact.digest.slice(0, 12)}…`}
                  />
                </TechnicalDetails>
              </li>
            ))}
          </ul>
        )}
      </section>

      <details
        className="tech-details harness-events-details"
        data-testid="harness-events-details"
      >
        <summary>События run · {events.length}</summary>
        <div className="tech-details__body">
          <ol className="harness-event-list">
            {events.map((event) => {
              const details = allowlistedEventDetails(event.payload);
              return (
                <li
                  key={event.id}
                  className="harness-event-item"
                  data-testid="harness-event-item"
                >
                  <div className="harness-event-item__top">
                    <span className="mono">#{event.seq}</span>
                    <strong>{EVENT_TYPE_LABELS[event.eventType]}</strong>
                    <span className="status-code">{event.eventType}</span>
                  </div>
                  <small className="muted">
                    {event.stage ?? "ORCH"} · {event.occurredAt} · {event.actorKind}
                  </small>
                  {details.length > 0 ? (
                    <div className="harness-event-details">
                      {details.map((detail) => (
                        <span key={detail.key} className="harness-event-detail">
                          <span>{detail.key}</span>
                          <code>{detail.value}</code>
                        </span>
                      ))}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ol>
        </div>
      </details>
    </div>
  );
}

/** Stages, gates, artifacts and events stay in the DOM but closed by default. */
export function HarnessRunDetails({
  timeline,
}: {
  readonly timeline: RunTimelineView;
}) {
  const stats = harnessTimelineStats(timeline);
  return (
    <details className="tech-details harness-details" data-testid="harness-details">
      <summary>
        Детали выполнения · {stats.stages} этапов · {stats.artifacts} артефактов
      </summary>
      <div className="tech-details__body harness-details__body">
        <HarnessTimeline timeline={timeline} />
      </div>
    </details>
  );
}
