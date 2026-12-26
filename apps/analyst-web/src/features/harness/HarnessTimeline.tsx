import { Fragment } from "react";

import { CopyValue } from "../../components/CopyValue";
import { artifactStatus, gateStatus, runStatus } from "../../components/status";
import { Badge, type BadgeTone } from "../../components/uistacks/badge";
import { CodeBlock } from "../../components/uistacks/code-block";
import { StatusIcon, type WorkflowStatus } from "../../components/uistacks/status-icon";
import { Timeline, type TimelineEvent } from "../../components/uistacks/timeline";
import type { ArtifactView, GateResultView, RunTimelineView, RunView } from "./api";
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

function statusIconFor(outcome: string): WorkflowStatus {
  const value = outcome.toUpperCase();
  if (["PASS", "GO", "APPROVED", "ACCEPTED", "DONE", "COMPLETED"].includes(value)) {
    return "done";
  }
  if (["WAITING", "WAITING_HUMAN", "IN_REVIEW", "PENDING", "PROPOSED"].includes(value)) {
    return "in-review";
  }
  if (
    ["FAIL", "FAILED", "BLOCKED", "NO_GO", "REJECTED", "ERROR", "DENIED", "CANCELLED"].includes(value)
  ) {
    return "blocked";
  }
  return "todo";
}

function badgeToneFor(tone: string): BadgeTone {
  switch (tone) {
    case "success":
      return "success";
    case "wait":
      return "warning";
    case "danger":
      return "danger";
    case "info":
      return "accent";
    default:
      return "neutral";
  }
}

function runStatusIcon(run: RunView): WorkflowStatus {
  switch (run.status) {
    case "RUNNING":
      return "in-progress";
    case "WAITING_HUMAN":
      return "in-review";
    case "COMPLETED":
      return "done";
    case "FAILED":
    case "NO_GO":
      return "blocked";
    case "CANCELLED":
      return "canceled";
    default:
      return "todo";
  }
}

function artifactIcon(artifact: ArtifactView): WorkflowStatus {
  const spec = artifactStatus(
    artifact.status,
    artifact.artifactType === "HUNT_HYPOTHESIS_CARD_VIEW",
  );
  return badgeToneFor(spec.tone) === "success"
    ? "done"
    : badgeToneFor(spec.tone) === "danger"
      ? "blocked"
      : badgeToneFor(spec.tone) === "warning"
        ? "in-review"
        : "todo";
}

