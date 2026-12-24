import type { RunTimelineView, RunView } from "./api";
import {
  ARTIFACT_TYPE_LABELS,
  EVENT_TYPE_LABELS,
  GATE_OUTCOME_LABELS,
  GATE_OUTCOME_PILL,
  HUNT_STATUS_LABELS,
  RUN_STATUS_LABELS,
  RUN_STATUS_PILL,
  STAGE_LABELS,
} from "./labels";
import {
  allowlistedEventDetails,
  artifactSummary,
  latestArtifact,
  sortArtifacts,
  sortedEvents,
  sortedGates,
} from "./mappers";

const FLOW_STAGES = ["S0", "S1", "S2", "S3", "S4", "H1", "S6", "H2", "S7", "H3"] as const;

function artifactStatusLabel(artifact: RunTimelineView["artifacts"][number]): string {
  if (artifact.artifactType === "HUNT_HYPOTHESIS_CARD_VIEW") {
    return HUNT_STATUS_LABELS[artifact.status] ?? artifact.status;
  }
  return artifact.status;
}

function stageState(
  stage: (typeof FLOW_STAGES)[number],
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

export function HarnessRunSummary({ run }: { readonly run: RunView }) {
  return (
    <section
      className="harness-run-summary"
      data-testid="harness-run-summary"
      data-run-id={run.id}
    >
      <div className="harness-run-summary__head">
        <div>
          <p className="eyebrow">Run охоты</p>
          <h2>
            <code>{run.id}</code>
          </h2>
        </div>
        <div className="harness-run-summary__pills">
          <span className={RUN_STATUS_PILL[run.status]} data-testid="harness-run-status">
            {RUN_STATUS_LABELS[run.status]} · {run.status}
          </span>
          <span className="pill pill--unknown" data-testid="harness-run-stage">
            {run.currentStage} · {STAGE_LABELS[run.currentStage] ?? run.currentStage}
          </span>
        </div>
      </div>
      <dl className="harness-meta">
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
              <li
                key={stage}
                className={`harness-stage harness-stage--${state}`}
                data-testid="harness-stage-item"
                data-stage={stage}
                data-state={state}
              >
                <strong>{stage}</strong>
                <span>{STAGE_LABELS[stage]}</span>
                <small>{state === "current" ? "текущая" : state === "passed" ? "пройдена" : "ожидает"}</small>
              </li>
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
              <span className={GATE_OUTCOME_PILL[gate.outcome]}>
                {GATE_OUTCOME_LABELS[gate.outcome]}
              </span>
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
          <small className="muted">{artifacts.length} immutable</small>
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
                  <span
                    className={
                      artifact.status === "ACCEPTED"
                        ? "pill pill--match"
                        : artifact.status === "REJECTED"
                          ? "pill pill--no_match"
                          : "pill pill--unknown"
                    }
                  >
                    {artifactStatusLabel(artifact)}
                  </span>
                </div>
                <p className="muted">{artifactSummary(artifact)}</p>
                <small className="harness-id-line">
                  <span>{artifact.stage}</span> ·{" "}
                  <code className="harness-wrap">id {artifact.id}</code> ·{" "}
                  <code className="harness-wrap">digest {artifact.digest}</code>
                </small>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="harness-panel" aria-labelledby="harness-events-title">
        <div className="harness-panel__head">
          <h3 id="harness-events-title">События run</h3>
          <small className="muted">{events.length} append-only</small>
        </div>
        <ol className="harness-event-list">
          {events.map((event) => {
            const details = allowlistedEventDetails(event.payload);
            return (
              <li key={event.id} className="harness-event-item" data-testid="harness-event-item">
                <div className="harness-event-item__top">
                  <span className="mono">#{event.seq}</span>
                  <strong>{EVENT_TYPE_LABELS[event.eventType]}</strong>
                  <span className="pill pill--not_applicable">{event.eventType}</span>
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
      </section>
    </div>
  );
}

export function latestOutcomeArtifact(timeline: RunTimelineView) {
  return latestArtifact(timeline.artifacts, "HUNT_OUTCOME", "S6");
}