function ChecksList({ gates }: { readonly gates: readonly GateResultView[] }) {
  return (
    <ul
      className="harness-checks-list m-0 flex list-none flex-col gap-1 rounded-[14px] bg-bg p-2"
      data-testid="harness-checks-list"
      aria-label="Проверки гейтов"
    >
      {gates.map((gate) => {
        const spec = gateStatus(gate.outcome);
        return (
          <li
            key={gate.id}
            className="harness-gate-item flex min-w-0 items-center gap-2 text-[12px] leading-4"
            data-testid="harness-gate-item"
            data-gate={gate.gate}
            data-outcome={gate.outcome}
          >
            <StatusIcon
              status={statusIconFor(gate.outcome)}
              size={16}
              label={spec.label}
              className="shrink-0"
            />
            <span className="w-7 shrink-0 font-mono text-[12px] font-semibold text-fg">
              {gate.gate}
            </span>
            <Badge tone={badgeToneFor(spec.tone)} variant="soft" size="sm">
              {gate.outcome}
            </Badge>
            {gate.reasonCode ? (
              <span className="min-w-0 truncate text-fg-muted" title={gate.reasonCode}>
                {gate.reasonCode}
              </span>
            ) : null}
            {gate.details["memoryDeferred"] === true ? (
              <span className="shrink-0 text-[11px] text-warning-text">
                MEMORY_CANDIDATE_DEFERRED
              </span>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

export function HarnessRunSummary({
  run,
  reportTitle,
  timeline,
}: {
  readonly run: RunView;
  readonly reportTitle?: string | undefined;
  readonly timeline?: RunTimelineView | null | undefined;
}) {
  const title =
    reportTitle && reportTitle.trim() !== "" ? reportTitle : "Run без отчёта";
  const stageLabel = STAGE_LABELS[run.currentStage] ?? run.currentStage;
  const spec = runStatus(run.status, run.currentStage);
  const gates = timeline ? sortedGates(timeline.gateResults) : [];
  const technicalCode = [
    `run: ${run.id}`,
    `triggerKind: ${run.triggerKind}`,
    `reportId: ${run.triggerRef.reportId ?? "—"}`,
    `reportRevisionId: ${run.triggerRef.reportRevisionId ?? "—"}`,
    `idempotencyKey: ${run.idempotencyKey}`,
    `budget: stages ${run.budgetSpent.maxStages}/${run.budgetLimits.maxStages} · tools ${run.budgetSpent.maxToolCalls}/${run.budgetLimits.maxToolCalls}`,
  ].join("\n");
  return (
    <section
      className="harness-run-summary flex min-w-0 flex-col gap-3 rounded-[20px] bg-surface p-4 shadow-[var(--shadow-card)]"
      data-testid="harness-run-summary"
      data-run-id={run.id}
    >
      <div className="harness-run-summary__head flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2
            className="text-[18px] font-semibold leading-6 tracking-[-0.015em] text-fg"
            data-testid="harness-run-title"
          >
            {title}
          </h2>
          <p className="harness-run-summary__meta m-0 mt-1.5 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[12px] text-fg-muted">
            <span
              className="inline-flex items-center gap-1"
              data-testid="harness-run-stage"
            >
              <strong className="font-mono text-fg">{run.currentStage}</strong> · {stageLabel}
            </span>
            <span aria-hidden="true">·</span>
            <span
              className="inline-flex items-center gap-1.5"
              data-testid="harness-run-status"
            >
              <StatusIcon
                status={runStatusIcon(run)}
                size={16}
                label={spec.label}
                className="shrink-0"
              />
              <Badge tone={badgeToneFor(spec.tone)} variant="soft" size="md">
                {spec.label}
              </Badge>
              <span className="sr-only">{spec.code}</span>
            </span>
            <span aria-hidden="true">·</span>
            <span
              className="harness-run-summary__line"
              data-testid="harness-run-summary-line"
            >
              Этапов: {run.budgetSpent.maxStages} из {run.budgetLimits.maxStages} · Инструментов:{" "}
              {run.budgetSpent.maxToolCalls} из {run.budgetLimits.maxToolCalls}
            </span>
          </p>
        </div>
      </div>

      {gates.length > 0 ? <ChecksList gates={gates} /> : null}

      <details
        className="tech-details"
        data-testid="harness-run-technical"
      >
        <summary>Технические детали</summary>
        <div className="tech-details__body mt-2 flex flex-col gap-2">
          <CodeBlock
            language="text"
            code={technicalCode}
            lineNumbers={false}
            copyLabel="Копировать"
            copiedLabel="Скопировано"
          />
        </div>
      </details>
    </section>
  );
}

export function HarnessTimeline({ timeline }: { readonly timeline: RunTimelineView }) {
  const artifacts = sortArtifacts(timeline.artifacts);
  const events = sortedEvents(timeline.events);
  const timelineEvents: TimelineEvent[] = events.map((event) => {
    const details = allowlistedEventDetails(event.payload);
    return {
      id: event.id,
      tone: event.stage?.startsWith("H") ? "warning" : "select",
      title: (
        <span
          className="harness-event-item inline-flex flex-wrap items-center gap-1.5 text-[13px]"
          data-testid="harness-event-item"
        >
          <span className="font-mono text-fg-muted">#{event.seq}</span>
          <strong className="font-medium text-fg">{EVENT_TYPE_LABELS[event.eventType]}</strong>
          <span className="font-mono text-[12px] text-fg-subtle">{event.eventType}</span>
        </span>
      ),
      time: event.occurredAt,
      body: (
        <span className="flex flex-col gap-1.5">
          <span className="text-[12px] text-fg-muted">
            {event.stage ?? "ORCH"} · {event.actorKind}
          </span>
          {details.length > 0 ? (
            <CodeBlock
              language="text"
              code={details.map((detail) => `${detail.key}: ${detail.value}`).join("\n")}
              lineNumbers={false}
              copyLabel="Копировать"
              copiedLabel="Скопировано"
            />
          ) : null}
        </span>
      ),
    };
  });

  return (
    <div className="harness-timeline flex min-w-0 flex-col gap-3" data-testid="harness-timeline">
      <section className="rounded-[16px] bg-bg p-3" aria-labelledby="harness-stage-rail-title">
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <h3 id="harness-stage-rail-title" className="text-[14px] font-semibold text-fg">
            Стадии и гейты
          </h3>
          <small className="text-[12px] text-fg-muted">S0–S7 · G0–G5 · H1–H3</small>
        </div>
        <ol
          className="harness-stage-rail m-0 grid list-none grid-cols-2 gap-1.5 p-0 sm:grid-cols-3 lg:grid-cols-5"
          data-testid="harness-stage-rail"
        >
          {FLOW_STAGES.map((stage) => {
            const state = stageState(stage, timeline);
            return (
              <Fragment key={stage}>
                <li
                  className={`harness-stage harness-stage--${state} flex min-w-0 items-center gap-1.5 rounded-[12px] bg-surface px-2 py-1.5 shadow-[var(--shadow-hairline)]${
                    stage.startsWith("H") ? " harness-stage--human" : ""
                  }`}
                  data-testid="harness-stage-item"
                  data-stage={stage}
                  data-state={state}
                >
                  <StatusIcon
                    status={
                      state === "current" ? "in-progress" : state === "passed" ? "done" : "todo"
                    }
                    size={16}
                    label={state === "current" ? "текущая" : state === "passed" ? "пройдена" : "ожидает"}
                    className="shrink-0"
                  />
                  <strong className="font-mono text-[12px] text-fg">{stage}</strong>
                  <span className="min-w-0 truncate text-[12px] text-fg-muted">
                    {STAGE_LABELS[stage]}
                  </span>
                  <small className="ml-auto shrink-0 text-[11px] text-fg-subtle">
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
      </section>

      <section className="rounded-[16px] bg-bg p-3" aria-labelledby="harness-artifacts-title">
        <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
          <h3 id="harness-artifacts-title" className="text-[14px] font-semibold text-fg">
            Артефакты
          </h3>
          <small className="text-[12px] text-fg-muted">{artifacts.length} артефактов</small>
        </div>
        {artifacts.length === 0 ? (
          <p className="m-0 text-[12px] text-fg-muted">
            Артефактов пока нет: выполните S0.
          </p>
        ) : (
          <ul className="harness-artifact-list m-0 flex list-none flex-col gap-1.5 p-0">
            {artifacts.map((artifact) => {
              const spec = artifactStatus(
                artifact.status,
                artifact.artifactType === "HUNT_HYPOTHESIS_CARD_VIEW",
              );
              return (
                <li
                  key={artifact.id}
                  className="harness-artifact-item flex min-w-0 flex-col gap-1 rounded-[12px] bg-surface px-2.5 py-2 shadow-[var(--shadow-hairline)]"
                  data-testid="harness-artifact-item"
                  data-artifact-type={artifact.artifactType}
                  data-artifact-id={artifact.id}
                >
                  <div className="harness-artifact-item__top flex flex-wrap items-center gap-x-2 gap-y-1">
                    <StatusIcon
                      status={artifactIcon(artifact)}
                      size={16}
                      label={spec.label}
                      className="shrink-0"
                    />
                    <strong className="min-w-0 text-[13px] font-medium text-fg">
                      {ARTIFACT_TYPE_LABELS[artifact.artifactType]}
                    </strong>
                    <small className="font-mono text-[12px] text-fg-muted">{artifact.stage}</small>
                    <Badge
                      tone={badgeToneFor(spec.tone)}
                      variant="soft"
                      size="sm"
                      className="ml-auto"
                    >
                      {spec.label}
                    </Badge>
                    <span className="sr-only">{artifact.status}</span>
                  </div>
                  <p className="m-0 text-[12px] text-fg-muted">{artifactSummary(artifact)}</p>
                  <details className="tech-details text-[12px]">
                    <summary>ID и digest артефакта</summary>
                    <div className="tech-details__body mt-1.5 flex flex-col gap-1.5">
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
                    </div>
                  </details>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <details
        className="tech-details harness-events-details rounded-[16px] bg-bg px-3 py-2"
        data-testid="harness-events-details"
      >
        <summary>События run · {events.length}</summary>
        <div className="tech-details__body mt-2">
          {timelineEvents.length > 0 ? (
            <Timeline
              events={timelineEvents}
              visible={5}
              moreLabel={(hidden) => `Ещё ${hidden}`}
              lessLabel="Свернуть"
            />
          ) : (
            <p className="m-0 text-[12px] text-fg-muted">Событий пока нет.</p>
          )}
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
      <div className="tech-details__body harness-details__body mt-2">
        <HarnessTimeline timeline={timeline} />
      </div>
    </details>
  );
}
